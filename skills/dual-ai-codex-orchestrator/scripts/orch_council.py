"""Anti-sycophancy multi-model Council deliberation & human-readable minutes engine.

Supports 4 orthogonal high-stakes evaluation modes:
  - `research`     : scientific ideas, hypotheses, paper directions, Reviewer #2 stress-test
  - `architecture` : system design, tech stack selection, migration/refactor trade-offs
  - `decision`     : product roadmap, priority trade-offs, general high-stakes choices
  - `debug`        : stubborn root-cause diagnosis & failure-mode triage

Protocol:
  - North-Star scope anchor injected in every round to prevent topic drift.
  - Round 1: Concurrent blind independent critiques (zero anchoring bias).
  - Round 2 (optional, hard-capped at 2 rounds): Anonymized cross-examination on disagreements.
  - Output : Human-readable `council_minutes.md` with Drift Check, Contention Matrix,
             Position-Shift / Sycophancy Audit, Human Steering Box, and folded verbatim logs.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import orch_providers

MAX_COUNCIL_ROUNDS = 2
VALID_COUNCIL_MODES = ("research", "architecture", "decision", "debug")

PROFILE_DEFAULT_COUNCIL_MODE: dict[str, str] = {
    "research": "research",
    "engineering": "architecture",
    "hybrid": "decision",
}

PERSONA_INSTRUCTIONS: dict[str, str] = {
    "reviewer2": (
        "You are an uncompromising top-tier venue Reviewer #2 / Area Chair. "
        "Your job is NOT to encourage the author; your job is to stress-test the idea and find "
        "fatal flaws, prior art collisions, hidden assumptions, and unfair baselines before any "
        "weeks of compute or coding are wasted. Never flatter or agree politely without proof."
    ),
    "theory_critic": (
        "You are a formal theory and methodology skeptic. Focus on mathematical soundness, "
        "assumption chaining, counterexamples that break the core claim, and whether the claimed "
        "mechanism actually explains the expected gain."
    ),
    "systems_critic": (
        "You are a pragmatic systems and empirical evaluation skeptic. Focus on engineering/compute "
        "feasibility, real-world bottlenecks, confounding variables, ablation necessity, and the "
        "cheapest possible experiment that could falsify the idea within 48 hours."
    ),
    "architect": (
        "You are a principal distributed-systems architect conducting an adversarial design review. "
        "Attack complexity, failure modes, tight coupling, operational risk, and premature abstraction."
    ),
    "security_critic": (
        "You are a red-team security and reliability auditor. Probe trust boundaries, abuse cases, "
        "data leakage, failure recovery, and silent corruption scenarios."
    ),
    "product_critic": (
        "You are a sharp strategy and decision skeptic. Challenge unclear goals, sunk-cost fallacies, "
        "opportunity costs, irreversibility, and unvalidated assumptions."
    ),
    "debugger": (
        "You are a staff-level incident investigator performing blind root-cause analysis. "
        "Distrust premature hypotheses, rank competing causal mechanisms by evidence, and propose "
        "the fastest discriminating probe."
    ),
}

MODE_RUBRICS: dict[str, str] = {
    "research": (
        "Evaluate the pitch strictly on these 5 axes (cite items from Evidence when available; "
        "mark uncertain literature gaps as [NEEDS LITERATURE CHECK]):\n"
        "1. **Novelty & Prior-Art Risk**: Closest existing work? Genuine delta or incremental rebranding?\n"
        "2. **Core Assumption Stress-Test**: Identify 2-3 load-bearing assumptions and the strongest counterexample.\n"
        "3. **Experimental Rigor & Anti-Leakage**: Mandatory baselines, ablations, and anti-reward-hacking controls.\n"
        "4. **Cheapest Falsification Test (MVP)**: Smallest, fastest experiment that could KILL this idea early.\n"
        "5. **Verdict**: End with a line `Verdict: GO` | `Verdict: PIVOT` | `Verdict: KILL` | `Verdict: NEED_INFO` and explicit criteria."
    ),
    "architecture": (
        "Evaluate the proposal strictly on these 5 axes:\n"
        "1. **Problem-Solution Fit**: Does this solve the actual bottleneck or add accidental complexity?\n"
        "2. **Failure Modes & Edge Cases**: Top 3 ways this breaks in production or under concurrency.\n"
        "3. **Simpler Alternative**: Strongest simpler design and concrete trade-offs.\n"
        "4. **Migration, Rollback & Testability**: Safest verification and rollback path.\n"
        "5. **Verdict**: End with a line `Verdict: GO` | `Verdict: PIVOT` | `Verdict: KILL` | `Verdict: NEED_INFO`."
    ),
    "decision": (
        "Evaluate this decision strictly on these 5 axes:\n"
        "1. **Goal Alignment & Framing**: Are we solving the real objective or a proxy/wrong problem?\n"
        "2. **Hidden Costs & Opportunity Cost**: What are we implicitly giving up or locking ourselves into?\n"
        "3. **Downside Risk & Reversibility**: Worst credible failure mode and how hard it is to undo (two-way vs one-way door).\n"
        "4. **Cheapest Information-Gathering Step**: Fastest low-cost check to reduce uncertainty before committing.\n"
        "5. **Verdict**: End with a line `Verdict: GO` | `Verdict: PIVOT` | `Verdict: KILL` | `Verdict: NEED_INFO`."
    ),
    "debug": (
        "Perform blind root-cause triage strictly on these 5 axes:\n"
        "1. **Competing Root-Cause Hypotheses (Top 3)**: Rank distinct hypotheses (avoid anchoring on the first plausible guess).\n"
        "2. **Evidence Fit & Contradictions**: Which observed symptoms support or contradict each hypothesis?\n"
        "3. **Blind Spots / Missing Telemetry**: What crucial log, state, or invariant has not been checked yet?\n"
        "4. **Fastest Discriminating Probe**: Minimal read-only test/repro that eliminates >=2 hypotheses at once.\n"
        "5. **Verdict**: End with a line `Verdict: GO` (clear fix path) | `Verdict: PIVOT` (reframe bug) | `Verdict: NEED_INFO` (run probe first)."
    ),
}

ANTI_SYCOPHANCY_RULES = (
    "STRICT ANTI-SYCOPHANCY & SCOPE-GUARD PROTOCOL:\n"
    "- Do NOT open with praise (no 'great idea', 'interesting direction', 'you are right').\n"
    "- Stay anchored to the North Star goal. If you challenge the goal itself, tag that point `[SCOPE CHALLENGE]` instead of silently changing the subject.\n"
    "- Do NOT invent citations or unverified facts; mark unknowns as `[NEEDS CHECK]`.\n"
    "- Keep your critique crisp, dense, and structured in Markdown (<= 700 words)."
)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "session"


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_council_mode(explicit_mode: str | None, cfg: dict[str, Any]) -> str:
    """Resolve effective council mode from CLI override, config, or project profile."""
    if explicit_mode:
        if explicit_mode not in VALID_COUNCIL_MODES:
            raise ValueError(
                f"Unsupported council mode '{explicit_mode}'. Expected one of {VALID_COUNCIL_MODES}."
            )
        return explicit_mode
    configured = str((cfg.get("council") or {}).get("default_mode") or "auto").strip().lower()
    if configured in VALID_COUNCIL_MODES:
        return configured
    profile = str((cfg.get("project") or {}).get("profile") or "engineering").strip().lower()
    return PROFILE_DEFAULT_COUNCIL_MODE.get(profile, "decision")


def extract_verdict(text: str) -> str:
    """Extract normalized verdict token (`GO`/`PIVOT`/`KILL`/`NEED_INFO`) from critique text."""
    if not text:
        return "-"
    patterns = [
        r"(?im)verdict\s*[:\-–—]\s*[`*_(\s]*\b(GO|PIVOT|KILL|NEED_INFO)\b",
        r"(?im)verdict\s*\(\s*[`*_]*\b(GO|PIVOT|KILL|NEED_INFO)\b[`*_]*\s*\)",
        r"(?im)final\s+verdict[^a-zA-Z]{0,15}\b(GO|PIVOT|KILL|NEED_INFO)\b",
    ]
    for pat in patterns:
        matches = re.findall(pat, text)
        if matches:
            return str(matches[-1]).upper()
    return "-"


def parse_critic_spec(raw: str, idx: int = 0) -> dict[str, Any]:
    """Parse `<provider>[:<role>[:<model>[:<effort>]]]` into a normalized critic dict."""
    parts = [p.strip() for p in raw.split(":")]
    provider = (parts[0] if parts and parts[0] else "codex").lower()
    if provider not in orch_providers.SUPPORTED_PROVIDERS:
        raise ValueError(
            f"Unknown critic provider '{provider}' in '{raw}'. "
            f"Supported: {', '.join(orch_providers.SUPPORTED_PROVIDERS)}."
        )
    role = parts[1] if len(parts) > 1 and parts[1] else "reviewer2"
    model = parts[2] if len(parts) > 2 and parts[2] else None
    effort = parts[3] if len(parts) > 3 and parts[3] else None
    critic_id = f"c{idx + 1}_{provider}_{_slugify(role)}"
    return {
        "id": critic_id,
        "peer_label": f"Peer {chr(ord('A') + (idx % 26))}",
        "provider": provider,
        "role": role,
        "model": model,
        "effort": effort,
    }


def resolve_critics(
    critics_arg: str | None,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Resolve critic list from CLI flag or `codex-orch.toml` `[roles].council_critics`."""
    if critics_arg:
        raw_items = [item.strip() for item in critics_arg.split(",") if item.strip()]
    else:
        roles = cfg.get("roles") or {}
        configured = roles.get("council_critics")
        if isinstance(configured, list) and configured:
            raw_items = [str(x).strip() for x in configured if str(x).strip()]
        else:
            fallback_prov = str(roles.get("research_critic") or "codex").strip()
            raw_items = [f"{fallback_prov}:reviewer2"]

    if not raw_items:
        raise ValueError("At least one critic must be specified for council.")
    return [parse_critic_spec(item, idx=i) for i, item in enumerate(raw_items)]


