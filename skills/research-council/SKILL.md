---
name: research-council
description: >-
  Anti-sycophancy multi-model Council & Research Vetting workflow for evaluating research
  ideas, paper directions, scientific hypotheses, or high-stakes architecture trade-offs
  before committing implementation time. Use this skill whenever the user asks whether an
  idea is worth pursuing as a research direction, wants a harsh Reviewer #2 stress-test,
  wants heterogeneous models (Antigravity/Gemini + Codex + reserved Claude CLI) to debate
  a proposal, or runs a research-profile project.
---

# Research Council & Idea Vetting (`v1.3.0`)

Use this skill for **high-leverage thinking before coding**—keeping research exploration rigorous, fast, and free of heavy software-engineering boilerplate.

## The 3 Work Modes (Auto-Route Cleanly)

1. **`Direct`**: Quick Q&A, literature lookup, paper reading, or 1–2 line edits -> handle directly with zero orchestration overhead.
2. **`Council` (this skill)**: Open-ended research directions, paper hypotheses, or major architecture bets -> **read-only deliberation** (never mutates repo code), capped at `<= 2` rounds, ending in a concrete **`GO` / `PIVOT` / `KILL` Decision Card**.
   - Before spending external model budget on a Council run, state the plan in **one crisp sentence** (e.g., *"I'll pull quick prior-art evidence, then run a blind Reviewer #2 stress-test via `codex-orch council` before we decide Go/Pivot/Kill — proceed?"*) unless the user already explicitly asked to run it.
3. **`Build`**: Only after the human approves `GO`. In `research` profile repos, use **Lightweight Research Build** (fast falsification MVP + Anti-Reward-Hacking & Reproducibility Review) instead of bureaucratic software-engineering templates.

## Step 1: Evidence Grounding First (No Empty Debate)

Never debate a research idea purely from parametric memory (models hallucinate novelty and miss existing papers).
1. Use web search / literature notes / local repo benchmarks to assemble a concise `evidence.md` (closest 3–5 papers or baselines, known limitations, dataset/compute constraints).
2. Draft a tight 1-page pitch (`pitch.md` — see `docs/research/IDEA_TEMPLATE.md`): Core Claim, Why Now, Key Assumptions, Proposed Method, Target Metrics.

## Step 2: Run Blind, Anti-Sycophancy Council (`codex-orch council`)

Check active providers and role bindings:
```bash
codex-orch providers
```

Run a **read-only** Council review (never modifies project files):
```bash
# Today (Antigravity + local Codex acting as harsh Reviewer #2):
codex-orch council --topic sparse-routing \
  --pitch-file pitch.md \
  --evidence-file evidence.md \
  --mode research \
  --save-to docs/research/sparse-routing-vet.md

# Multi-perspective blind panel with 1 anonymized cross-exam round (hard-capped at 2 rounds):
codex-orch council --topic sparse-routing \
  --pitch-file pitch.md \
  --evidence-file evidence.md \
  --critics codex:theory_critic,codex:systems_critic \
  --rounds 2

# Once Claude Code CLI is enabled (`claude` adapter is pre-wired!):
codex-orch council --topic sparse-routing \
  --pitch-file pitch.md \
  --evidence-file evidence.md \
  --critics claude:reviewer2,codex:theory_critic \
  --rounds 2
```

Built-in anti-sycophancy safeguards:
- **Blind Round 1**: Critics run concurrently without seeing each other (no anchoring bias).
- **Anonymized Round 2 (`Peer A` / `Peer B`)**: Provider names are scrubbed to eliminate model self-bias.
- **Hard 2-Round Cap**: Prevents extended-deliberation sycophancy where contrarians capitulate to wrong consensus.
- **Explicit `[NEEDS LITERATURE CHECK]` tagging**: Bans fabricated citations.

## Step 3: Chair Synthesis & Human `GO / PIVOT / KILL` Decision

After `codex-orch council` writes `.agent_runs/_council/<session>/decision_card.md`, Antigravity acts as **Chair**:
1. Synthesize **Consensus Fatal Risks** (what every critic flagged).
2. Highlight **Unresolved Disagreements** sharply (never smooth them over artificially).
3. Define the **Cheapest Falsification Experiment (24–48h MVP)** that would kill the idea fastest if the core assumption is false.
4. Present the `GO / PIVOT / KILL` recommendation and let the **human** make the call.

## Step 4: Lightweight Research Build (When Approved `GO`)

In a `research` profile repository (`codex-orch init --profile research`):
- Skip heavy engineering ceremonies (`docs/BACKLOG.md`, high unit-test coverage quotas) during early falsification.
- Focus `codex-orch run --worktree` + independent review on **Scientific Integrity & Reproducibility**:
  1. **Anti-Reward-Hacking**: Did the experiment code secretly weaken/alter the evaluation metric, skip hard samples, or leak validation/test labels?
  2. **Reproducibility**: Are random seeds, dataset versions, hyperparameters, and exact CLI commands logged alongside results?
  3. **Fidelity**: Do reported tables/plots match the raw experiment stdout/CSV logs?

## Enabling Claude Later (Zero Code Changes)

When you are ready to include Claude in your research council (or swap roles), add to `codex-orch.local.toml` (or shared `codex-orch.toml`):
```toml
[providers.claude]
enabled = true
default_model = "opus"
default_effort = "high"

[roles]
research_critic = "claude"
council_critics = ["claude:reviewer2", "codex:theory_critic"]
```
