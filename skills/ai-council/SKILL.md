---
name: ai-council
description: >-
  Anti-sycophancy multi-model AI Council & human-readable meeting minutes workflow for ANY
  high-stakes or high-uncertainty decision before committing time or code: research ideas &
  Reviewer #2 stress-tests (`research`), system design & tech stack trade-offs (`architecture`),
  product/priority/general strategy decisions (`decision`), and stubborn root-cause bug triage
  (`debug`). Use this skill whenever the user wants multiple AI perspectives to debate a
  question, challenge assumptions, prevent blind spots, or produce human-readable council
  minutes with drift checking and a contention matrix.
---

# AI Council & Human-Readable Minutes (`v1.4.0`)

Use **Council Mode** whenever a choice has **high uncertainty + high rework cost**—not only for academic research, but also for architecture bets, product/strategy trade-offs, and stubborn root-cause debugging.

## When to Trigger Council (4 Orthogonal Modes)

| `--mode` | Use Case | What Critics Attack |
| :--- | :--- | :--- |
| **`research`** | Research ideas, paper hypotheses, experiment design, Reviewer #2 stress-test | Novelty/prior-art collision, core assumption counterexamples, baseline fairness, cheapest falsification MVP |
| **`architecture`** | Tech stack selection, refactor vs rewrite, concurrency/storage/security design | Problem-solution fit, production failure modes, simpler alternatives, migration & rollback safety |
| **`decision`** | Product roadmap, scope/priority trade-offs, general high-stakes decisions | Goal framing, hidden opportunity costs, irreversibility (one-way vs two-way door), cheapest info check |
| **`debug`** | Stubborn bugs, performance regressions, unexplained metric anomalies | Competing Top-3 root-cause hypotheses (breaks single-model anchoring), missing telemetry, discriminating probe |

> Before spending external model budget, confirm in **one crisp sentence** (e.g., *"This is a high-impact architecture bet — want me to run a blind AI Council (`architecture` mode) and bring back structured meeting minutes with a Drift Check before we touch code?"*) unless the user already asked for a Council.

## Step 1: Lock the North Star & Gather Evidence First

Never run an ungrounded debate or let critics silently hijack the user's goal.
1. **Lock `--north-star`**: Distill the user's true core objective and non-negotiable constraints into 1–3 crisp sentences. This anchor is injected into every round so critics cannot silently change the topic (if they challenge the goal itself, they must label it `[SCOPE CHALLENGE]`).
2. **Gather Grounding Evidence (`evidence.md`)**: Pull real prior art, repo code/metrics, or bug logs before calling external models so the debate is anchored in facts rather than parametric memory.
3. **Draft the Pitch (`pitch.md`)**: Concise problem statement, candidate proposal, and key assumptions.

## Step 2: Run Read-Only, Anti-Sycophancy Council (`codex-orch council`)

Council runs are strictly **read-only** (never modify repository code) and hard-capped at `<= 2` rounds to prevent sycophancy:

```bash
codex-orch providers

# Research idea vetting:
codex-orch council --topic sparse-routing --mode research \
  --north-star "Cut decode KV memory >=40% at <0.1 PPL cost without retraining." \
  --pitch-file pitch.md --evidence-file evidence.md \
  --save-to docs/council/sparse-routing-minutes.md

# Architecture / general decision / stubborn bug triage (2-round anonymized cross-exam):
codex-orch council --topic storage-engine --mode architecture \
  --north-star "Single-node local durability with zero external DB ops." \
  --pitch-file pitch.md --evidence-file evidence.md \
  --critics codex:architect,codex:security_critic \
  --rounds 2 --save-to docs/council/storage-engine-minutes.md

# Heterogeneous multi-family panel once Claude CLI is enabled:
codex-orch council --topic roadmap-bet --mode decision \
  --north-star "Ship v2 within 2 weeks without breaking existing API clients." \
  --pitch-file pitch.md --evidence-file evidence.md \
  --critics claude:product_critic,codex:architect \
  --rounds 2 --save-to docs/council/roadmap-bet-minutes.md
```

## Step 3: Mandatory Chair Synthesis — Human-Readable Council Minutes

`codex-orch council` writes a structured skeleton + folded verbatim transcripts (`<details>`) to `.agent_runs/_council/<session>/council_minutes.md` (and `--save-to` if provided).

**CRITICAL CHAIR RULE**: Never dump raw critic output or a vague 1-line summary to the user! As **Chair**, Antigravity MUST read every critic's response, fill in the Chair sections of `council_minutes.md`, and present a clear, scannable **Human-Readable Council Minutes** brief covering:

1. **核心目标锚点与防跑偏检查（North Star & Drift Check）**:
   - Restate the user's North Star goal.
   - Explicitly audit whether the discussion stayed on track (`未偏离` vs `存在跑偏讨论 — 已列出并隔离`), flagging any tangents or `[SCOPE CHALLENGE]` points so the human immediately knows whether the core direction stayed intact.
2. **30 秒决策摘要（Executive Brief）**:
   - Panel verdict summary table + Chair recommendation (`GO` | `PIVOT` | `KILL` | `NEED_INFO`) in one crisp sentence.
3. **核心关注点与争论焦点矩阵（Focus & Contention Matrix）**:
   - Concrete table of the 3–6 main points discussed: `核心议题 | 为何关键 | 各方立场与核心论据 | 共识/分歧 | 是否紧扣目标`. Never artificially smooth over sharp disagreements!
4. **立场演变与防奉承审计（Round 1 -> Round 2 Audit）** *(when 2 rounds ran)*:
   - Who held firm, who updated their stance based on concrete evidence, and an explicit **Sycophancy Warning** if any critic folded without new evidence.
5. **最小验证动作 & 待人类拍板（Next Check & Human Steering）**:
   - The cheapest discriminating experiment/probe (24–48h MVP or read-only check) plus 1–3 clear questions for the human to decide or course-correct.
6. **原始发言可溯源**：Keep full verbatim critic outputs folded inside `<details>` blocks in the saved `council_minutes.md` and link it to the user with a clickable `file://` link.

## Step 4: Clean Handoff After Human Approval

- If human decides **`GO`** (or approves a **`PIVOT`**): hand off cleanly to `Build` mode (`dual-ai-codex-orchestrator` skill).
  - In `research` profile repos, use **Lightweight Research Build** (skip heavy engineering ceremonies; focus diff review on anti-reward-hacking, zero data leakage, fixed seeds, and plot-to-log fidelity).
- If human decides **`KILL`** or **`NEED_INFO`**: keep the saved `council_minutes.md` as an institutional decision record and stop without wasting build cycles.
