---
name: dual-ai-codex-orchestrator
description: >-
  Engineering-grade dual-AI development workflow where Antigravity acts as Master Controller,
  Architect, and Independent Code Reviewer while driving the local OpenAI Codex CLI (`codex`)
  via the global `codex-orch` CLI. Use this skill whenever the user asks to orchestrate or
  delegate coding to local Codex, run a dual-AI review loop, initialize dual-AI governance in
  a repository, or generate Codex task cost/duration reports.
---

# Dual-AI Codex Orchestrator

Use this workflow to manage software development in **any** repository with strict role separation, deterministic complexity routing, verification-gated escalation, per-task records, automated quality gates, and auditable review loops.

## Role Boundaries

- **Antigravity (Master Controller / Architect / Reviewer)**:
  - Owns architecture, contracts, backlog breakdown, difficulty tier selection, git branching/merging, automated quality gates (lint/test/build), and independent `git diff` review.
  - Delegates concrete feature implementation and review-driven fixes to local `codex` via `codex-orch`.
- **Local `codex` CLI (Implementation Engineer)**:
  - Works inside `--sandbox workspace-write` on scoped tickets.
  - Receives clear specs, explicit in-scope/out-of-scope directories, and exact contract references.

## Prerequisites Check

Verify both CLIs are on `PATH` and optionally check live Codex subscription quota before heavy runs:
```bash
which codex codex-orch
codex-orch quota
```
If `codex-orch` is not on `PATH`, run the bundled script directly:
[codex_orch.py](./scripts/codex_orch.py)

## Standard 6-Step Ticket Lifecycle

### 1. Bootstrap Repository & Persist Project-Level Default (First Time Only)
The **first time** the user asks for dual-AI collaboration in a repository, run:
```bash
codex-orch init
```
This idempotently:
- Adds `.agent_runs/` to `.gitignore`.
- Creates/updates project-root **`GEMINI.md`** with an always-on workspace rule so **all future sessions in this repository** automatically default to dual-AI orchestration for concrete code writing, module/feature implementation, and bug fixes (using `GEMINI.md` rather than `AGENTS.md` prevents Codex CLI from misreading Master-Controller delegation rules as its own instructions).
- Scaffolds `docs/ORCHESTRATION.md`, `docs/BACKLOG.md`, `docs/REVIEW_LOG.md`, and `docs/tasks/TEMPLATE.md` without overwriting existing files unless `--force` is passed (use `--no-default-rule` only if the user explicitly wants single-session opt-in).

### 2. Create Task Sheet & Feature Branch
Create a dedicated per-task engineering record under `docs/tasks/` and branch cleanly from the main branch:
```bash
codex-orch new-task --ticket T1 --title "short-feature-slug" --milestone M1
git checkout -b feat/t1-short-feature-slug
```
Fill in exact **In Scope**, **Out of Scope**, and **Acceptance Criteria** in the generated task sheet before dispatching.

### 3. Select Complexity Tier & Dispatch Scoped Spec to Local Codex

Use this **4-signal rubric** to classify each ticket before dispatching:

| Difficulty Tier | CLI Flags | Model & Effort | Deterministic Rubric (Scope · Risk · Ambiguity) |
| :--- | :--- | :--- | :--- |
| **Simple** | `--tier simple` | `gpt-6.2-sol` · `xhigh` | 1–3 files, isolated helpers/UI polish/copy/config/unit tests, or minor review-round fixes with clear instructions |
| **Medium** | `--tier medium` | `gpt-6.2-astra` · `high` | Single subsystem (multi-file), standard REST/DTO/UI/CRUD implementation where architecture & API contracts are already frozen by Antigravity |
| **Hard** | `--tier hard --effort <xhigh\|max\|ultra>` | `gpt-6.2-astra` · `xhigh` / `max` / `ultra` *(Master Controller selects exact effort)* | Cross-module/cross-stack invariants, concurrency/locks, crypto/auth/security, multi-tier fallback collectors, or ambiguous root-cause debugging (`xhigh`: complex design; `max`: high-risk invariants; `ultra`: hardest algorithmic/cross-cutting bugs) |

