# Dual-AI Codex Orchestrator (`v1.3.0`)

独立可多机同步的 **Antigravity 全局插件（含工程 & 科研双按需 Skill）+ 零依赖全局 CLI（`codex-orch`）**，支持在任意 Git 仓库中按项目类型自适应切换 **Direct / Council / Build** 三种工作模式，并在底层打通多 CLI 适配器（当前即刻可用 `codex`，预留即插即用 `claude` / `gemini` 接口）。

## 核心特性（全部基于 Python 3.12 标准库，零 pip 依赖）

1. **3 种正交项目画像 + 按需加载双 Skill（防臃肿）**：
   - `codex-orch init --profile engineering|research|hybrid`：
     - `engineering`（默认）：完整工程治理（任务单 + Worktree + 0-Token 门禁 + 严格 Diff / Oracle Protection 审查）。
     - `research`（轻量科研）：跳过繁琐工程模板，仅生成 `docs/research/IDEA_TEMPLATE.md` 与科研防作弊路由规则（固定种子、零数据泄露、评测脚本防篡改、图表与日志一致）。
     - `hybrid`：科研探索脚本走轻规则、核心代码走工程规则。
   - 插件内拆分为两个独立 Skill：`dual-ai-codex-orchestrator`（工程构建）与 `research-council`（科研立项/架构思辨），按需加载、平时零上下文负担。
2. **多模型防奉承思辨协议（`codex-orch council`）**：
   - 强制 **证据锚点（`--evidence-file`）→ 首轮并发独立盲评 → 可选匿名交叉质询（硬上限 2 轮，隐去模型名）→ `GO / PIVOT / KILL` 决策卡**。
   - 今日即可用本机 `codex`（严格 `--sandbox read-only`）配合 Antigravity 跑通；未来启用 Claude 仅需在 `codex-orch.local.toml` 开启 `[providers.claude]` 或传 `--critics claude:reviewer2,codex:theory_critic`。
3. **薄型多 CLI 适配器（`codex-orch providers`）**：
   - 统一封装 `codex exec`、`claude -p --output-format json --permission-mode plan --restricted`（已预留完整协议与 effort 归一化）、`gemini -p`；支持通过 `codex-orch.toml` `[roles]` 一行互换角色。
4. **真·Git Worktree 隔离（`codex-orch worktree` / `--worktree`）**：每个 Ticket 独立建在 `.worktrees/<ID>/`，主工作目录稳守 `main`，多会话/多 Worker 并发零冲突。
5. **双层 TOML 配置（`codex-orch.toml` + `codex-orch.local.toml`）& 0-Token 门禁/检查点（`verify` / `checkpoint`）**：原生 `tomllib` 解析，共享 `setup` / `[gates]` / `[tiers]`，本机差异写在 `.gitignore` 忽略的 `codex-orch.local.toml`。
6. **截图视觉闭环（`-i` / `--image`）& Task DAG 并行引擎（`codex-orch dag`）**：支持环检测、拓扑分波、Mermaid 导出、多 Worktree 并发执行与默认波次审查门禁（`--resume` / `--auto-merge`）。
7. **三级难度路由 + 阶梯升档 + 配额护栏**：`simple` (`gpt-6.2-sol · xhigh`) / `medium` (`gpt-6.2-astra · high`) / `hard` (`gpt-6.2-astra · xhigh|max|ultra`)、`escalate`、`quota`、`--quota-guard` 与 `report`。

---

## 多机同步与安装

```bash
# 首次推送到你自己的 Git 远端
git remote add origin <你的仓库地址>
git push -u origin main --tags

# 在任意一台新电脑上一行安装（默认软链模式，git pull 即自动同步插件与 CLI）
git clone <你的仓库地址> ~/dual-ai-codex-orchestrator
cd ~/dual-ai-codex-orchestrator && ./install.sh
```

---

## 常用命令速查

```bash
# 1. 按项目画像初始化（engineering | research | hybrid）
codex-orch init --profile engineering
codex-orch init --profile research        # 轻量科研项目，不生成重型工程模板
codex-orch providers                      # 查看当前画像、角色绑定与本机已装 CLI

# 2. 科研 Idea / 架构方案防奉承思辨（只读，不改动仓库文件）
codex-orch council --topic sparse-routing \
  --pitch-file pitch.md --evidence-file evidence.md \
  --mode research --rounds 1 --save-to docs/research/sparse-routing-vet.md

# 未来启用 Claude 后一行切换异构双盲交叉质询（硬上限 2 轮）
codex-orch council --topic sparse-routing \
  --pitch-file pitch.md --evidence-file evidence.md \
  --critics claude:reviewer2,codex:theory_critic --rounds 2

# 3. 单任务 Worktree 隔离开发 + 0-Token 门禁 + 回滚检查点 + 可选 UI 截图
codex-orch new-task --ticket T1 --title "core-api" --milestone M1
codex-orch run --ticket T1 --tier medium --worktree --verify --checkpoint --quota-guard \
  --image docs/ui.png --prompt-file spec.md

# 4. Task DAG 校验、Mermaid 规划与并行执行
codex-orch dag validate docs/dag.toml
codex-orch dag plan docs/dag.toml --format mermaid
codex-orch dag run docs/dag.toml --max-parallel 2          # 默认波次审查门禁
codex-orch dag mark-done docs/dag.toml --task T1 --merge   # 审过合并并解锁下一波
codex-orch dag run docs/dag.toml --resume                  # 断点续跑下一波

# 5. 门禁、升档、配额体检与按档位成本报表
codex-orch verify --ticket T1
codex-orch escalate --ticket T1 --dry-run
codex-orch quota
codex-orch report
```

---

## License

Released under the [MIT License](./LICENSE) © 2026 TerryShe.
