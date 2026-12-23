---
name: ai-council
description: >-
  Anti-sycophancy, cross-family multi-model AI Council & human-readable decision workflow for
  high-stakes, high-rework-cost bets before committing time or code: research ideas & Reviewer #2
  stress-tests (`research`), irreversible architecture trade-offs (`architecture`), major strategy
  decisions (`decision`), and stubborn root-cause bug triage (`debug`). Use this skill whenever
  the user wants genuine cross-model blind critique, assumption stress-testing, mid-debate human
  steering, or auditable council minutes / rapid second-opinion briefs.
---

# AI Council — Thin Protocol, Thick Reasoning (`v1.7.0`)

Use **Council Mode** selectively when a decision has **genuine epistemic uncertainty + high rework cost** — never as bureaucratic ceremony on routine, reversible work.

## Trigger Discipline: Skip vs Rapid Brief vs Full Council

| Tier | When to Use | Recommended Invocation |
| :--- | :--- | :--- |
| **Skip (`Direct` / `Build`)** | Reversible two-way doors, `< 1 day` rework, clear bug repro, routine single-module implementation | Do **not** invoke Council; solve or verify directly |
| **Rapid Dual-Core Brief (`--brief`)** | Medium-uncertainty design trade-offs, or stubborn bugs that survived `>= 2` failed fix/probe attempts | Antigravity blind stance (`--chair-stance-file`) + **1** external critic (`--critics codex:<role>`) + `--brief --rounds 1` |
| **Full Council Minutes (`--detail full`)** | Paper/research hypotheses (`research`), irreversible one-way-door architecture/strategy bets, or user-requested full Council | Cross-family blind panel (`--chair-stance-file` + external critic(s)), `--rounds 2` or `--pause-after-r1`, full 7-section ADR archive |

> Before spending external model budget, confirm in **one crisp sentence** unless the user already asked for a Council.

## 4 Orthogonal Evaluation Modes

| `--mode` | Use Case | Diagnostic Lenses (Unconstrained Depth, Active Repo Verification & Constructive Salvage) |
| :--- | :--- | :--- |
| **`research`** | Paper hypotheses, experiment design, Reviewer #2 stress-test | Novelty/prior-art collision, sharp mathematical/empirical counterexample, anti-leakage controls, cheapest falsification MVP + constructive reformulation |
| **`architecture`** | Storage/concurrency/security bets, refactor vs rewrite | Bottleneck fit, production failure traces (`file:line` anchored), strongest simpler alternative, incremental migration & rollback gate |
| **`decision`** | Roadmap, scope/priority trade-offs, one-way doors | Goal framing vs proxy trap, opportunity cost & lock-in, downside reversibility, fastest uncertainty-collapsing probe |
| **`debug`** | Stubborn bugs, unexplained regressions/metric anomalies | Top-3 competing causal mechanisms (breaks single-hypothesis anchoring), repo code/log contradictions, single probe eliminating `>= 2` hypotheses |

Available critic personas: `reviewer2`, `premortem`, `theory_critic`, `systems_critic`, `architect`, `security_critic`, `product_critic`, `debugger`. Critics have **no arbitrary word cap**, are instructed to **actively verify claims against repository files in read-only mode** rather than trusting second-hand summaries blindly, and must propose a **constructive salvage** whenever recommending `PIVOT`.

### Dynamic Model & Effort Routing (Forward-Compatible)
- **Automatic Latest Flagship & Sol Resolution**: `[tiers.simple]` (`"auto-sol"`, currently `gpt-6.2-sol · xhigh`) and `[tiers.medium]` / `[tiers.hard]` (`"auto-astra"`, currently `gpt-6.3-astra`, with automatic forward fallback if a higher-version flagship slug appears) resolve dynamically from `~/.codex/models_cache.json`.
- **`--tier medium`** (`auto-astra · high`): default for `architecture` / `decision` / `debug`.
- **`--tier hard`** (`auto-astra · xhigh`, or `--effort max|ultra|persistent`): default for `research` and irreversible bets.
- Non-Codex providers (`claude`) preserve their own configured model while mapping `ultra`/`persistent` -> `max`.

## Step 1: Lock North Star, Gather Raw Pointers & Record Blind Host Stance

