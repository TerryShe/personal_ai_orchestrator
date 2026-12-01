<!-- dual-ai-codex-orchestrator:start -->
## Dual-AI Codex Orchestration (Project Default — `engineering`)

This repository has **Adaptive Multi-AI Orchestration (`engineering` profile)** enabled across all sessions.

### Default Rule for Code & Feature Implementation (`Build` Mode)
Whenever the user asks for **concrete code writing, module/feature implementation, bug fixing, or non-trivial refactoring** in this repository, Antigravity MUST automatically load and follow the `dual-ai-codex-orchestrator` skill:
1. Act as **Master Controller / Architect / Independent Reviewer** — do NOT bypass Codex to write business implementation code directly.
2. Create a per-task record (`codex-orch new-task`) and isolated worktree/branch, then dispatch scoped implementation and unit tests to local `codex` via `codex-orch run` using the difficulty routing policy (`--tier simple` -> `gpt-6.2-sol`/`xhigh`, `--tier medium` -> `gpt-6.2-astra`/`high`, `--tier hard` -> `gpt-6.2-astra` with `xhigh`/`max`/`ultra` chosen by Antigravity).
3. Run automated 0-token quality gates (`codex-orch verify`) yourself and perform an independent review with `git diff <base>...HEAD` against the integration branch. Check `git status --short` for uncommitted files and inspect both `git diff` and `git diff --cached`. After `--checkpoint` commits all changes, plain `git diff` is empty. If `BLOCKER` or `MAJOR` issues are found, resume the same thread with `codex-orch resume` until approved, then merge `--no-ff` and record cost via `codex-orch report`.

If Codex quota reaches 0% or the CLI is unavailable, report the limitation and continue local gates and independent review. Resume delegation when available or follow the user’s choice of Direct mode.

### Unified Storage Convention
- Keep all Git-tracked AI orchestration records strictly under `docs/ai-orchestration/` (`council/` for Council minutes & ADRs, `tasks/` for task sheets & DAGs, plus `BACKLOG.md` & `REVIEW_LOG.md`). Never scatter orchestration files into the project's top-level `docs/`.
- Local machine logs and isolated workspaces remain git-ignored under `.agent_runs/` and `.worktrees/`.

### Auto-Routing Other Modes
- **`Direct` Mode (Handle Directly)**: Pure Q&A, read-only codebase research, docs-only updates, or trivial 1–2 line fixes (or whenever the user explicitly asks Antigravity to edit directly).
- **`Council` Mode (Load `ai-council` Skill)**: For high-stakes architecture trade-offs, major refactor/tech-stack decisions, research ideas, or stubborn root-cause bug triage, lock a `--north-star` goal, gather evidence first, run `codex-orch council` (read-only, capped at `<= 2` rounds), and deliver human-readable **Council Minutes** (with Drift Check & Contention Matrix) before writing code.
<!-- dual-ai-codex-orchestrator:end -->
