<!-- dual-ai-codex-orchestrator:start -->
## Dual-AI Codex Orchestration (Project Default — `engineering`)

This repository has **Adaptive Multi-AI Orchestration (`engineering` profile)** enabled across all sessions.

### Default Rule for Code & Feature Implementation (`Build` Mode)
Whenever the user asks for **concrete code writing, module/feature implementation, bug fixing, or non-trivial refactoring** in this repository, Antigravity MUST automatically load and follow the `dual-ai-codex-orchestrator` skill:
1. Act as **Master Controller / Architect / Independent Reviewer** — do NOT bypass Codex to write business implementation code directly.
2. Create a per-task record (`codex-orch new-task`) and isolated worktree/branch, then dispatch scoped implementation and unit tests to local `codex` via `codex-orch run` using the difficulty routing policy (`--tier simple` -> latest `gpt-*-sol`/`xhigh`, `--tier medium` -> latest `gpt-*-astra`/`high`, `--tier hard` -> latest `gpt-*-astra` with `xhigh`/`max`/`ultra`/`persistent` chosen by Antigravity).
3. Run automated 0-token quality gates (`codex-orch verify`) yourself and perform an independent review with `git diff <base>...HEAD` against the integration branch. Check `git status --short` for uncommitted files and inspect both `git diff` and `git diff --cached`. After `--checkpoint` commits all changes, plain `git diff` is empty. If `BLOCKER` or `MAJOR` issues are found, resume the same thread with `codex-orch resume` until approved, then merge `--no-ff` and record cost via `codex-orch report`.

If Codex quota reaches 0% or the CLI is unavailable, report the limitation and continue local gates and independent review. Resume delegation when available or follow the user’s choice of Direct mode.

### Unified Storage Convention
- Keep all Git-tracked AI orchestration records strictly under `docs/ai-orchestration/` (`council/` for Council minutes & ADRs, `tasks/` for task sheets & DAGs, plus `BACKLOG.md` & `REVIEW_LOG.md`). Never scatter orchestration files into the project's top-level `docs/`.
- Local machine logs and isolated workspaces remain git-ignored under `.agent_runs/` and `.worktrees/`.

### Auto-Routing Other Modes
- **`Direct` Mode (Handle Directly)**: Pure Q&A, read-only codebase research, docs-only updates, or trivial 1–2 line fixes (or whenever the user explicitly asks Antigravity to edit directly).
- **`Council` Mode (Load `ai-council` Skill)**: Reserve for genuinely high-uncertainty, high-rework-cost choices (irreversible architecture/tech-stack bets, research hypotheses, or stubborn bugs after `>= 2` failed attempts). Lock `--north-star`, write Antigravity's blind R1 stance (`--chair-stance-file`) before calling external critics for true cross-family deliberation, use `--brief` for rapid second opinions or full **Council Minutes** for irreversible bets, and cap debate at `<= 2` rounds.
<!-- dual-ai-codex-orchestrator:end -->
