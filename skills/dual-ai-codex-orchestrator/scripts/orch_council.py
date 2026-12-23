"""Anti-sycophancy multi-model Council deliberation & human-readable minutes engine.

Supports 4 orthogonal high-stakes evaluation modes:
  - `research`     : scientific ideas, hypotheses, paper directions, Reviewer #2 stress-test
  - `architecture` : system design, tech stack selection, migration/refactor trade-offs
  - `decision`     : product roadmap, priority trade-offs, general high-stakes choices
  - `debug`        : stubborn root-cause diagnosis & failure-mode triage

Protocol guardrails:
  - North-Star scope anchor injected in every round to prevent topic drift.
  - Round 1 opens with a Steelman (2-3 sentences) so humans can spot strawman critiques.
  - Round 1: Concurrent blind independent critiques (zero anchoring bias).
  - Optional pause after Round 1 (`pause_after_r1=True`) + Human Moderator steering
    (`continue_council(..., steer=...)`, inspired by Co-STORM) before Round 2.
  - Auto Early Stopping when the full Round 1 panel returns unanimous GO or KILL,
    overridable via `early_stop=False`.
  - Round 2 (hard-capped at 2 rounds): Anonymized & position-shuffled cross-examination.
  - Output: Human-readable `council_minutes.md` with Drift Check, Mermaid Contention Map,
            Contention Matrix, Unrefuted Minority Report, Sycophancy Audit, Revisit Triggers
            (ADR-ready), and folded verbatim transcripts.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import orch_config
import orch_providers

MAX_COUNCIL_ROUNDS = 2
CHAIR_SYNTHESIS_START = "<!-- council:chair-synthesis:start -->"
CHAIR_SYNTHESIS_END = "<!-- council:chair-synthesis:end -->"
_DRIFT_CHECK_FIELD = "- **方向偏离自检（Drift Check）**: "
_EXECUTIVE_BRIEF_HEADING = "## 2. 30 秒决策摘要（Executive Brief）"
_PANEL_VERDICTS_HEADING = "### 审稿席位速览（Panel Verdicts）"
VALID_COUNCIL_MODES = ("research", "architecture", "decision", "debug")
VALID_COUNCIL_DETAILS = ("full", "brief")

PROFILE_DEFAULT_COUNCIL_MODE: dict[str, str] = {
    "research": "research",
    "engineering": "architecture",
    "hybrid": "decision",
}

MODE_DEFAULT_COUNCIL_TIER: dict[str, str] = {
    "research": "hard",        # latest gpt-*-astra (xhigh) — high-stakes scientific direction vetting
    "architecture": "medium",  # latest gpt-*-astra (high)
    "decision": "medium",      # latest gpt-*-astra (high)
    "debug": "medium",         # latest gpt-*-astra (high)
}

PERSONA_INSTRUCTIONS: dict[str, str] = {
    "reviewer2": (
        "You are an uncompromising top-tier venue Reviewer #2 / Area Chair. "
        "Stress-test the proposal for fatal flaws, prior-art collisions, load-bearing hidden assumptions, "
        "and baseline/evaluation pitfalls before compute or engineering time is spent. Never flatter — "
        "and whenever a flaw is fixable, state the sharpest constructive reformulation that preserves the North Star."
    ),
    "premortem": (
        "You are a Premortem Risk Analyst. Assume this proposal or direction has FAILED "
        "catastrophically 6 months from now. Trace backward to the top concrete, mechanical causes "
        "of failure, distinguish fatal design dead-ends from fixable gaps, and state the minimal structural safeguard."
    ),
    "theory_critic": (
        "You are a formal theory and methodology skeptic. Focus on mathematical soundness, "
        "assumption chaining, explicit counterexamples that break the core claim, whether the proposed "
        "mechanism truly explains the expected gain, and how to tighten the formulation if salvageable."
    ),
    "systems_critic": (
        "You are a pragmatic systems and empirical evaluation skeptic. Focus on real-world bottlenecks, "
        "compute/memory/latency reality, confounding variables, ablation necessity, and the "
        "cheapest experiment that could falsify or validate the core bet within 48 hours."
    ),
    "architect": (
        "You are a principal systems architect conducting an adversarial yet constructive design review. "
        "Attack accidental complexity, production failure modes, tight coupling, and operational risk — "
        "and contrast directly against the strongest simpler architecture."
    ),
    "security_critic": (
        "You are a red-team security and reliability auditor. Probe trust boundaries, abuse cases, "
        "data leakage, failure recovery, and silent corruption scenarios with concrete exploit/failure paths."
    ),
    "product_critic": (
        "You are a sharp strategy and decision skeptic. Challenge proxy-metric traps, sunk-cost fallacies, "
        "opportunity costs, irreversibility (one-way vs two-way doors), and unvalidated assumptions."
    ),
    "debugger": (
        "You are a staff-level incident investigator performing blind root-cause analysis. "
        "Distrust premature hypotheses, inspect real code/logs when accessible, rank competing causal mechanisms "
        "by evidence fit, and design the fastest discriminating probe."
    ),
}

MODE_RUBRICS: dict[str, str] = {
    "research": (
        "Use these diagnostic lenses (collapse non-issues to 1 line; go deep with full derivations, "
        "counterexamples, or repo `file:line` citations on the 1-3 load-bearing risks; mark uncertain literature "
        "gaps as `[NEEDS LITERATURE CHECK]`):\n"
        "- **Novelty & Prior-Art Collision**: Closest existing work — genuine mechanism delta or incremental rebranding?\n"
        "- **Core Assumption Counterexample**: Load-bearing assumptions and the sharpest mathematical/empirical counterexample.\n"
        "- **Experimental Rigor & Anti-Leakage**: Mandatory baselines, ablations, and anti-reward-hacking controls.\n"
        "- **Cheapest Falsification MVP & Constructive Salvage**: Fastest experiment to KILL/validate early, plus any tighter formulation that rescues the North Star if pivoting.\n"
        "- **Verdict**: End with a line `Verdict: GO` | `Verdict: PIVOT` | `Verdict: KILL` | `Verdict: NEED_INFO` and explicit pass/fail criteria."
    ),
    "architecture": (
        "Use these diagnostic lenses (collapse non-issues to 1 line; anchor load-bearing claims to concrete "
        "repository files, interfaces, or metrics, marking unverified assumptions as `[UNVERIFIED CLAIM]`):\n"
        "- **Problem-Solution Fit**: Solves the real bottleneck or introduces accidental complexity?\n"
        "- **Production Failure Modes**: Concrete concurrency, state, recovery, or scale failure traces.\n"
        "- **Strongest Simpler Alternative**: What is the cleanest simpler design that still meets the North Star, and its exact trade-off?\n"
        "- **Migration, Rollback & Verification**: Safest incremental rollout, 0-token verification gate, and rollback path.\n"
        "- **Verdict**: End with a line `Verdict: GO` | `Verdict: PIVOT` | `Verdict: KILL` | `Verdict: NEED_INFO`."
    ),
    "decision": (
        "Use these diagnostic lenses (collapse non-issues to 1 line; focus full analytical depth on the decisive trade-offs):\n"
        "- **Goal Framing**: Solving the true North Star or optimizing a proxy/wrong problem?\n"
        "- **Opportunity Cost & Lock-In**: What high-value option are we giving up or locking ourselves out of?\n"
        "- **Downside & Reversibility**: Worst credible failure mode, one-way vs two-way door analysis, and constructive alternative.\n"
        "- **Cheapest Information Probe**: Fastest low-cost action to collapse uncertainty before committing.\n"
        "- **Verdict**: End with a line `Verdict: GO` | `Verdict: PIVOT` | `Verdict: KILL` | `Verdict: NEED_INFO`."
    ),
    "debug": (
        "Perform blind root-cause triage using these lenses (actively inspect repository code/configs/logs when "
        "available; cite exact `file:line` or stack frames; mark unverified guesses as `[UNVERIFIED HYPOTHESIS]`):\n"
        "- **Competing Root-Cause Hypotheses (Top 3)**: Rank distinct causal mechanisms (break single-hypothesis anchoring).\n"
        "- **Evidence Fit & Contradictions**: Which observed facts/code paths support or falsify each hypothesis?\n"
        "- **Missing Invariant / Telemetry**: Crucial state, boundary condition, or log not yet checked.\n"
        "- **Fastest Discriminating Probe**: Minimal read-only test or instrumentation that eliminates >=2 hypotheses in one shot.\n"
        "- **Verdict**: End with a line `Verdict: GO` (verified root cause & fix path) | `Verdict: PIVOT` (reframe symptom) | `Verdict: NEED_INFO` (run probe first)."
    ),
}

_SHARED_CRITIQUE_RULES = (
    "- NO EMPTY PRAISE: Do NOT flatter ('great idea', 'interesting direction', 'you are right').\n"
    "- SCOPE GUARD: Stay anchored to the North Star goal. If you challenge the goal itself, tag "
    "that point `[SCOPE CHALLENGE]` instead of silently changing the subject.\n"
    "- ACTIVE REPO VERIFICATION: Treat the Pitch and Evidence bundle as starting claims, NOT ground truth. "
    "When running inside a repository with read-only tools, actively inspect referenced source files, configs, "
    "tests, or logs to verify load-bearing assumptions directly rather than relying solely on second-hand summaries.\n"
    "- CONSTRUCTIVE SALVAGE: Do NOT stop at clever nihilism. When recommending `PIVOT` (or flagging a major flaw), "
    "propose the sharpest concrete reformulation or simpler design that rescues the North Star; reserve `KILL` for "
    "cases where the North Star or core mechanism is fundamentally broken, and prove why.\n"
    "- FACT ANCHORING & UNCONSTRAINED DEPTH: Never invent citations; mark unknowns as `[NEEDS CHECK]`. "
    "Collapse non-issues to a single line and spend full, unconstrained analytical depth (complete derivations, "
    "counterexamples, exact `file:line` traces) on the 1-3 decisive risks — no arbitrary word limit."
)

ANTI_SYCOPHANCY_RULES = (
    "STRICT ANTI-SYCOPHANCY, STEELMAN & SCOPE-GUARD PROTOCOL:\n"
    "- STEELMAN FIRST: Open with a 2-3 sentence `## Steelman` section stating the strongest, most "
    "charitable version of the proposal and the exact conditions under which it would succeed — "
    "so the human can verify you understood it and are NOT attacking a strawman — BEFORE critiquing.\n"
    + _SHARED_CRITIQUE_RULES
)
ROUND2_ANTI_SYCOPHANCY_RULES = "STRICT ANTI-SYCOPHANCY & SCOPE-GUARD PROTOCOL:\n" + _SHARED_CRITIQUE_RULES


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "session"


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_council_report_path(repo_root: Path, cfg: dict[str, Any], topic: str) -> Path:
    """Return a non-colliding default archive path under `<council_dir>/<YYYYMMDD>-<slug>.md`."""
    council_dir = orch_config.get_docs_paths(repo_root, cfg)["council_dir"]
    day = datetime.now(UTC).strftime("%Y%m%d")
    slug = _slugify(topic)
    base = council_dir / f"{day}-{slug}.md"
    if not base.exists():
        return base
    idx = 2
    while True:
        cand = council_dir / f"{day}-{slug}-{idx}.md"
        if not cand.exists():
            return cand
        idx += 1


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


def resolve_council_detail(
    explicit_detail: str | None,
    cfg: dict[str, Any],
    *,
    brief: bool = False,
) -> str:
    """Resolve output minutes density (`full` 7-section ADR vs `brief` 3-block second-opinion)."""
    if brief:
        return "brief"
    if explicit_detail:
        clean = explicit_detail.strip().lower()
        if clean not in VALID_COUNCIL_DETAILS:
            raise ValueError(
                f"Unsupported council detail '{explicit_detail}'. Expected one of {VALID_COUNCIL_DETAILS}."
            )
        return clean
    configured = str((cfg.get("council") or {}).get("default_detail") or "full").strip().lower()
    return configured if configured in VALID_COUNCIL_DETAILS else "full"


def build_chair_blind_critic(chair_model: str | None = None) -> dict[str, Any]:
    """Construct a precomputed Round 1 blind panelist entry for the host Chair (Antigravity)."""
    return {
        "id": "c0_antigravity_blind",
        "peer_label": "Peer A",
        "provider": "antigravity",
        "role": "independent_blind",
        "model": (chair_model or "").strip() or "host-chair",
        "effort": None,
        "precomputed": True,
    }


def resolve_max_rounds(cfg: dict[str, Any]) -> int:
    """Resolve the configured round limit within the council protocol's hard cap."""
    value = (cfg.get("council") or {}).get("max_rounds")
    if value is None or value == "":
        return MAX_COUNCIL_ROUNDS
    return max(1, min(int(value), MAX_COUNCIL_ROUNDS))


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


