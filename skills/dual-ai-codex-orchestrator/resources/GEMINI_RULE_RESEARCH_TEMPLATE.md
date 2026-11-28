<!-- dual-ai-codex-orchestrator:start -->
## Adaptive Multi-AI Workflow (Project Profile: `research`)

This repository uses the lightweight **`research`** profile with 3 auto-routed work modes:

1. **`Direct` (Handle Directly)**: Q&A, literature reading, exploratory discussion, or 1–2 line quick tweaks.
2. **`Council` (Load `research-council` Skill)**: Whenever the user discusses a new research direction, paper hypothesis, methodology trade-off, or asks whether an idea is worth pursuing:
   - Gather quick literature/baseline evidence first, confirm in one sentence before invoking external models, then run `codex-orch council` (read-only, blind-first, `<= 2` rounds) to deliver a **`GO` / `PIVOT` / `KILL` Decision Card** + cheapest falsification MVP.
3. **`Build (Research)` (Load `dual-ai-codex-orchestrator` Skill)**: Once an experiment or prototype is approved (`GO`), delegate implementation to `codex-orch run --worktree`:
   - Skip heavy software-engineering boilerplate (backlog/task-sheet ceremonies) during early falsification.
   - Enforce **Scientific Integrity Review** on every `git diff`: zero data/label leakage, unmodified evaluation harness (anti-reward-hacking), fixed seeds & logged hyperparameters, and plot/table fidelity against raw logs.

Users can override any mode or provider role at any time in plain language.
<!-- dual-ai-codex-orchestrator:end -->
