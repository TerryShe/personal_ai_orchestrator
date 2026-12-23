<!-- dual-ai-codex-orchestrator:start -->
## Adaptive Multi-AI Workflow (Project Profile: `hybrid`)

This repository uses the **`hybrid`** profile combining lightweight research exploration with engineering-grade delivery across 3 auto-routed work modes:

1. **`Direct`**: Pure Q&A, read-only exploration, docs-only updates, or trivial 1–2 line fixes -> handle directly.
2. **`Council` (Load `ai-council` Skill)**: High-uncertainty research hypotheses, irreversible architecture/strategy decisions, or stubborn bugs after `>= 2` failed attempts -> lock `--north-star`, record Antigravity's blind R1 stance (`--chair-stance-file`), run `codex-orch council` (read-only, cross-family blind-first, `<= 2` rounds), and deliver `--brief` Rapid Briefs or full human-readable **Council Minutes**.
3. **`Build` (Load `dual-ai-codex-orchestrator` Skill)**:
   - For exploratory experiment scripts: use isolated worktrees + scientific integrity checks (anti-reward-hacking, fixed seeds, zero leakage) without heavy boilerplate.
   - For core production code/modules: follow the full engineering workflow (isolated worktree/branch, tiered routing via `codex-orch run`, 0-token `[gates]` verification, independent review with Oracle Protection, `--no-ff` merge).

   - For both paths, review `git diff <base>...HEAD` against the integration base. Check `git status --short`, `git diff` and `git diff --cached` for uncommitted changes. After `--checkpoint` commits all changes, plain `git diff` is empty.

- **Unified Records Location**: Keep all Git-tracked AI orchestration records strictly under `docs/ai-orchestration/` (`council/` for Council minutes, pitches & ADRs; `tasks/` for task sheets & DAGs); raw traces live in git-ignored `.agent_runs/`.

Users can override any mode or provider role at any time in plain language.
<!-- dual-ai-codex-orchestrator:end -->
