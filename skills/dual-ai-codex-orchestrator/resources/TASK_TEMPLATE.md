# {{TICKET}}: {{TITLE}}

| Field | Value |
| :--- | :--- |
| **Ticket** | `{{TICKET}}` |
| **Milestone** | `{{MILESTONE}}` |
| **Branch** | `{{BRANCH}}` |
| **Worker** | {{WORKER}} |
| **Model / Effort** | `TBD` |
| **Escalations** | 0 |
| **Status** | `IN_PROGRESS` |
| **Review Rounds** | 0 |
| **Codex Thread ID** | `TBD` |
| **Created (UTC)** | `{{CREATED_UTC}}` |

## 1. Objective & Scope
- **In Scope**:
  - Describe deliverables & file boundaries.
- **Out of Scope**:
  - Explicitly state untouched modules to prevent scope creep.

## 2. Acceptance Criteria & Quality Gates
- [ ] Meets project architecture and interface/API contracts
- [ ] All automated tests, linters, and builds pass with 0 errors
- [ ] Zero secret/PII leakage in code, tests, or logs

## 3. Review Rounds

### Round 1 — `PENDING`
- **Automated Gate Results**:
  - Lint / Tests / Build summary
- **Diff Review Findings**:
  - `[BLOCKER|MAJOR|MINOR]` findings or `Zero blockers.`
- **Verdict**: `PENDING`

## 4. Run Cost & Timing Snapshot
*(Auto-generate with `codex-orch report --ticket {{TICKET}} --format markdown`)*
