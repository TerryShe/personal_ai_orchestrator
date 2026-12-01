---
name: ai-council
description: >-
  Anti-sycophancy multi-model AI Council & human-readable meeting minutes workflow for ANY
  high-stakes or high-uncertainty decision before committing time or code: research ideas &
  Reviewer #2 stress-tests (`research`), system design & tech stack trade-offs (`architecture`),
  product/priority/general strategy decisions (`decision`), and stubborn root-cause bug triage
  (`debug`). Use this skill whenever the user wants multiple AI perspectives to debate a
  question, challenge assumptions, steer mid-debate, prevent blind spots, or produce
  human-readable council minutes with drift checking, a contention matrix, and minority reports.
---

# AI Council & Human-Readable Minutes (`v1.6.0`)

Use **Council Mode** whenever a choice has **high uncertainty + high rework cost**—research ideas, architecture bets, product/strategy decisions, or stubborn root-cause debugging.

## When to Trigger Council (4 Orthogonal Modes)

| `--mode` | Use Case | What Critics Attack |
| :--- | :--- | :--- |
| **`research`** | Research ideas, paper hypotheses, experiment design, Reviewer #2 stress-test | Novelty/prior-art collision, core assumption counterexamples, baseline fairness, cheapest falsification MVP |
| **`architecture`** | Tech stack selection, refactor vs rewrite, concurrency/storage/security design | Problem-solution fit, production failure modes, simpler alternatives, migration & rollback safety (file/metric anchored) |
| **`decision`** | Product roadmap, scope/priority trade-offs, general high-stakes decisions | Goal framing, hidden opportunity costs, irreversibility (one-way vs two-way door), cheapest info check |
| **`debug`** | Stubborn bugs, performance regressions, unexplained metric anomalies | Competing Top-3 root-cause hypotheses (breaks single-model anchoring), missing telemetry, discriminating probe |

Available specialized critic personas: `reviewer2`, `premortem` (*"assume it failed 6 months from now — trace the top 3 mechanical death causes"*), `theory_critic`, `systems_critic`, `architect`, `security_critic`, `product_critic`, `debugger`.

### Council Tier & Reasoning Effort Routing (Matches Build Policy)
- **`--tier simple`** (`gpt-6.2-sol · xhigh`): quick low-cost sanity check or early screening.
- **`--tier medium`** (`gpt-6.2-astra · high`): **default for `architecture` / `decision` / `debug`** routine reviews.
- **`--tier hard`** (`gpt-6.2-astra · xhigh`, or `--effort max|ultra` chosen by Antigravity): **default for `research`** idea vetting and irreversible high-stakes bets.
- Non-Codex critics (e.g., `claude`) keep their own configured model while respecting `--effort` (`ultra` auto-maps to `max`); per-critic overrides (`codex:reviewer2:gpt-6.2-astra:max`) always take highest precedence.

> Before spending external model budget, confirm in **one crisp sentence** unless the user already asked for a Council.

## Step 1: Lock the North Star & Gather Evidence First

1. **Lock `--north-star`**: Distill the user's true core objective and non-negotiable constraints into 1–3 sentences. Every round enforces this scope guard (`[SCOPE CHALLENGE]` required if a critic questions the goal itself).
2. **Gather Grounding Evidence (`evidence.md`)**: Pull real prior art, repo code/metrics, or bug logs before calling external models.
3. **Draft the Pitch (`pitch.md`)**: Concise problem statement, candidate proposal, and key assumptions.

Keep temporary `pitch.md` and `evidence.md` in `/tmp/` or the agent's scratch directory. Never leave them untracked in the repository root.

## Step 2: Run Read-Only Council (Optional Mid-Debate Human Steering)

Critics inspect the repository read-only. Round 1 opens with a 2–3 sentence Steelman. Round 2 shuffles the order of peer critiques. Early-stop requires the full requested panel to return a unanimous `GO` or `KILL`. A degraded panel, `PIVOT` or `NEED_INFO` leaves cross-examination open.

The default configuration has one critic and `--rounds` defaults to 1. For Round 2 or `--pause-after-r1`, specify at least two critics in `--critics`. Cross-examination needs two successful Round 1 critiques.