Dispatch with automatic model capability preflight (checks `~/.codex/models_cache.json`) and optional `--quota-guard` (caps `max`/`ultra` -> `xhigh` when remaining quota < 20% and aborts if 0%):
```bash
codex-orch run --ticket T1 --tier medium --quota-guard --prompt-file /path/to/T1_prompt.md --sandbox workspace-write --timeout 900
```
- **Architect-Editor leverage**: The more explicit Antigravity makes the architecture, file paths, and API contract upfront, the more work succeeds cleanly at `simple`/`medium` without burning `max`/`ultra` quota.
- **Sizing tip**: Keep tickets atomic (~5–15 min runs) so prompt cache hit rates stay >95%.
- **Pre-warm caches**: Warm offline-restricted toolchains (Gradle, uv/pip, Cargo) before invoking Codex.
- **Prompt hygiene**: Avoid pasting literal fake API key prefixes inside prompts that can trigger upstream prompt filters.

### 4. Run Automated Quality Gates
Run the repository's real linters, type-checkers, unit/integration tests, and builds yourself after Codex finishes (never rely solely on the worker's summary).

### 5. Independent Diff Review (Including Oracle Protection)
Inspect `git status`, `git diff`, and newly created source files as an independent senior reviewer:
- **Contract compliance**: Wire formats, schemas, CLI flags, and error envelopes match specs.
- **Oracle Protection (anti-test-cheating)**: Inspect diffs on existing test files carefully — REJECT immediately if Codex weakened assertions, deleted/skipped failing tests, or added arbitrary `sleep` hacks to force a green build.
- **Security**: No hardcoded secrets, no PII/token leaks in logs or `toString()`, safe auth/validation, no command injection or path traversal.
- **Resilience**: Timeouts, subprocess reaping, error isolation, boundary conditions.
- **Test quality**: Deterministic, isolated tests without real external credential dependencies.

### 6. Approve, Downshift Resume, or Verification-Gated Escalation

- **Minor / straightforward review fixes (non-architectural)**:
  Resume the same thread and **downshift** to `--tier simple` (`gpt-6.2-sol · xhigh`) for fast, low-cost closure:
  ```bash
  codex-orch resume --ticket T1 --tier simple --thread-id <THREAD_ID> --prompt-file /path/to/T1_review_r1.md
  ```
- **Test/gate failure, timeout (`exit 124`), or recurring root cause -> Escalate one rung**:
  Use `codex-orch escalate` to step up the monotonic ladder (`simple -> medium -> hard/xhigh -> hard/max -> hard/ultra`):
  ```bash
  codex-orch escalate --ticket T1 --dry-run   # preview next rung & doom-loop decision
  codex-orch escalate --ticket T1 --quota-guard --prompt-file /path/to/handoff_or_review.md
  ```
  - **Doom-Loop Protection**: When a ticket hits `>= 2` consecutive failures/timeouts (or `--fresh-thread` is passed), `codex-orch escalate` automatically starts a **fresh Codex thread** instead of piling onto a stuck context. In that case, write a **Compact Handoff Brief** containing ONLY:
    1. Original goal & acceptance criteria
    2. Current modified files (`git status --short`)
    3. Exact failing test/gate error output
    4. Approaches already tried that failed (do not repeat)
- **When `APPROVED`**:
  1. Capture the ticket cost/tier snapshot:
     ```bash
     codex-orch report --ticket T1 --format markdown
     ```
  2. Update `docs/tasks/<TICKET>-*.md` (`APPROVED`, actual `Model / Effort`, `Escalations`), `docs/BACKLOG.md`, and `docs/REVIEW_LOG.md`.
  3. Commit cleanly on the feature branch and merge `--no-ff` into the main branch.

## Quota & Observability Reporting

```bash
codex-orch quota                    # Live Codex CLI remaining quota & reset countdown
codex-orch report                   # Per-ticket AND per-(model/effort) profile analytics
codex-orch report --format json     # Machine-readable report
```