def should_early_stop(
    round1_results: dict[str, dict[str, Any]], ok_critics: list[dict[str, Any]],
    *, total_requested: int | None = None,
) -> tuple[bool, str | None]:
    """Skip Round 2 only for a full panel's unanimous GO or KILL."""
    eff_total = total_requested if total_requested is not None else len(ok_critics)
    if len(ok_critics) < 2 or len(ok_critics) < eff_total:
        return False, None
    verdicts = [
        str((round1_results.get(c["id"]) or {}).get("verdict") or "-") for c in ok_critics
    ]
    if verdicts[0] in ("GO", "KILL") and len(set(verdicts)) == 1:
        unanimous = verdicts[0]
        return (
            True,
            (
                f"Unanimous Round 1 verdict (`{unanimous}`) across {len(ok_critics)}/{eff_total} requested critics; "
                "auto-stopped before Round 2 to save cost and avoid forced nitpicking."
            ),
        )
    return False, None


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
    *,
    mode: str | None = None,
    tier: str | None = None,
    effort: str | None = None,
) -> list[dict[str, Any]]:
    """Resolve critic list and apply tier/effort defaults cleanly per provider.

    Precedence per critic:
      1. Explicit per-critic `provider:role:model:effort`
      2. CLI `--tier` / `--effort` (for `codex`, applies `(model, effort)` from `[tiers]`;
         for non-Codex providers like `claude`, preserves their own default model and applies `effort`)
      3. Mode default tier (`research` -> `hard` [latest `gpt-*-astra`/`xhigh`]; others -> `medium` [latest `gpt-*-astra`/`high`])
      4. Provider `[providers.<name>]` defaults
    """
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

    tiers_cfg = cfg.get("tiers") or {}
    eff_tier = tier or (MODE_DEFAULT_COUNCIL_TIER.get(mode, "medium") if mode else None)
    tier_spec = tiers_cfg.get(eff_tier) if (eff_tier and isinstance(tiers_cfg.get(eff_tier), dict)) else {}
    tier_model = str(tier_spec["model"]) if tier_spec.get("model") else None
    tier_effort = str(tier_spec["effort"]) if tier_spec.get("effort") else None

    providers_cfg = cfg.get("providers") or {}
    resolved: list[dict[str, Any]] = []
    for i, item in enumerate(raw_items):
        c = parse_critic_spec(item, idx=i)
        prov_spec = providers_cfg.get(c["provider"]) if isinstance(providers_cfg.get(c["provider"]), dict) else {}
        if c["provider"] == "codex":
            if c["model"]:
                c["model"] = orch_config.resolve_codex_model_alias(c["model"])
            else:
                c["model"] = tier_model or (str(prov_spec["default_model"]) if prov_spec.get("default_model") else None)
            if not c["effort"]:
                c["effort"] = effort or tier_effort or (str(prov_spec["default_effort"]) if prov_spec.get("default_effort") else None)
        else:
            if not c["model"] and prov_spec.get("default_model"):
                c["model"] = str(prov_spec["default_model"])
            if not c["effort"]:
                c["effort"] = effort or (str(prov_spec["default_effort"]) if prov_spec.get("default_effort") else tier_effort)
        if eff_tier:
            c["tier"] = eff_tier
        resolved.append(c)
    return resolved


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
    human_steering: str = "",
    evidence: str = "",
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` for capped Round 2 cross-examination."""
    sys_prompt = (
        f"{_persona_prompt(own_critic['role'])}\n\n"
        f"{ROUND2_ANTI_SYCOPHANCY_RULES}\n"
        "- ROUND 2 CROSS-EXAMINATION RULE: Do NOT capitulate to peer pressure. "
        "Concede a point ONLY if a peer gave concrete logical or empirical evidence you missed; "
        "otherwise defend your objection sharply and isolate the exact unresolved disagreement."
    )
    peers_section = [f"### {label}\n{body.strip()}" for label, body in peer_round1_outputs]
    evidence_section = (
        f"## Grounding Evidence & Context (Shared Reference)\n{evidence.strip()}\n\n"
        if evidence.strip() else ""
    )
    anchor_line = f"\n**North Star**: {north_star.strip()}\n" if north_star.strip() else ""
    steer_section = (
        f"\n## Human Moderator Steering (Mandatory Course-Correction After Round 1)\n"
        f"{human_steering.strip()}\n"
        if human_steering.strip()
        else ""
    )

    user_prompt = (
        f"# Council Round 2 (Cross-Examination — Disagreements Only)\n\n"
        f"**Topic**: {topic} ({mode}){anchor_line}"
        f"{steer_section}\n"
        f"## Original Pitch\n{pitch.strip()}\n\n"
        f"{evidence_section}"
        f"## Your Round 1 Position\n{own_round1_text.strip()}\n\n"
        f"## Other Panelists' Round 1 Critiques (Order Shuffled)\n"
        + "\n\n".join(peers_section)
        + "\n\n## Round 2 Task\n"
        "1. **Position Shift (`HELD_FIRM` | `UPDATED_ON_EVIDENCE`)**: State explicitly whether you shifted and cite the exact evidence if so.\n"
        "2. **Rebuttals & Scope Drift Flags**: Specific peer claims you reject, plus flag if any peer drifted away from the North Star or Human Steering.\n"
        "3. **Unrefuted Minority Objection (if any)**: State clearly if you hold a dissenting risk that peers failed to refute.\n"
        "4. **Decisive Check / Discriminator**: The single concrete check that resolves the biggest remaining disagreement.\n"
        "5. **Final Verdict**: End with `Verdict: GO` | `Verdict: PIVOT` | `Verdict: KILL` | `Verdict: NEED_INFO`.\n"
    )
    return sys_prompt, user_prompt


def _mermaid_safe(text: str, limit: int = 44) -> str:
    clean = re.sub(r'["`\[\]\r\n]+', " ", text).strip()
    return (clean[: limit - 1] + "…") if len(clean) > limit else (clean or "Topic")


