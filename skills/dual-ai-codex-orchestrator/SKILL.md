---
name: dual-ai-codex-orchestrator
description: >-
  Engineering-grade dual-AI development workflow where Antigravity acts as Master Controller,
  Architect, and Independent Code Reviewer while driving the local OpenAI Codex CLI (`codex`)
  via the global `codex-orch` CLI. Use this skill whenever the user asks to orchestrate or
  delegate coding to local Codex, run parallel Task DAGs in isolated git worktrees, execute
  a dual-AI review loop, initialize dual-AI governance in a repository, or generate Codex
  quota and task cost/duration reports.
---

# Dual-AI Codex Orchestrator (`v1.7.0`)

Use this workflow to manage **Build Mode** software engineering in **any** repository with strict role separation, isolated Git worktrees, declarative 0-token gates, screenshot-in-the-loop UI fixes, parallel Task DAG execution, deterministic complexity routing, and auditable review loops.
> For pre-coding high-stakes deliberation (**research vetting**, **irreversible architecture trade-offs**, **major one-way-door decisions**, or **stubborn bugs after `>= 2` failed attempts**), use the sibling **`ai-council`** skill (`codex-orch council` — supporting true cross-family `--chair-stance-file` blind panels and `--brief` rapid second opinions) before touching code.

## Role Boundaries

- **Antigravity (Master Controller / Architect / Reviewer)**:
  - Owns architecture, contracts, DAG/backlog decomposition, difficulty tier selection, independent `git diff` review (including Oracle Protection), and final merges.
  - Delegates concrete feature implementation and review-driven fixes to local `codex` via `codex-orch`.
- **Local `codex` CLI (Implementation Engineer)**:
  - Works inside `--sandbox workspace-write` (ideally inside an isolated `.worktrees/<TICKET>` directory) on scoped tickets.

## Prerequisites Check

```bash
which codex codex-orch
codex-orch providers
codex-orch quota
```

If Codex quota reaches 0% or its CLI is unavailable, report the limitation, continue local verification and diff review, and resume delegated work when Codex is available. The user may also choose Direct mode.

## Step 1: Bootstrap Repository & Project Config (First Time Only)

The **first time** the user asks for dual-AI collaboration in a repository, run (picking `--profile engineering` [default], `research`, or `hybrid`):
```bash
codex-orch init --profile engineering   # or --profile research / --profile hybrid
```
This idempotently:
- Adds `.agent_runs/`, `.worktrees/`, and `codex-orch.local.toml` to `.gitignore`.
- Creates/updates project-root **`GEMINI.md`** (always-on rule for Antigravity across all future sessions, leaving `AGENTS.md` conflict-free for Codex).
- Creates `codex-orch.toml` (shared `[paths]` defaulting to `docs/ai-orchestration/`, `setup` hooks, `[gates]`, `[env]`, and `[tiers]`; machine-specific overrides belong in git-ignored `codex-orch.local.toml`).
- Scaffolds all Git-tracked orchestration records strictly inside **`docs/ai-orchestration/`** (`BACKLOG.md`, `REVIEW_LOG.md`, `tasks/TEMPLATE.md` for `engineering`/`hybrid`; `council/IDEA_TEMPLATE.md` for `research`/`hybrid`) so the project's top-level `docs/` stays clean.

Configure `[worktree].setup` and `[gates]` in `codex-orch.toml` early so every worktree boots ready to test and `codex-orch verify` runs all project gates with **0 LLM tokens**.

### Profile Behavior (`engineering` vs `research` vs `hybrid`)

- **`engineering`** follows the ticket or DAG workflow below, including task records, independent review and merge approval.
- **`research`** skips `new-task`, `BACKLOG.md` and `REVIEW_LOG.md`. Run approved experiments in isolated worktrees and perform a **Scientific Integrity Review** before accepting results. Check for data or label leakage, confirm the evaluation harness is intact, verify seeds and hyperparameters were recorded, and trace plots and tables to raw logs.
- **`hybrid`** uses the research workflow for exploratory scripts and the full engineering workflow for core production modules.

## Step 2: Single Ticket (Worktree Isolated) vs Parallel Task DAG

### Path A — Single Ticket in Isolated Worktree (Recommended Default)
1. Create per-task record and isolated worktree (keeps main working directory clean on `main` and prevents multi-session branch collisions!):
   ```bash
   codex-orch new-task --ticket T1 --title "short-feature-slug" --milestone M1
   codex-orch worktree create --ticket T1 --branch feat/t1-short-feature-slug
   ```
2. Select difficulty tier using the **4-signal rubric**:

| Difficulty Tier | CLI Flags | Model & Effort | Deterministic Rubric (Scope · Risk · Ambiguity) |
| :--- | :--- | :--- | :--- |
| **Simple** | `--tier simple` | `gpt-6.2-sol` *(auto-latest Sol)* · `xhigh` | 1–3 files, isolated helpers/UI polish/copy/config/unit tests, or minor review-round fixes |
| **Medium** | `--tier medium` | `gpt-6.3-astra` *(auto-latest Astra)* · `high` | Single subsystem (multi-file), standard REST/DTO/UI/CRUD with frozen architecture/contracts |
| **Hard** | `--tier hard --effort <xhigh\|max\|ultra\|persistent>` | `gpt-6.3-astra` *(auto-latest Astra)* · `xhigh` / `max` / `ultra` / `persistent` *(Master Controller chooses)* | Cross-module invariants, concurrency/locks, crypto/auth/security, multi-tier fallback collectors, or ambiguous debugging |

3. Dispatch Codex inside the worktree with 0-token auto-verify, rollback checkpoint, and optional screenshot(s) (`-i` / `--image`):
   ```bash
   codex-orch run --ticket T1 --tier medium --worktree --verify --checkpoint --quota-guard \
     --prompt-file /path/to/T1_prompt.md
   ```
   - **Visual UI Feedback Loop**: For Android/Web UI bugs, capture a screenshot (e.g. `android screen capture -o ui.png`) and pass `--image ui.png` directly to `run` / `resume` / `escalate` (`codex exec -i`).

### Path B — Parallel Task Dependency DAG (`codex-orch dag`)
When a milestone splits into independent workstreams (e.g. contract `T1` -> parallel `T2` backend + `T3` Android -> `T4` E2E), define a TOML DAG under `docs/ai-orchestration/tasks/` (see [DAG_EXAMPLE.toml](./resources/DAG_EXAMPLE.toml)):
```bash
codex-orch dag validate docs/ai-orchestration/tasks/dag.toml
codex-orch dag plan docs/ai-orchestration/tasks/dag.toml --format mermaid
# Default review-gated mode: runs independent tasks in a wave concurrently in isolated worktrees,
# verifies gates & checkpoints, then pauses at AWAITING_REVIEW before unlocking downstream waves:
codex-orch dag run docs/ai-orchestration/tasks/dag.toml --max-parallel 2
# After reviewing & approving T1 (merges branch into base_ref and marks DONE):
codex-orch dag mark-done docs/ai-orchestration/tasks/dag.toml --task T1 --merge
# Resume immediately unlocks Wave 2 (T2 & T3 in parallel worktrees!):
codex-orch dag run docs/ai-orchestration/tasks/dag.toml --resume
# Or for high-confidence CI-gated pipelines:
codex-orch dag run docs/ai-orchestration/tasks/dag.toml --auto-merge
```

## Step 3: 0-Token Gates & Independent Diff Review (Oracle Protection)

Run deterministic gates at any time with 0 LLM tokens:
```bash
codex-orch verify --ticket T1
```
An empty `[gates]` reports **SKIPPED** (0/0). Use `codex-orch verify --strict` when acceptance requires gates to run.

In `.worktrees/<TICKET>`, inspect `git diff <base_ref>...HEAD` using the actual integration branch or base commit (e.g. `main`). `--checkpoint` commits all changes, so plain `git diff` is empty immediately afterward. Check `git status --short` for later edits, inspect `git diff` and `git diff --cached`, and read any untracked files listed.
- **Contract compliance**: Wire formats, schemas, CLI flags, and error envelopes match specs.
- **Oracle Protection**: Inspect diffs on existing test files — REJECT immediately if Codex weakened assertions, deleted/skipped failing tests, or added arbitrary `sleep` hacks to force green checks.
- **Security & Resilience**: Zero secret/PII leakage, timeouts, process cleanup, edge cases.

## Step 4: Downshift Resume, Escalate, or Approve & Clean Up

- **Minor review fixes** -> downshift to `--tier simple`:
  ```bash
  codex-orch resume --ticket T1 --tier simple --verify --checkpoint --thread-id <TID> --prompt-file review.md
  ```
- **Gate failure, timeout, or recurring bug** -> escalate one rung (`codex-orch escalate` auto-switches to a fresh thread after `>= 2` consecutive failures; pass a Compact Handoff Brief containing goal, modified files, exact failure log, and ruled-out attempts):
  ```bash
  codex-orch escalate --ticket T1 --dry-run
  codex-orch escalate --ticket T1 --verify --checkpoint --quota-guard --prompt-file handoff.md
  ```
- **Rollback**: If a round regresses a previous working round, reset inside `.worktrees/<TICKET>` to the prior `checkpoint_commit` SHA recorded in `.agent_runs/<TICKET>/run_<NN>/summary.json`.
- **Approved engineering ticket**: Merge branch `--no-ff` into `main`, remove worktree (`codex-orch worktree remove --ticket T1`), record `codex-orch report --ticket T1` in `docs/ai-orchestration/tasks/<TICKET>-*.md`, and update `docs/ai-orchestration/BACKLOG.md` & `docs/ai-orchestration/REVIEW_LOG.md`.
