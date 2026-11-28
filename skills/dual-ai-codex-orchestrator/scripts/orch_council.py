"""Anti-sycophancy multi-model Council / Research Vetting protocol.

Implements literature-grounded, blind-first, round-capped deliberation:
  Round 1: Independent blind critiques across heterogeneous providers/personas (concurrent).
  Round 2 (optional, max 2 rounds total): Anonymized cross-examination on disagreements only.
  Output : Structured Markdown Decision Card (Go / Pivot / Kill + MVP falsification plan).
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
VALID_COUNCIL_MODES = ("research", "architecture")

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
}

MODE_RUBRICS: dict[str, str] = {
    "research": (
        "Evaluate the pitch strictly on these 5 axes (be concrete, cite items from the Evidence "
        "section when available, and explicitly flag unknowns rather than hallucinating citations):\n"
        "1. **Novelty & Prior-Art Risk**: What existing work is closest? Is the delta truly novel or an incremental rebranding?\n"
        "2. **Core Assumption Stress-Test**: Identify the 2-3 load-bearing assumptions and construct the strongest counterexample or failure case.\n"
        "3. **Experimental Rigor & Anti-Leakage**: What baselines, ablations, and anti-reward-hacking controls are mandatory so results aren't illusory?\n"
        "4. **Cheapest Falsification Test (MVP Experiment)**: Design the smallest, fastest experiment that could KILL this idea early if it is wrong.\n"
        "5. **Verdict (`GO` | `PIVOT` | `KILL`)**: Pick exactly one verdict with clear Go/Kill criteria."
    ),
    "architecture": (
        "Evaluate the proposal strictly on these 5 axes:\n"
        "1. **Problem-Solution Fit**: Does this solve the actual bottleneck or introduce unnecessary complexity?\n"
        "2. **Failure Modes & Edge Cases**: List the top 3 ways this breaks in production.\n"
        "3. **Simpler Alternative**: Propose the simplest credible alternative and compare trade-offs.\n"
        "4. **Migration / Rollback & Testability**: How do we validate safely and roll back cleanly?\n"
        "5. **Verdict (`GO` | `PIVOT` | `KILL`)**: Pick exactly one verdict with concrete conditions."
    ),
}

ANTI_SYCOPHANCY_RULES = (
    "STRICT ANTI-SYCOPHANCY PROTOCOL:\n"
    "- Do NOT open with praise (no 'great idea', 'interesting direction', 'you are right').\n"
    "- Do NOT invent citations or papers not provided in Evidence or verified knowledge; mark uncertain literature gaps as [NEEDS LITERATURE CHECK].\n"
    "- Keep your critique crisp, dense, and structured in Markdown (<= 700 words)."
)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "session"


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` for blind Round 1 critique."""
    sys_prompt = f"{_persona_prompt(role)}\n\n{ANTI_SYCOPHANCY_RULES}"
    rubric = MODE_RUBRICS.get(mode, MODE_RUBRICS["research"])
    evidence_block = (
        evidence.strip()
        if evidence.strip()
        else "(No external evidence/literature bundle provided. Flag every novelty claim as [NEEDS LITERATURE CHECK].)"
    )
    user_prompt = (
        f"# Council Round 1 (Blind Independent Critique)\n\n"
        f"**Topic**: {topic}\n"
        f"**Evaluation Mode**: {mode}\n\n"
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

    user_prompt = (
        f"# Council Round 2 (Cross-Examination — Disagreements Only)\n\n"
        f"**Topic**: {topic} ({mode})\n\n"
        f"## Original Pitch\n{pitch.strip()}\n\n"
        f"## Your Round 1 Position\n{own_round1_text.strip()}\n\n"
        f"## Other Panelists' Round 1 Critiques\n"
        + "\n\n".join(peers_section)
        + "\n\n## Round 2 Task\n"
        "1. **Concessions (if any)**: Points where a peer exposed a genuine blind spot in your Round 1 review.\n"
        "2. **Rebuttals**: Specific peer claims you still reject and why.\n"
        "3. **Decisive Experiment / Discriminator**: The single concrete check that resolves the biggest remaining disagreement.\n"
        "4. **Final Verdict (`GO` | `PIVOT` | `KILL`)**: State whether your verdict changed or held firm.\n"
    )
    return sys_prompt, user_prompt


def format_decision_card_markdown(session: dict[str, Any]) -> str:
    """Render a concise, human- & chair-ready Council Decision Card in Markdown."""
    critics = session["critics"]
    r1 = session["rounds"].get("round_1") or {}
    r2 = session["rounds"].get("round_2") or {}

    lines = [
        f"# Council Review: {session['topic']}",
        "",
        f"- **Mode**: `{session['mode']}` | **Rounds**: `{session['rounds_executed']}` | **Created**: `{session['created_at']}`",
        f"- **Anonymized Cross-Exam**: `{session['anonymize_peers']}` | **Evidence Grounded**: `{'yes' if session['has_evidence'] else 'no (flag novelty claims!)'}`",
        "",
        "## Panel Summary",
        "| Critic | Provider / Model | Role | R1 Status | R1 Duration | R2 Status |",
        "| :--- | :--- | :--- | :---: | ---: | :---: |",
    ]
    for c in critics:
        cid = c["id"]
        o1 = r1.get(cid) or {}
        o2 = r2.get(cid) or {}
        st1 = "OK" if o1.get("ok") else "ERR"
        dur1 = f"{o1.get('duration_seconds', 0.0):.1f}s"
        st2 = ("OK" if o2.get("ok") else "ERR") if o2 else "-"
        prof = f"{c['provider']}/{o1.get('model') or c.get('model') or 'default'}"
        lines.append(
            f"| `{c['peer_label']}` (`{cid}`) | `{prof}` | `{c['role']}` | {st1} | {dur1} | {st2} |"
        )

    lines.extend(["", "## Round 1 — Blind Independent Critiques"])
    for c in critics:
        o1 = r1.get(c["id"]) or {}
        lines.append(
            f"\n### {c['peer_label']} — `{c['provider']}` (`{c['role']}`)"
        )
        if o1.get("ok"):
            lines.append(o1.get("text", "").strip())
        else:
            lines.append(f"> **ERROR**: {'; '.join(o1.get('errors') or ['unknown failure'])}")

    if r2:
        lines.extend(["", "## Round 2 — Anonymized Cross-Examination"])
        for c in critics:
            o2 = r2.get(c["id"])
            if not o2:
                continue
            lines.append(
                f"\n### {c['peer_label']} Rebuttal — `{c['provider']}` (`{c['role']}`)"
            )
            if o2.get("ok"):
                lines.append(o2.get("text", "").strip())
            else:
                lines.append(f"> **ERROR**: {'; '.join(o2.get('errors') or ['unknown failure'])}")

    lines.extend(
        [
            "",
            "## Chair Synthesis & Human Decision",
            "- **Final Decision**: `[ ] GO`  `[ ] PIVOT`  `[ ] KILL`",
            "- **Consensus Risks**: _To be synthesized by Chair (Antigravity) & Human_",
            "- **Unresolved Disagreements**: _Highlight where panelists split and why_",
            "- **Minimum Falsifiable Experiment (MVP)**: _Smallest 24–48h check before full implementation_",
        ]
    )
    return "\n".join(lines) + "\n"


def run_council(
    *,
    repo_root: Path,
    topic: str,
    pitch: str,
    cfg: dict[str, Any],
    mode: str = "research",
    critics: list[dict[str, Any]],
    evidence: str = "",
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
        if res.get("text"):
            (session_dir / f"round1_{c['id']}.md").write_text(
                res["text"].strip() + "\n", encoding="utf-8"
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
            if res.get("text"):
                (session_dir / f"round2_{c['id']}.md").write_text(
                    res["text"].strip() + "\n", encoding="utf-8"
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

    card_md = format_decision_card_markdown(session)
    card_path = session_dir / "decision_card.md"
    card_path.write_text(card_md, encoding="utf-8")
    session["decision_card_path"] = str(card_path)

    if save_to is not None:
        dest = save_to if save_to.is_absolute() else (repo_root / save_to)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(card_md, encoding="utf-8")
        session["saved_report_path"] = str(dest)

    (session_dir / "session.json").write_text(
        json.dumps(session, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return session
