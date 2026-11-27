# Dual-AI Codex Orchestrator (`v1.1.0`)

独立可多机同步的 **Antigravity 全局插件 + 零依赖全局 CLI（`codex-orch`）**，用于在任意 Git 项目中落地“**Antigravity 主控架构/审查 + 本机 OpenAI Codex CLI 编码迭代**”工程级工作流。

## 核心特性
- **纯 Python 3.12 标准库，零外部依赖**，跨 Linux / macOS 机器即装即用。
- **项目级永久默认规则（`GEMINI.md`）**：在任意业务仓库执行一次 `codex-orch init`，即写入仅 Antigravity 加载的 `GEMINI.md`（避免 Codex 误读 `AGENTS.md` 冲突），该仓库后续所有新 Session 涉及代码编写/模块实现均自动走双 AI 协同。
- **任务难度三级路由（`--tier`）**：
  - `simple` → `gpt-6.2-sol` (`xhigh`)
  - `medium` → `gpt-6.2-astra` (`high`)
  - `hard` → `gpt-6.2-astra` (`xhigh` / `max` / `ultra`，主控按风险选择)
- **验证门禁驱动升档与死循环保护（`codex-orch escalate`）**：沿阶梯逐级升档；同一 Ticket 连续失败/超时 ≥ 2 次时自动切换新线程破除上下文死循环。
- **能力预检与配额护栏**：派单前校验 `~/.codex/models_cache.json`；内置 `codex-orch quota` 实时探活本机 Codex 剩余配额，支持 `--quota-guard` 在低配额时预警并封顶 `max`/`ultra`。
- **一 Task 一记录 + 按档位成本报表**：`codex-orch new-task` 在目标项目生成 `docs/tasks/<TICKET>-*.md`；`codex-orch report` 统计按 Ticket 与按模型/强度档位的耗时、成功率、缓存命中率与 Token 消耗。

---

## 多机同步与安装指南

### 1. 推送到你自己的 Git 远端（首次）
```bash
git remote add origin <你的私有或公开Git仓库地址>
git push -u origin main
```

### 2. 在任意一台新机器上安装（一行命令）
```bash
git clone <你的Git仓库地址> ~/dual-ai-codex-orchestrator
cd ~/dual-ai-codex-orchestrator
./install.sh
```
默认采用 `--link` 软链模式：
- `~/.gemini/config/plugins/dual-ai-codex-orchestrator` → 本仓库
- `~/.local/bin/codex-orch` → 本仓库内的 `codex_orch.py`

以后在任何机器上同步升级工具本身，只需执行：
```bash
cd ~/dual-ai-codex-orchestrator && git pull
```
插件规则与 `codex-orch` CLI 都会立即生效（如环境需要物理拷贝安装，改用 `./install.sh --copy` 即可）。

---

## 常用命令速查

```bash
# 在任意业务仓库初始化治理骨架、项目级 GEMINI.md 默认规则与 .gitignore
codex-orch init

# 查看本机 Codex 实时剩余配额与重置倒计时
codex-orch quota

# 新建单任务工作记录单（docs/tasks/）
codex-orch new-task --ticket T1 --title "core-api" --milestone M1

# 按难度分级派单（可选 --quota-guard 低配额护栏）
codex-orch run --ticket T1 --tier simple --prompt-file spec.md
codex-orch run --ticket T2 --tier medium --quota-guard --prompt-file spec.md
codex-orch run --ticket T3 --tier hard --effort max --quota-guard --prompt-file spec.md

# 小改动审查意见降档打回续跑
codex-orch resume --ticket T1 --tier simple --thread-id <THREAD_ID> --prompt-file review.md

# 失败/超时后自动沿阶梯升档（--dry-run 可先预演）
codex-orch escalate --ticket T2 --dry-run
codex-orch escalate --ticket T2 --quota-guard --prompt-file handoff.md

# 查看按 Ticket 和按模型/强度档位的成本、缓存命中率与耗时报表
codex-orch report
```