```bash
codex-orch providers

# Fast 1-round blind critique or 2-round auto-early-stop panel
# (automatically archives human-readable minutes to `docs/ai-orchestration/council/<YYYYMMDD>-<topic>.md`!):
codex-orch council --topic sparse-routing --mode research \
  --north-star "Cut decode KV memory >=40% at <0.1 PPL cost without retraining." \
  --pitch-file /tmp/pitch.md --evidence-file /tmp/evidence.md \
  --critics codex:reviewer2,codex:premortem \
  --rounds 2

# Co-STORM style Human-in-the-Loop mid-debate steering (pause after R1 -> human steers -> R2):
codex-orch council --topic storage-engine --mode architecture \
  --north-star "Single-node local durability with zero external DB ops." \
  --pitch-file /tmp/pitch.md --evidence-file /tmp/evidence.md \
  --critics codex:architect,codex:premortem \
  --pause-after-r1

# After human reads the R1 brief and gives a course-correction (updates the same archived minutes in-place!):
codex-orch council --continue-session latest \
  --steer "Ignore multi-node sharding; focus strictly on crash recovery and read latency < 10ms."
```

## Step 3: Mandatory Chair Synthesis — Human-Readable Council Minutes

In an uninitialized repository, use `--no-save` to avoid creating an untracked `docs/ai-orchestration/` folder. On continuation it also keeps the saved archive untouched.

`--continue-session` refreshes the executive table, steering and transcripts. Edit the Chair synthesis between `<!-- council:chair-synthesis:start -->` and `<!-- council:chair-synthesis:end -->` to preserve it across rounds. Continuing an already-`COMPLETED` session requires `--force`.

`codex-orch council` automatically writes a structured skeleton + Mermaid overview + folded verbatim transcripts (`<details>`) to **`docs/ai-orchestration/council/<YYYYMMDD>-<topic>.md`** (configurable via `codex-orch.toml` `[paths]`; pass `--no-save` for throwaway scratch runs only stored in `.agent_runs/_council/`).

**CRITICAL CHAIR RULE**: Never dump raw critic output or a vague 1-line summary! As **Chair**, Antigravity MUST read every critic's response, fill in the Chair sections of `council_minutes.md`, and present a clear, scannable **Human-Readable Council Minutes** brief covering:

1. **核心目标锚点、Steelman 核对与防跑偏检查（North Star & Drift Check）**:
   - Verify each critic's opening `## Steelman` restatement — did they truly understand the proposal or attack a strawman?
   - Explicitly audit whether the discussion stayed on track (`未偏离` vs `存在跑偏讨论 — 已隔离`).
2. **30 秒决策摘要 + 5 秒 Mermaid 辩论全景图**:
   - Panel verdict summary table + Chair one-sentence recommendation (`GO` | `PIVOT` | `KILL` | `NEED_INFO`) + enriched concise Mermaid contention graph.
3. **核心关注点与争论焦点矩阵（Focus & Contention Matrix）**:
   - Concrete table of the 3–6 main points discussed: `核心议题 | 为何关键 | 各方立场与核心论据 | 共识/分歧 | 是否紧扣目标`.
4. **未被反驳的少数派保留意见（Unrefuted Minority Report）**:
   - **Anti-Consensus-Collapse Law**: NEVER average away a valid minority objection by majority vote! Highlight any dissenting risk that peers failed to refute with evidence.
5. **立场演变与防奉承审计（Round 1 -> Round 2 Audit）** *(when 2 rounds ran)*:
   - Track `HELD_FIRM` vs `UPDATED_ON_EVIDENCE`, and raise a red **Sycophancy Warning** if a critic flipped without new evidence.
6. **最小验证动作、人类拍板与推翻条件（Revisit Triggers / ADR 留档）**:
   - Cheapest discriminating experiment/probe + 1–3 questions for the human + explicit **Revisit Triggers** (what new metric or fact would overturn today's decision later).
7. **完整原始发言可溯源**：Keep full verbatim transcripts folded inside `<details>` blocks in `council_minutes.md` and link the file with a clickable `file://` link.

## Step 4: Clean Handoff After Human Approval

- If human decides **`GO`** (or approves a **`PIVOT`**): record the final decision + Revisit Triggers directly in the archived minutes under `docs/ai-orchestration/council/<YYYYMMDD>-<topic>.md` and hand off cleanly to `Build` mode (`dual-ai-codex-orchestrator` skill).
- If human decides **`KILL`** or **`NEED_INFO`**: keep the saved minutes under `docs/ai-orchestration/council/` as an institutional decision record and stop without wasting build cycles.