1. **Lock `--north-star`**: Distill the user's true objective and non-negotiables into 1–3 sentences (`[SCOPE CHALLENGE]` required if questioned).
2. **Prepare Pointers, Not Biased Summaries (`pitch.md` & `evidence.md`)**: Keep `pitch.md` factual and concise; in `evidence.md`, cite **exact repo file paths, metrics, logs, or papers** so read-only critics can inspect the raw files directly without framing distortion.
3. **True Cross-Family Dual-Core Rule (`--chair-stance-file`)**:
   - Check `codex-orch providers`. When `claude` is **not** enabled locally, **DO NOT** spawn multiple homogeneous `codex` personas just to fake a multi-model panel (same weights = shared blind spots + multiplied latency/quota).
   - Instead, **BEFORE** running `codex-orch council`, write Antigravity's own independent blind Round 1 critique + `Verdict: GO|PIVOT|KILL|NEED_INFO` to `/tmp/chair_r1.md` and pass `--chair-stance-file /tmp/chair_r1.md` paired with **1** high-effort external `codex` critic (or `claude` + `codex` when both are enabled). This achieves genuine **Google Gemini × OpenAI GPT-6.3-Astra** cross-family blind deliberation at half the cost!

Keep temporary `pitch.md`, `evidence.md`, and `chair_r1.md` in `/tmp/` or the agent's scratch directory. Never leave them untracked in the repository root.

## Step 2: Run Read-Only Council

Round 1 runs blind. When `--chair-stance-file` is supplied alongside 1 external critic (`2` independent cross-family stances total):
- If both independently return `GO` (or both return `KILL`), `--rounds 2` **auto-early-stops** after just **1 external CLI call**!
- If they disagree and `--rounds 2` is enabled, the external critic cross-examines Antigravity's anonymized blind stance (`Peer #1`) in Round 2.

```bash
codex-orch providers

# 1) Recommended Cross-Family Dual-Core Council (Antigravity blind R1 + 1 high-effort Codex critic):
codex-orch council --topic sparse-routing --mode research \
  --north-star "Cut decode KV memory >=40% at <0.1 PPL cost without retraining." \
  --pitch-file /tmp/pitch.md --evidence-file /tmp/evidence.md \
  --chair-stance-file /tmp/chair_r1.md \
  --critics codex:reviewer2 \
  --rounds 2

# 2) Rapid Second-Opinion Brief (skips 7-section ceremony for medium design trade-offs or stubborn bugs):
codex-orch council --topic cache-race --mode debug --brief \
  --north-star "Eliminate stale read after token refresh without global lock contention." \
  --pitch-file /tmp/pitch.md --evidence-file /tmp/evidence.md \
  --chair-stance-file /tmp/chair_r1.md \
  --critics codex:debugger

# 3) Co-STORM Human-in-the-Loop mid-debate steering (pause after R1 -> human steers -> R2):
codex-orch council --topic storage-engine --mode architecture \
  --north-star "Single-node local durability with zero external DB ops." \
  --pitch-file /tmp/pitch.md --evidence-file /tmp/evidence.md \
  --chair-stance-file /tmp/chair_r1.md \
  --critics codex:architect \
  --pause-after-r1

codex-orch council --continue-session latest \
  --steer "Ignore multi-node sharding; focus strictly on crash recovery and read latency < 10ms."
```

In an uninitialized repository, add `--no-save` to keep runs strictly inside `.agent_runs/_council/` without creating an untracked `docs/ai-orchestration/` folder.

## Step 3: Chair Synthesis (Match Output Density to `--detail`)

Edit synthesis strictly between `<!-- council:chair-synthesis:start -->` and `<!-- council:chair-synthesis:end -->` so `--continue-session` preserves Chair edits across rounds (`--force` required to re-run an already-`COMPLETED` session).

- **When `--brief` (`--detail brief`) was used**: Fill the 3 compact blocks (**Verdict & Key Delta**, **Fatal Risks & Constructive Salvage**, **Cheapest Falsification / Probe**) directly and concisely — zero boilerplate tables.
- **When `--detail full` (default) was used**: Deliver the scannable **Human-Readable Council Minutes**:
  1. **North Star, Steelman & Drift Check** (`未偏离` vs `存在跑偏讨论 — 已隔离`).
  2. **30-Second Executive Brief + Concise Mermaid Contention Map**.
  3. **Focus & Contention Matrix** (only genuine contention axes, never padded filler).
  4. **Unrefuted Minority Report (Anti-Consensus-Collapse Law)**: Never average away a valid dissenting objection or constructive salvage by majority vote.
  5. **Round 1 -> Round 2 Sycophancy Audit** *(when 2 rounds ran)*: `HELD_FIRM` vs `UPDATED_ON_EVIDENCE`; flag ungrounded flips.
  6. **Cheapest Discriminating MVP, Human Decision & Revisit Triggers (ADR)**.
  7. **Traceable Verbatim Transcripts**: Keep full outputs folded in `<details>` and link the saved file via `file://`.

## Step 4: Clean Handoff

- **`GO` / approved `PIVOT`**: Record final decision + Revisit Triggers in `docs/ai-orchestration/council/<YYYYMMDD>-<topic>.md` (when saved) and hand off cleanly to `Build` mode (`dual-ai-codex-orchestrator` skill).
- **`KILL` / `NEED_INFO`**: Preserve the decision record (or run the discriminating probe first) and stop without wasting build cycles.
