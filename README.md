# Dual-AI Codex Orchestrator (`v1.2.0`)

独立可多机同步的 **Antigravity 全局插件 + 零依赖全局 CLI（`codex-orch`）**，用于在任意 Git 项目中落地“**Antigravity 主控架构/审查 + 本机 OpenAI Codex CLI 并行编码迭代**”工程级工作流。

## 核心特性（全部基于 Python 3.12 标准库，零 pip 依赖）
1. **真·Git Worktree 隔离（`codex-orch worktree` / `--worktree`）**：每个 Ticket 独立建在 `.worktrees/<ID>/`，主工作目录稳守 `main`，多会话/多 Worker 并发零冲突。
2. **项目配置 + 多机本机覆写（`codex-orch.toml` + `codex-orch.local.toml`）**：原生 `tomllib` 解析，共享 `setup` Hook / `[gates]` / `[tiers]`，不同机器的 `JAVA_HOME`、超时与配额阈值写在 `.gitignore` 忽略的 `codex-orch.local.toml`。
3. **0-Token 自动化门禁与回滚检查点（`codex-orch verify` / `--verify` / `--checkpoint`）**：脚本直接跑完项目门禁并输出结构化 PASS/FAIL 与精简报错日志；每轮改动自动打 `wip(<TICKET>)` 检查点（拒绝污染 `main`/`master`）。
4. **截图视觉闭环（`-i` / `--image`）**：原生透传截图给 `codex exec -i` / `resume -i`，配合 `android screen capture` 或网页截图实现看图修 UI。
5. **Task DAG 依赖图与并行执行引擎（`codex-orch dag`）**：支持环检测、拓扑分波、Mermaid 依赖图导出、多 Worktree 并行调度与断点续跑（`--resume`），提供 **默认波次主控审查门禁** 与 **`--auto-merge` 全自动 CI 门禁合入** 双模式。
6. **三级难度路由 + 阶梯升档 + 配额护栏**：`simple` (`gpt-6.2-sol · xhigh`) / `medium` (`gpt-6.2-astra · high`) / `hard` (`gpt-6.2-astra · xhigh|max|ultra`)、`codex-orch escalate`（连续失败 ≥ 2 轮自动换新线程破除死循环）、`codex-orch quota` 与 `--quota-guard`、以及按模型/强度档位统计的 `codex-orch report`。

---

## 多机同步与安装

```bash
# 首次推送到你自己的 Git 远端
git remote add origin <你的仓库地址>
git push -u origin main

# 在任意一台新电脑上一行安装（默认软链模式，git pull 即自动同步插件与 CLI）
git clone <你的仓库地址> ~/dual-ai-codex-orchestrator
cd ~/dual-ai-codex-orchestrator && ./install.sh
```

---

## 常用命令速查

```bash
# 1. 在业务仓库初始化 GEMINI.md 默认规则、codex-orch.toml、docs/ 骨架与 .gitignore
codex-orch init

# 2. 单任务 Worktree 隔离开发 + 0-Token 自动门禁 + 回滚检查点 + 可选 UI 截图
codex-orch new-task --ticket T1 --title "core-api" --milestone M1
codex-orch run --ticket T1 --tier medium --worktree --verify --checkpoint --quota-guard \
  --image docs/ui.png --prompt-file spec.md

# 3. 单独执行 0-Token 门禁 / 打检查点 / 清理 Worktree
codex-orch verify --ticket T1
codex-orch checkpoint --ticket T1 --label "before-refactor"
codex-orch worktree list
codex-orch worktree remove --ticket T1 --delete-branch

# 4. Task DAG 校验、Mermaid 规划与并行执行
codex-orch dag validate docs/dag.toml
codex-orch dag plan docs/dag.toml --format mermaid
codex-orch dag run docs/dag.toml --max-parallel 2          # 默认波次审查门禁
codex-orch dag mark-done docs/dag.toml --task T1 --merge   # 审过合并并解锁下一波
codex-orch dag run docs/dag.toml --resume                  # 断点续跑下一波（T2/T3 真并行）

# 5. 升档、配额体检与按档位成本报表
codex-orch escalate --ticket T1 --dry-run
codex-orch quota
codex-orch report
```