def format_council_minutes_markdown(session: dict[str, Any]) -> str:
    """Render human-readable Council Minutes with Drift Check, Mermaid map, Minority Report & ADR."""
    critics = session["critics"]
    r1 = session["rounds"].get("round_1") or {}
    r2 = session["rounds"].get("round_2") or {}
    north_star = (session.get("north_star") or "").strip()
    human_steering = (session.get("human_steering") or "").strip()
    status = str(session.get("status") or "COMPLETED")
    detail = str(session.get("detail") or "full").strip().lower()

    failed_r1 = [c["peer_label"] for c in critics if not (r1.get(c["id"]) or {}).get("ok")]

    lines = [
        f"# Council 会议纪要: {session['topic']}",
        "",
        (
            f"- **状态**: `{status}` | **模式**: `{session['mode']}` | **篇幅**: `{detail}` | **轮次**: `{session['rounds_executed']}` "
            f"| **时间**: `{session['created_at']}` | **匿名+乱序交叉质询**: `{session['anonymize_peers']}` "
            f"| **证据锚定**: `{'yes' if session['has_evidence'] else 'no (注意核查未经证实的论点)'}`"
        ),
        f"- **Session ID**: `{session['session_id']}`",
    ]

    if failed_r1:
        lines.append(
            f"- **席位降级提示（Degraded Panel）**: {len(critics) - len(failed_r1)}/{len(critics)} "
            f"席返回有效结果。`{', '.join(failed_r1)}` 未返回有效结果，降级评审不能触发一致早停。"
        )
    if session.get("early_stopped"):
        lines.append(
            f"- **自动早停（Early Stopping）**: {session.get('early_stop_reason')}"
        )
    if status == "PAUSED_AFTER_R1":
        lines.append(
            f"- **等待人类中途纠偏**: 可查看下方 Round 1 盲审速览，随后执行 "
            f"`codex-orch council --continue-session {session['session_id']} --steer \"你的纠偏指令\"` 进入 Round 2。"
        )

    lines.extend(
        [
            "",
            f"- **原始核心目标（North Star）**: {north_star or '_未单独指定，默认以 Pitch 核心诉求为锚点_'}",
        ]
    )
    if human_steering:
        lines.append(f"- **人类中途纠偏指令（Round 1 -> Round 2 Steering）**: {human_steering}")
    lines.extend(
        [
            "",
            _PANEL_VERDICTS_HEADING,
            "",
            "| 审稿席位 | 模型 / 角色 | R1 状态 | R1 结论 | R1 耗时 |"
            + (" R2 状态 | R2 结论 | R2 耗时 |" if r2 else " R2 结论 |"),
            "| :--- | :--- | :---: | :---: | ---: |" + (" :---: | :---: | ---: |" if r2 else " :---: |"),
        ]
    )

    for c in critics:
        cid = c["id"]
        o1 = r1.get(cid) or {}
        o2 = r2.get(cid) or {}
        st1 = "OK" if o1.get("ok") else "ERR"
        v1 = o1.get("verdict") or extract_verdict(str(o1.get("text") or ""))
        dur1 = f"{o1.get('duration_seconds', 0.0):.1f}s"
        v2 = (o2.get("verdict") or extract_verdict(str(o2.get("text") or ""))) if o2 else "-"
        used_model = o1.get("model") or c.get("model") or "default"
        used_effort = o1.get("effort") or c.get("effort")
        eff_suffix = f" ({used_effort})" if used_effort else ""
        prof = f"`{c['provider']}/{used_model}{eff_suffix}` (`{c['role']}`)"
        r2_cells = f" `{v2}` |"
        if r2:
            st2 = ("OK" if o2.get("ok") else "ERR") if o2 else "-"
            dur2 = f"{o2.get('duration_seconds', 0.0):.1f}s" if o2 else "-"
            r2_cells = f" {st2} | `{v2}` | {dur2} |"
        lines.append(f"| `{c['peer_label']}` | {prof} | {st1} | `{v1}` | {dur1} |{r2_cells}")

    if detail == "brief":
        lines.extend(
            [
                "",
                CHAIR_SYNTHESIS_START,
                "",
                "## 1. 结论与异构盲审核心分歧（Verdict & Key Delta）",
                "",
                "- **主席综合建议**: `[ ] GO`  `[ ] PIVOT`  `[ ] KILL`  `[ ] NEED_INFO`",
                "- **一句话结论与各方核心分歧**: _由主席（Antigravity）对比各方独立盲审后直击要害填写（无跑偏则免填冗余表格）_",
                "",
                "## 2. 未被击破的致命风险与建设性修正（Fatal Risks & Constructive Salvage）",
                "- **关键风险 / 少数派保留警告**: _严禁按票数淹没未被证据击破的有效异议；若无则写“无”_",
                "- **建设性修正方案（若需 `PIVOT`）**: _能保住 North Star 的更简架构或更严密表述_",
                "",
                "## 3. 最小决胜验证动作（Cheapest Falsification / Probe）",
                "- **下一步最小验证**: _用最低成本直接终结分歧的实验、探针或拍板问题_",
                "",
                CHAIR_SYNTHESIS_END,
                "",
                "## 4. 完整原始发言存档（按需展开）",
                "",
            ]
        )
    else:
        # Compact Mermaid overview skeleton (Chair enriches labels during synthesis)
        mermaid_lines = [
            "```mermaid",
            "flowchart LR",
            f'    NS["North Star: {_mermaid_safe(north_star or session["topic"])}"]',
        ]
        for idx, c in enumerate(critics, start=1):
            cid = c["id"]
            o_last = r2.get(cid) or r1.get(cid) or {}
            v_last = o_last.get("verdict") or extract_verdict(str(o_last.get("text") or ""))
            mermaid_lines.append(
                f'    P{idx}["{c["peer_label"]} ({c["role"]}): {v_last}"]'
            )
            mermaid_lines.append(f"    NS --> P{idx}")
            mermaid_lines.append(f"    P{idx} --> D")
        mermaid_lines.append('    D["Chair & Human Decision (GO / PIVOT / KILL)"]')
        mermaid_lines.append("```")

        lines.extend(
            [
                "",
                CHAIR_SYNTHESIS_START,
                "",
                "## 1. 核心目标锚点与防跑偏检查（North Star & Drift Check）",
                "",
                f"{_DRIFT_CHECK_FIELD}`[ ] 未偏离核心目标`  `[ ] 存在部分跑偏讨论（已在下方标注隔离）`",
                "- **Steelman 理解核对**: _审稿人开篇 2–3 句复述是否准确理解了你的原意，还是在打稻草人？_",
                "- **跑偏/越界提示**: _由主席（Antigravity）汇总审稿中是否出现偷换问题、过度发散或偏离约束的讨论_",
                "",
                _EXECUTIVE_BRIEF_HEADING,
                "",
                "- **主席综合建议**: `[ ] GO`  `[ ] PIVOT`  `[ ] KILL`  `[ ] NEED_INFO`",
                "- **一句话结论**: _由主席（Antigravity）在阅读全部审稿原文后填写_",
                "",
                "### 辩论全景图（5 秒看全局）",
                *mermaid_lines,
                "",
                "## 3. 核心关注点与争论焦点矩阵（Focus & Contention Matrix）",
                "| 核心议题 / 风险点 | 为何关键 | 各方立场与核心论据 | 共识 / 分歧状态 | 是否紧扣目标 |",
                "| :--- | :--- | :--- | :---: | :---: |",
                "| _（待主席提炼）_ | _（影响范围）_ | _（Peer A vs Peer B / Chair）_ | `共识` / `分歧` | `紧扣` / `跑偏` |",
                "",
                "## 4. 未被反驳的少数派保留意见（Unrefuted Minority Report）",
                "> **防共识坍塌铁律**：严禁按票数淹没少数派有效异议；任何未被正面逻辑或证据击破的少数派警告必须在此单独高亮。",
                "- _（若存在未被反驳的少数派核心风险，由主席在此逐条列出；若无则写“无”）_",
                "",
            ]
        )

        include_r2_audit = bool(r2) or status == "PAUSED_AFTER_R1"
        if include_r2_audit:
            lines.extend(
                [
                    "## 5. 立场演变与防奉承审计（Round 1 -> Round 2 Audit）",
                    "- **坚持立场的分歧点（`HELD_FIRM`）**: _哪些反对意见经受住了交叉质询？_",
                    "- **基于证据的修正（`UPDATED_ON_EVIDENCE`）**: _谁改变了看法，依据了哪条具体证据？_",
                    "- **奉承/无依据妥协预警**: _若存在无新证据却突然改口赞同，在此明确标红_",
                    "",
                ]
            )

        next_sec = 6 if include_r2_audit else 5
        lines.extend(
            [
                f"## {next_sec}. 最小验证动作、人类拍板与推翻条件（ADR 留档区）",
                "- **最小决胜验证（MVP / Discriminating Probe）**: _用最低成本直接终结核心分歧的检验动作_",
                "- **需要你拍板的问题**:",
                "  1. _审稿人的 Steelman 复述是否准确？核心方向有没有被带偏？_",
                "  2. _是否按最小验证动作进入 `Build` 模式，还是先调整范围 / 放弃？_",
                "- **最终决策与推翻条件（Revisit Triggers — 便于日后复盘）**:",
                "  - **最终拍板**: `[ ] GO`  `[ ] PIVOT`  `[ ] KILL`  `[ ] NEED_INFO`",
                "  - **否决的替代方案及原因**: _记录放弃了哪条路、为什么_",
                "  - **Revisit Triggers（触发重新评估的条件）**: _当什么新数据/指标/成本变化出现时，应推翻今天这个决定？_",
                "",
                CHAIR_SYNTHESIS_END,
                "",
                f"## {next_sec + 1}. 完整原始发言存档（按需展开）",
                "",
            ]
        )

    for c in critics:
        cid = c["id"]
        o1 = r1.get(cid) or {}
        v1 = o1.get("verdict") or extract_verdict(str(o1.get("text") or ""))
        m1 = o1.get("model") or c.get("model") or "default"
        e1 = o1.get("effort") or c.get("effort")
        prof1 = f"`{c['provider']}/{m1}` (`{e1}`)" if e1 else f"`{c['provider']}/{m1}`"
        lines.append(
            f"<details>\n<summary><strong>Round 1 — {c['peer_label']} ({prof1} / `{c['role']}` · Verdict: `{v1}`)</strong></summary>\n"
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
            m2 = o2.get("model") or c.get("model") or "default"
            e2 = o2.get("effort") or c.get("effort")
            prof2 = f"`{c['provider']}/{m2}` (`{e2}`)" if e2 else f"`{c['provider']}/{m2}`"
            lines.append(
                f"<details>\n<summary><strong>Round 2 交叉质询 — {c['peer_label']} ({prof2} / `{c['role']}` · Final: `{v2}`)</strong></summary>\n"
            )
            if o2.get("ok"):
                lines.append(str(o2.get("text") or "").strip())
            else:
                lines.append(f"> **ERROR**: {'; '.join(o2.get('errors') or ['unknown failure'])}")
            lines.append("\n</details>\n")

    return "\n".join(lines).rstrip() + "\n"


# Backward-compatible alias
format_decision_card_markdown = format_council_minutes_markdown


def _run_round2(
    *,
    repo_root: Path,
    session_dir: Path,
    topic: str,
    mode: str,
    pitch: str,
    north_star: str,
    human_steering: str,
    evidence: str = "",
    ok_r1: list[dict[str, Any]],
    round1_results: dict[str, dict[str, Any]],
    cfg: dict[str, Any],
    eff_timeout: int,
    eff_anon: bool,
    call_provider: Callable[..., dict[str, Any]],
    shuffle_seed: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Run Round 2 cross-examination with position-shuffled peer presentation."""
    round2_results: dict[str, dict[str, Any]] = {}
    rng = random.Random(shuffle_seed) if shuffle_seed is not None else random.SystemRandom()

    def _exec_one(c: dict[str, Any], peers_payload: list[tuple[str, str]]) -> tuple[str, dict[str, Any]]:
        sys_p, user_p = build_round2_prompt(
            topic=topic,
            mode=mode,
            pitch=pitch,
            own_critic=c,
            own_round1_text=str(round1_results[c["id"]]["text"]),
            peer_round1_outputs=peers_payload,
            north_star=north_star,
            human_steering=human_steering,
            evidence=evidence,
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

    # Pre-shuffle peers per external critic deterministically on the main thread (mitigates position bias).
    # Precomputed blind stances (e.g. Antigravity's `--chair-stance-file`) participate as anonymized peer inputs
    # for external critics to cross-examine without spawning a subprocess of their own.
    prepared: list[tuple[dict[str, Any], list[tuple[str, str]]]] = []
    for c in ok_r1:
        if c.get("precomputed"):
            continue
        others = [other for other in ok_r1 if other["id"] != c["id"]]
        rng.shuffle(others)
        peers_payload = [
            (
                f"Peer #{i + 1}"
                if eff_anon
                else f"{other['peer_label']} ({other['provider']}/{other['role']})",
                str(round1_results[other["id"]]["text"]),
            )
            for i, other in enumerate(others)
        ]
        prepared.append((c, peers_payload))

    if not prepared:
        return round2_results

    max_workers = max(1, min(len(prepared), 4))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_exec_one, c, peers_payload) for c, peers_payload in prepared]
        for fut in as_completed(futs):
            cid, res = fut.result()
            round2_results[cid] = res
    return round2_results


def _persist_session(
    repo_root: Path,
    session_dir: Path,
    session: dict[str, Any],
    save_to: Path | None = None,
    no_save: bool = False,
) -> dict[str, Any]:
    generated = format_council_minutes_markdown(session).encode("utf-8")
    start = CHAIR_SYNTHESIS_START.encode()
    end = CHAIR_SYNTHESIS_END.encode()
    header, remainder = generated.split(start, 1)
    chair, transcripts = remainder.split(end, 1)
    new_chair_hash = hashlib.sha256(chair).hexdigest()
    prev_chair_hash = session.get("generated_chair_hash")

    def write_minutes(path: Path, previous_hash: str | None) -> None:
        content = generated
        if path.is_file():
            existing = path.read_bytes()
            existing_header, has_start, tail = existing.partition(start)
            old_chair, has_end, _ = tail.partition(end)
            if has_start and has_end:
                edited = previous_hash and hashlib.sha256(old_chair).hexdigest() != previous_hash
                chair_to_write = old_chair if edited else chair

                # Earlier marked minutes placed the Drift Check above the synthesis marker.
                drift_field = _DRIFT_CHECK_FIELD.encode()
                brief_heading = _EXECUTIVE_BRIEF_HEADING.encode()
                _, has_drift, old_drift = existing_header.partition(b"\n" + drift_field)
                old_fields, has_brief, _ = old_drift.partition(b"\n" + brief_heading)
                if has_drift and has_brief and _PANEL_VERDICTS_HEADING.encode() not in existing_header:
                    drift_intro, _, _ = chair.partition(drift_field)
                    _, _, generated_brief = chair.partition(brief_heading)
                    brief_body = old_chair if edited else generated_brief
                    chair_to_write = drift_intro + drift_field + old_fields + b"\n" + brief_heading + brief_body

                content = header + start + chair_to_write + end + transcripts
            elif session.get("generated_minutes_hash") != hashlib.sha256(existing).hexdigest():
                _, _, metadata_and_table = header.partition(b"\n\n")
                content = existing + "\n\n## Round 2 增量更新\n\n".encode() + metadata_and_table + transcripts
        path.write_bytes(content)

    minutes_path = session_dir / "council_minutes.md"
    write_minutes(minutes_path, prev_chair_hash)
    session["minutes_path"] = str(minutes_path)
    session["decision_card_path"] = str(minutes_path)

    target_save = save_to
    if target_save is None and session.get("saved_report_path"):
        target_save = Path(str(session["saved_report_path"]))
    if target_save is not None and not no_save:
        dest = target_save if target_save.is_absolute() else (repo_root / target_save)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # A --no-save continuation may leave the archive a generation behind the local minutes.
        archive_hash = session.get("saved_generated_chair_hash", prev_chair_hash)
        if dest.resolve() != minutes_path.resolve():
            write_minutes(dest, archive_hash)
        session["saved_report_path"] = str(dest)
        session["saved_generated_chair_hash"] = new_chair_hash

    session["generated_chair_hash"] = new_chair_hash
    session["generated_minutes_hash"] = hashlib.sha256(generated).hexdigest()
    (session_dir / "session.json").write_text(
        json.dumps(session, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return session


def resolve_council_session_dir(repo_root: Path, session_ref: str) -> Path:
    """Resolve `latest`, a session_id under `.agent_runs/_council/`, or an explicit path."""
    council_root = repo_root / ".agent_runs" / "_council"
    ref = session_ref.strip()
    if ref == "latest":
        if not council_root.is_dir():
            raise FileNotFoundError("No previous council sessions found under `.agent_runs/_council/`.")
        dirs = sorted(
            (p for p in council_root.iterdir() if p.is_dir() and (p / "session.json").is_file()),
            key=lambda p: p.name,
        )
        if not dirs:
            raise FileNotFoundError("No previous council sessions found under `.agent_runs/_council/`.")
        return dirs[-1]

    candidate = Path(ref).expanduser()
    if candidate.is_file() and candidate.name == "session.json":
        return candidate.parent
    if candidate.is_dir() and (candidate / "session.json").is_file():
        return candidate
    by_id = council_root / ref
    if by_id.is_dir() and (by_id / "session.json").is_file():
        return by_id
    raise FileNotFoundError(f"Council session not found: '{session_ref}'")


def _staging_parent(repo_root: Path) -> Path | None:
    """Keep transcripts outside the checkout even when TMPDIR points into it."""
    root = repo_root.resolve()
    if Path(tempfile.gettempdir()).resolve().is_relative_to(root):
        if root == root.parent:
            raise ValueError("Council staging requires a directory outside the repository.")
        return root.parent
    return None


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
    chair_stance: str = "",
    chair_model: str | None = None,
    detail: str | None = None,
    rounds: int = 1,
    pause_after_r1: bool = False,
    early_stop: bool = True,
    timeout: int | None = None,
    anonymize_peers: bool | None = None,
    save_to: Path | None = None,
    invoker: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute a blind-first, round-capped multi-model council session."""
    if mode not in VALID_COUNCIL_MODES:
        raise ValueError(f"Unsupported council mode '{mode}'. Expected one of {VALID_COUNCIL_MODES}.")
    eff_detail = resolve_council_detail(detail, cfg)
    council_cfg = cfg.get("council") or {}
    capped_rounds = max(1, min(int(rounds), resolve_max_rounds(cfg)))
    eff_timeout = int(timeout or council_cfg.get("timeout") or 300)
    eff_anon = (
        bool(anonymize_peers)
        if anonymize_peers is not None
        else bool(council_cfg.get("anonymize_peers", True))
    )
    call_provider = invoker or orch_providers.invoke_readonly_provider

    clean_chair_stance = chair_stance.strip()
    panel_critics: list[dict[str, Any]] = []
    if clean_chair_stance:
        panel_critics.append(build_chair_blind_critic(chair_model))
        for idx, c in enumerate(critics, start=1):
            shifted = dict(c)
            shifted["peer_label"] = f"Peer {chr(ord('A') + (idx % 26))}"
            panel_critics.append(shifted)
    else:
        panel_critics = [dict(c) for c in critics]

    external_critics = [c for c in panel_critics if not c.get("precomputed")]

    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    session_id = f"{ts}_{_slugify(topic)}"
    session_dir = repo_root / ".agent_runs" / "_council" / session_id
    with tempfile.TemporaryDirectory(prefix="codex_orch_council_", dir=_staging_parent(repo_root)) as tmp_dir:
        staging_dir = Path(tmp_dir)
        # Round 1: Blind independent critiques (precomputed Chair blind stance + concurrent external critics)
        round1_results: dict[str, dict[str, Any]] = {}
        if clean_chair_stance:
            chair_c = panel_critics[0]
            round1_results[chair_c["id"]] = {
                "ok": True,
                "provider": chair_c["provider"],
                "exit_code": 0,
                "duration_seconds": 0.0,
                "timed_out": False,
                "model": chair_c["model"],
                "effort": None,
                "session_id": "chair_blind_r1",
                "usage": {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0},
                "errors": [],
                "verdict": extract_verdict(clean_chair_stance),
                "text": clean_chair_stance,
            }
            (staging_dir / f"round1_{chair_c['id']}.md").write_text(
                clean_chair_stance + "\n", encoding="utf-8"
            )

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
                artifact_dir=staging_dir,
                tag=f"r1_{c['id']}",
            )
            res = dict(res)
            res["verdict"] = extract_verdict(str(res.get("text") or ""))
            if res.get("text"):
                (staging_dir / f"round1_{c['id']}.md").write_text(
                    str(res["text"]).strip() + "\n", encoding="utf-8"
                )
            return c["id"], res

        if external_critics:
            max_workers = max(1, min(len(external_critics), 4))
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = [pool.submit(_run_r1, c) for c in external_critics]
                for fut in as_completed(futs):
                    cid, res = fut.result()
                    round1_results[cid] = res

        ok_r1 = [c for c in panel_critics if (round1_results.get(c["id"]) or {}).get("ok")]
        external_ok_r1 = [c for c in ok_r1 if not c.get("precomputed")]
        round2_results: dict[str, dict[str, Any]] = {}
        rounds_executed = 1
        early_stopped = False
        early_stop_reason: str | None = None
        status = "COMPLETED"

        if pause_after_r1:
            status = "PAUSED_AFTER_R1"
        elif capped_rounds >= 2 and len(ok_r1) >= 2 and len(external_ok_r1) >= 1:
            if early_stop:
                early_stopped, early_stop_reason = should_early_stop(
                    round1_results, ok_r1, total_requested=len(panel_critics)
                )
            if not early_stopped:
                rounds_executed = 2
                round2_results = _run_round2(
                    repo_root=repo_root,
                    session_dir=staging_dir,
                    topic=topic,
                    mode=mode,
                    pitch=pitch,
                    evidence=evidence,
                    north_star=north_star,
                    human_steering="",
                    ok_r1=ok_r1,
                    round1_results=round1_results,
                    cfg=cfg,
                    eff_timeout=eff_timeout,
                    eff_anon=eff_anon,
                    call_provider=call_provider,
                )

        shutil.copytree(staging_dir, session_dir)

    (session_dir / "pitch.md").write_text(pitch.strip() + "\n", encoding="utf-8")
    if north_star.strip():
        (session_dir / "north_star.md").write_text(north_star.strip() + "\n", encoding="utf-8")
    if evidence.strip():
        (session_dir / "evidence.md").write_text(evidence.strip() + "\n", encoding="utf-8")
    if clean_chair_stance:
        (session_dir / "chair_stance.md").write_text(clean_chair_stance + "\n", encoding="utf-8")

    external_ok = (
        any((round1_results.get(c["id"]) or {}).get("ok") for c in external_critics)
        if external_critics
        else any(r.get("ok") for r in round1_results.values())
    )
    session: dict[str, Any] = {
        "session_id": session_id,
        "session_dir": str(session_dir),
        "created_at": _utc_now_iso(),
        "status": status,
        "topic": topic,
        "mode": mode,
        "detail": eff_detail,
        "has_chair_stance": bool(clean_chair_stance),
        "north_star": north_star.strip(),
        "human_steering": "",
        "rounds_requested": rounds,
        "rounds_executed": rounds_executed,
        "early_stopped": early_stopped,
        "early_stop_reason": early_stop_reason,
        "anonymize_peers": eff_anon,
        "has_evidence": bool(evidence.strip()),
        "critics": panel_critics,
        "rounds": {
            "round_1": round1_results,
            **({"round_2": round2_results} if round2_results else {}),
        },
        "ok": external_ok,
    }
    return _persist_session(repo_root, session_dir, session, save_to=save_to)


def continue_council(
    *,
    repo_root: Path,
    session_ref: str,
    cfg: dict[str, Any],
    steer: str = "",
    timeout: int | None = None,
    anonymize_peers: bool | None = None,
    save_to: Path | None = None,
    force: bool = False,
    no_save: bool = False,
    invoker: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resume a paused Council into Round 2, preserving the Chair's synthesis."""
    session_dir = resolve_council_session_dir(repo_root, session_ref)
    session = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))

    if not force and (session.get("status") == "COMPLETED" or (session.get("rounds") or {}).get("round_2")):
        raise ValueError("Council session already completed. Use --force (force=True) to rerun Round 2.")

    evidence_path = session_dir / "evidence.md"
    evidence = evidence_path.read_text(encoding="utf-8") if evidence_path.is_file() else ""
    pitch_path = session_dir / "pitch.md"
    if not pitch_path.is_file():
        raise FileNotFoundError(f"Pitch file missing in council session: {session_dir}")
    pitch = pitch_path.read_text(encoding="utf-8")

    round1_results = (session.get("rounds") or {}).get("round_1") or {}
    critics = session.get("critics") or []
    ok_r1 = [c for c in critics if (round1_results.get(c["id"]) or {}).get("ok")]
    external_ok_r1 = [c for c in ok_r1 if not c.get("precomputed")]
    if len(ok_r1) < 2 or not external_ok_r1:
        raise ValueError(
            "Round 2 cross-examination requires at least 2 successful Round 1 critics (including >= 1 external critic)."
        )

    council_cfg = cfg.get("council") or {}
    eff_timeout = int(timeout or council_cfg.get("timeout") or 300)
    eff_anon = (
        bool(anonymize_peers)
        if anonymize_peers is not None
        else bool(session.get("anonymize_peers", True))
    )
    call_provider = invoker or orch_providers.invoke_readonly_provider

    with tempfile.TemporaryDirectory(prefix="codex_orch_council_r2_", dir=_staging_parent(repo_root)) as tmp_dir:
        staging_dir = Path(tmp_dir)
        round2_results = _run_round2(
            repo_root=repo_root,
            session_dir=staging_dir,
            topic=str(session["topic"]),
            mode=str(session["mode"]),
            pitch=pitch,
            evidence=evidence,
            north_star=str(session.get("north_star") or ""),
            human_steering=steer.strip(),
            ok_r1=ok_r1,
            round1_results=round1_results,
            cfg=cfg,
            eff_timeout=eff_timeout,
            eff_anon=eff_anon,
            call_provider=call_provider,
        )
        shutil.copytree(staging_dir, session_dir, dirs_exist_ok=True)

    if steer.strip():
        (session_dir / "human_steering.md").write_text(steer.strip() + "\n", encoding="utf-8")

    session["human_steering"] = steer.strip()
    session["status"] = "COMPLETED"
    session["rounds_executed"] = 2
    session["early_stopped"] = False
    session["early_stop_reason"] = None
    session["continued_at"] = _utc_now_iso()
    session.setdefault("rounds", {})["round_2"] = round2_results
    session["ok"] = any(r.get("ok") for r in round2_results.values())
    return _persist_session(repo_root, session_dir, session, save_to=save_to, no_save=no_save)