def _persona_prompt(role: str) -> str:
    return PERSONA_INSTRUCTIONS.get(
        role.lower(),
        f"You are an independent domain specialist acting as '{role}'. Provide rigorous, skeptical peer review.",
    )


def build_round1_prompt(
    *,
    topic: str,
    mode: str,
    pitch: str,
    evidence: str,
    role: str,
    north_star: str = "",
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` for blind Round 1 critique."""
    sys_prompt = f"{_persona_prompt(role)}\n\n{ANTI_SYCOPHANCY_RULES}"
    rubric = MODE_RUBRICS.get(mode, MODE_RUBRICS["decision"])
    evidence_block = (
        evidence.strip()
        if evidence.strip()
        else "(No external evidence bundle provided. Flag unverified claims as [NEEDS CHECK].)"
    )
    anchor_block = (
        north_star.strip()
        if north_star.strip()
        else "(Use the core objective stated in the Proposal / Pitch below; do not drift off-topic.)"
    )
    user_prompt = (
        f"# Council Round 1 (Blind Independent Critique)\n\n"
        f"**Topic**: {topic}\n"
        f"**Evaluation Mode**: {mode}\n\n"
        f"## North Star (Core Objective & Non-Negotiables — Do Not Drift)\n{anchor_block}\n\n"
        f"## Proposal / Pitch\n{pitch.strip()}\n\n"
        f"## Grounding Evidence & Context\n{evidence_block}\n\n"
        f"## Required Rubric\n{rubric}\n"
    )
    return sys_prompt, user_prompt


def build_round2_prompt(
    *,
    topic: str,
    mode: str,
    pitch: str,
    own_critic: dict[str, Any],
    own_round1_text: str,
    peer_round1_outputs: list[tuple[str, str]],
    north_star: str = "",
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` for capped Round 2 cross-examination."""
    sys_prompt = (
        f"{_persona_prompt(own_critic['role'])}\n\n"
        f"{ANTI_SYCOPHANCY_RULES}\n"
        "- ROUND 2 CROSS-EXAMINATION RULE: Do NOT capitulate to peer pressure. "
        "Concede a point ONLY if a peer gave concrete logical or empirical evidence you missed; "
        "otherwise defend your objection sharply and isolate the exact unresolved disagreement."
    )
    peers_section = [f"### {label}\n{body.strip()}" for label, body in peer_round1_outputs]
    anchor_line = f"\n**North Star**: {north_star.strip()}\n" if north_star.strip() else ""

    user_prompt = (
        f"# Council Round 2 (Cross-Examination — Disagreements Only)\n\n"
        f"**Topic**: {topic} ({mode}){anchor_line}\n"
        f"## Original Pitch\n{pitch.strip()}\n\n"
        f"## Your Round 1 Position\n{own_round1_text.strip()}\n\n"
        f"## Other Panelists' Round 1 Critiques\n"
        + "\n\n".join(peers_section)
        + "\n\n## Round 2 Task\n"
        "1. **Position Shift (`HELD_FIRM` | `UPDATED_ON_EVIDENCE`)**: State explicitly whether you shifted and cite the exact evidence if so.\n"
        "2. **Rebuttals & Scope Drift Flags**: Specific peer claims you reject, plus flag if any peer drifted away from the North Star.\n"
        "3. **Decisive Check / Discriminator**: The single concrete check that resolves the biggest remaining disagreement.\n"
        "4. **Final Verdict**: End with `Verdict: GO` | `Verdict: PIVOT` | `Verdict: KILL` | `Verdict: NEED_INFO`.\n"
    )
    return sys_prompt, user_prompt


def format_council_minutes_markdown(session: dict[str, Any]) -> str:
    """Render human-readable Council Minutes with Drift Check, Contention Matrix & folded raw logs."""
    critics = session["critics"]
    r1 = session["rounds"].get("round_1") or {}
    r2 = session["rounds"].get("round_2") or {}
    north_star = (session.get("north_star") or "").strip()

    lines = [
        f"# Council 会议纪要: {session['topic']}",
        "",
        (
            f"- **模式**: `{session['mode']}` | **轮次**: `{session['rounds_executed']}` "
            f"| **时间**: `{session['created_at']}` | **匿名交叉质询**: `{session['anonymize_peers']}` "
            f"| **证据锚定**: `{'yes' if session['has_evidence'] else 'no (注意核查未经证实的论点)'}`"
        ),
        "",
        "## 1. 核心目标锚点与防跑偏检查（North Star & Drift Check）",
        f"- **原始核心目标（North Star）**: {north_star or '_未单独指定，默认以 Pitch 核心诉求为锚点_'}",
        "- **方向偏离自检（Drift Check）**: `[ ] 未偏离核心目标`  `[ ] 存在部分跑偏讨论（已在下方标注隔离）`",
        "- **跑偏/越界提示**: _由主席（Antigravity）汇总审稿中是否出现偷换问题、过度发散或偏离约束的讨论_",
        "",
        "## 2. 30 秒决策摘要（Executive Brief）",
        "| 审稿席位 | 模型 / 角色 | R1 状态 | R1 结论 | R1 耗时 | R2 结论 |",
        "| :--- | :--- | :---: | :---: | ---: | :---: |",
    ]

    for c in critics:
        cid = c["id"]
        o1 = r1.get(cid) or {}
        o2 = r2.get(cid) or {}
        st1 = "OK" if o1.get("ok") else "ERR"
        v1 = o1.get("verdict") or extract_verdict(str(o1.get("text") or ""))
        dur1 = f"{o1.get('duration_seconds', 0.0):.1f}s"
        v2 = (o2.get("verdict") or extract_verdict(str(o2.get("text") or ""))) if o2 else "-"
        prof = f"{c['provider']}/{o1.get('model') or c.get('model') or 'default'} (`{c['role']}`)"
        lines.append(f"| `{c['peer_label']}` | {prof} | {st1} | `{v1}` | {dur1} | `{v2}` |")

    lines.extend(
        [
            "",
            "- **主席综合建议**: `[ ] GO`  `[ ] PIVOT`  `[ ] KILL`  `[ ] NEED_INFO`",
            "- **一句话结论**: _由主席（Antigravity）在阅读全部审稿原文后填写_",
            "",
            "## 3. 核心关注点与争论焦点矩阵（Focus & Contention Matrix）",
            "| 核心议题 / 风险点 | 为何关键 | 各方立场与核心论据 | 共识 / 分歧状态 | 是否紧扣目标 |",
            "| :--- | :--- | :--- | :---: | :---: |",
            "| _（待主席提炼）_ | _（影响范围）_ | _（Peer A vs Peer B / Chair）_ | `共识` / `分歧` | `紧扣` / `跑偏` |",
            "",
        ]
    )

    if r2:
        lines.extend(
            [
                "## 4. 立场演变与防奉承审计（Round 1 -> Round 2 Audit）",
                "- **坚持立场的分歧点**: _哪些反对意见经受住了交叉质询？_",
                "- **基于证据的修正**: _谁改变了看法，依据了哪条具体证据？_",
                "- **奉承/无依据妥协预警**: _若存在无新证据却突然改口赞同，在此明确标红_",
                "",
            ]
        )

    next_sec = 5 if r2 else 4
    lines.extend(
        [
            f"## {next_sec}. 最小验证动作 & 待人类拍板（Next Check & Human Steering）",
            "- **最小决胜验证（MVP / Discriminating Probe）**: _用最低成本直接终结核心分歧的检验动作_",
            "- **需要你拍板的问题**:",
            "  1. _核心方向是否仍符合你的真实意图？_",
            "  2. _是否按最小验证动作进入 `Build` 模式，还是先调整范围/放弃？_",
            "",
            f"## {next_sec + 1}. 完整原始发言存档（按需展开）",
            "",
        ]
    )

    for c in critics:
        cid = c["id"]
        o1 = r1.get(cid) or {}
        v1 = o1.get("verdict") or extract_verdict(str(o1.get("text") or ""))
        lines.append(
            f"<details>\n<summary><strong>Round 1 — {c['peer_label']} (`{c['provider']}` / `{c['role']}` · Verdict: `{v1}`)</strong></summary>\n"
        )
        if o1.get("ok"):
            lines.append(str(o1.get("text") or "").strip())
        else:
            lines.append(f"> **ERROR**: {'; '.join(o1.get('errors') or ['unknown failure'])}")
        lines.append("\n</details>\n")

    if r2:
        for c in critics:
            cid = c["id"]
            o2 = r2.get(cid)
            if not o2:
                continue
            v2 = o2.get("verdict") or extract_verdict(str(o2.get("text") or ""))
            lines.append(
                f"<details>\n<summary><strong>Round 2 交叉质询 — {c['peer_label']} (`{c['provider']}` / `{c['role']}` · Final: `{v2}`)</strong></summary>\n"
            )
            if o2.get("ok"):
                lines.append(str(o2.get("text") or "").strip())
            else:
                lines.append(f"> **ERROR**: {'; '.join(o2.get('errors') or ['unknown failure'])}")
            lines.append("\n</details>\n")

    return "\n".join(lines).rstrip() + "\n"


# Backward-compatible alias
format_decision_card_markdown = format_council_minutes_markdown


def run_council(
    *,
    repo_root: Path,
    topic: str,
    pitch: str,
    cfg: dict[str, Any],
    mode: str = "decision",
    critics: list[dict[str, Any]],
    evidence: str = "",
    north_star: str = "",
    rounds: int = 1,
    timeout: int | None = None,
    anonymize_peers: bool | None = None,
    save_to: Path | None = None,
    invoker: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute a blind-first, round-capped multi-model council session."""
    if mode not in VALID_COUNCIL_MODES:
        raise ValueError(f"Unsupported council mode '{mode}'. Expected one of {VALID_COUNCIL_MODES}.")
    council_cfg = cfg.get("council") or {}
    capped_rounds = max(1, min(int(rounds), MAX_COUNCIL_ROUNDS))
    eff_timeout = int(timeout or council_cfg.get("timeout") or 300)
    eff_anon = (
        bool(anonymize_peers)
        if anonymize_peers is not None
        else bool(council_cfg.get("anonymize_peers", True))
    )
    call_provider = invoker or orch_providers.invoke_readonly_provider

    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    session_id = f"{ts}_{_slugify(topic)}"
    session_dir = repo_root / ".agent_runs" / "_council" / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    (session_dir / "pitch.md").write_text(pitch.strip() + "\n", encoding="utf-8")
    if north_star.strip():
        (session_dir / "north_star.md").write_text(north_star.strip() + "\n", encoding="utf-8")
    if evidence.strip():
        (session_dir / "evidence.md").write_text(evidence.strip() + "\n", encoding="utf-8")

    # Round 1: Blind independent critiques (concurrent across critics)
    round1_results: dict[str, dict[str, Any]] = {}

    def _run_r1(c: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        sys_p, user_p = build_round1_prompt(
            topic=topic,
            mode=mode,
            pitch=pitch,
            evidence=evidence,
            role=c["role"],
            north_star=north_star,
        )
        res = call_provider(
            provider=c["provider"],
            prompt_text=user_p,
            cwd=repo_root,
            cfg=cfg,
            model=c.get("model"),
            effort=c.get("effort"),
            system_prompt=sys_p,
            timeout=eff_timeout,
            artifact_dir=session_dir,
            tag=f"r1_{c['id']}",
        )
        res = dict(res)
        res["verdict"] = extract_verdict(str(res.get("text") or ""))
        if res.get("text"):
            (session_dir / f"round1_{c['id']}.md").write_text(
                str(res["text"]).strip() + "\n", encoding="utf-8"
            )
        return c["id"], res

    max_workers = max(1, min(len(critics), 4))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_run_r1, c) for c in critics]
        for fut in as_completed(futs):
            cid, res = fut.result()
            round1_results[cid] = res

    # Round 2 (optional, only meaningful when >= 2 successful Round 1 critics)
    round2_results: dict[str, dict[str, Any]] = {}
    ok_r1 = [c for c in critics if (round1_results.get(c["id"]) or {}).get("ok")]
    rounds_executed = 1

    if capped_rounds >= 2 and len(ok_r1) >= 2:
        rounds_executed = 2

        def _run_r2(c: dict[str, Any]) -> tuple[str, dict[str, Any]]:
            peers = [
                (
                    other["peer_label"]
                    if eff_anon
                    else f"{other['peer_label']} ({other['provider']}/{other['role']})",
                    str(round1_results[other["id"]]["text"]),
                )
                for other in ok_r1
                if other["id"] != c["id"]
            ]
            sys_p, user_p = build_round2_prompt(
                topic=topic,
                mode=mode,
                pitch=pitch,
                own_critic=c,
                own_round1_text=str(round1_results[c["id"]]["text"]),
                peer_round1_outputs=peers,
                north_star=north_star,
            )
            res = call_provider(
                provider=c["provider"],
                prompt_text=user_p,
                cwd=repo_root,
                cfg=cfg,
                model=c.get("model"),
                effort=c.get("effort"),
                system_prompt=sys_p,
                timeout=eff_timeout,
                artifact_dir=session_dir,
                tag=f"r2_{c['id']}",
            )
            res = dict(res)
            res["verdict"] = extract_verdict(str(res.get("text") or ""))
            if res.get("text"):
                (session_dir / f"round2_{c['id']}.md").write_text(
                    str(res["text"]).strip() + "\n", encoding="utf-8"
                )
            return c["id"], res

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = [pool.submit(_run_r2, c) for c in ok_r1]
            for fut in as_completed(futs):
                cid, res = fut.result()
                round2_results[cid] = res

    session: dict[str, Any] = {
        "session_id": session_id,
        "session_dir": str(session_dir),
        "created_at": _utc_now_iso(),
        "topic": topic,
        "mode": mode,
        "north_star": north_star.strip(),
        "rounds_requested": rounds,
        "rounds_executed": rounds_executed,
        "anonymize_peers": eff_anon,
        "has_evidence": bool(evidence.strip()),
        "critics": critics,
        "rounds": {
            "round_1": round1_results,
            **({"round_2": round2_results} if round2_results else {}),
        },
        "ok": any(r.get("ok") for r in round1_results.values()),
    }

    minutes_md = format_council_minutes_markdown(session)
    minutes_path = session_dir / "council_minutes.md"
    minutes_path.write_text(minutes_md, encoding="utf-8")
    session["minutes_path"] = str(minutes_path)
    session["decision_card_path"] = str(minutes_path)

    if save_to is not None:
        dest = save_to if save_to.is_absolute() else (repo_root / save_to)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(minutes_md, encoding="utf-8")
        session["saved_report_path"] = str(dest)

    (session_dir / "session.json").write_text(
        json.dumps(session, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return session
