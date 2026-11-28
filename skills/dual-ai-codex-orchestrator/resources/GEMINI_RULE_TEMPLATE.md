<!-- dual-ai-codex-orchestrator:start -->
## Dual-AI Codex Orchestration (Project Default)

This repository has **Dual-AI Codex Orchestration** enabled by default across all sessions.

### Default Rule for Code & Feature Implementation
Whenever the user asks for **concrete code writing, module/feature implementation, bug fixing, or non-trivial refactoring** in this repository, Antigravity MUST automatically load and follow the `dual-ai-codex-orchestrator` skill:
1. Act as **Master Controller / Architect / Independent Reviewer** — do NOT bypass Codex to write business implementation code directly.
2. Create a per-task record (`codex-orch new-task`) and isolated feature branch, then dispatch scoped implementation and unit tests to local `codex` via `codex-orch run` using the difficulty routing policy (`--tier simple` -> `gpt-6.2-sol`/`xhigh`, `--tier medium` -> `gpt-6.2-astra`/`high`, `--tier hard` -> `gpt-6.2-astra` with `xhigh`/`max`/`ultra` chosen by Antigravity).
3. Run automated quality gates (lint, tests, build) yourself and perform an independent `git diff` review; if `BLOCKER` or `MAJOR` issues are found, resume the same thread with `codex-orch resume` until approved, then merge `--no-ff` and record cost via `codex-orch report`.

### Exceptions & Auto-Routing
- **Direct Mode (Handle Directly)**: Pure Q&A, read-only codebase research, docs-only updates, or trivial 1–2 line fixes (or whenever the user explicitly asks Antigravity to edit directly).
- **Council Mode (Load `research-council` Skill)**: For high-stakes architecture trade-offs or research direction vetting before coding, gather evidence first and run `codex-orch council` (read-only, capped at `<= 2` rounds).
<!-- dual-ai-codex-orchestrator:end -->
