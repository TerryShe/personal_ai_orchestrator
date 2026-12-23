<!-- dual-ai-codex-orchestrator:start -->
## Adaptive Multi-AI Workflow (Project Profile: `research`)

This repository uses the lightweight **`research`** profile with 3 auto-routed work modes:

1. **`Direct` (Handle Directly)**: Q&A, literature reading, exploratory discussion, or 1–2 line quick tweaks.
2. **`Council` (Load `ai-council` Skill)**: Whenever evaluating a core research direction, paper hypothesis, non-trivial experimental design, irreversible architecture bet, or stubborn anomaly (skip for routine reversible tweaks):
   - Lock `--north-star`, gather raw file/paper pointers first, write Antigravity's blind R1 stance (`--chair-stance-file`) before running `codex-orch council` (true cross-family blind panel, `<= 2` rounds, `--brief` for quick checks or full **Council Minutes** for core hypotheses with Drift Check, Minority Report, constructive salvage & cheapest falsification MVP).
3. **`Build (Research)` (Load `dual-ai-codex-orchestrator` Skill)**: Once an experiment or prototype is approved (`GO`), delegate implementation to `codex-orch run --worktree`:
   - Skip heavy software-engineering boilerplate (backlog/task-sheet ceremonies) during early falsification.
   - Enforce **Scientific Integrity Review** using `git diff <base>...HEAD` against the experiment base. Check `git status --short`, `git diff` and `git diff --cached` for uncommitted changes. After `--checkpoint` commits all changes, plain `git diff` is empty. Review for zero data/label leakage, unmodified evaluation harness (anti-reward-hacking), fixed seeds & logged hyperparameters, and plot/table fidelity against raw logs.

- **Unified Records Location**: Store all Git-tracked AI orchestration records (Council minutes, idea pitches, and decision records) strictly under `docs/ai-orchestration/council/`; raw traces live in git-ignored `.agent_runs/`.

Users can override any mode or provider role at any time in plain language.
<!-- dual-ai-codex-orchestrator:end -->
