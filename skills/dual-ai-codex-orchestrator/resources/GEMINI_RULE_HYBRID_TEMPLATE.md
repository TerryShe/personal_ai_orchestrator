<!-- dual-ai-codex-orchestrator:start -->
## Adaptive Multi-AI Workflow (Project Profile: `hybrid`)

This repository uses the **`hybrid`** profile combining lightweight research exploration with engineering-grade delivery across 3 auto-routed work modes:

1. **`Direct`**: Pure Q&A, read-only exploration, docs-only updates, or trivial 1–2 line fixes -> handle directly.
2. **`Council` (Load `research-council` Skill)**: New research ideas, algorithmic hypotheses, or major architecture bets -> gather evidence first, confirm in one sentence, and run `codex-orch council` (read-only, blind-first, `<= 2` rounds) for a **`GO` / `PIVOT` / `KILL` Decision Card**.
3. **`Build` (Load `dual-ai-codex-orchestrator` Skill)**:
   - For exploratory experiment scripts: use isolated worktrees + scientific integrity checks (anti-reward-hacking, fixed seeds, zero leakage) without heavy boilerplate.
   - For core production code/modules: follow the full engineering workflow (isolated worktree/branch, tiered routing via `codex-orch run`, 0-token `[gates]` verification, independent `git diff` + Oracle Protection review, `--no-ff` merge).

Users can override any mode or provider role at any time in plain language.
<!-- dual-ai-codex-orchestrator:end -->
