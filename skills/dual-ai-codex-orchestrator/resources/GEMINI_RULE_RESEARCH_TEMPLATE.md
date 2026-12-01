<!-- dual-ai-codex-orchestrator:start -->
## Adaptive Multi-AI Workflow (Project Profile: `research`)

This repository uses the lightweight **`research`** profile with 3 auto-routed work modes:

1. **`Direct` (Handle Directly)**: Q&A, literature reading, exploratory discussion, or 1–2 line quick tweaks.
2. **`Council` (Load `ai-council` Skill)**: Whenever evaluating a research direction, paper hypothesis, experimental design, architecture choice, or unexplained experimental anomaly:
   - Lock the user's `--north-star` objective and gather quick evidence first, confirm in one sentence before invoking external models, run `codex-orch council` (read-only, blind-first, `<= 2` rounds), and deliver human-readable **Council Minutes** (Drift Check, Contention Matrix, `GO / PIVOT / KILL` recommendation & cheapest falsification MVP).
3. **`Build (Research)` (Load `dual-ai-codex-orchestrator` Skill)**: Once an experiment or prototype is approved (`GO`), delegate implementation to `codex-orch run --worktree`:
   - Skip heavy software-engineering boilerplate (backlog/task-sheet ceremonies) during early falsification.
   - Enforce **Scientific Integrity Review** using `git diff <base>...HEAD` against the experiment base. Check `git status --short`, `git diff` and `git diff --cached` for uncommitted changes. After `--checkpoint` commits all changes, plain `git diff` is empty. Review for zero data/label leakage, unmodified evaluation harness (anti-reward-hacking), fixed seeds & logged hyperparameters, and plot/table fidelity against raw logs.

- **Unified Records Location**: Store all Git-tracked AI orchestration records (Council minutes, idea pitches, and decision records) strictly under `docs/ai-orchestration/council/`; raw traces live in git-ignored `.agent_runs/`.

Users can override any mode or provider role at any time in plain language.
<!-- dual-ai-codex-orchestrator:end -->
