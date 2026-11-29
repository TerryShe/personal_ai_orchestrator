# Personal AI Orchestrator

[![CI](https://github.com/TerryShe/personal_ai_orchestrator/actions/workflows/ci.yml/badge.svg)](https://github.com/TerryShe/personal_ai_orchestrator/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-zero%20(stdlib)-brightgreen.svg)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](./LICENSE)

一个轻量、零外部依赖的 **多 AI 协同工作流框架**（Antigravity 全局插件 + `codex-orch` 命令行工具）。

它的核心理念很简单：**你不需要记住一堆命令或参数，平时只管用自然语言提需求**——系统会根据你的项目类型（工程 / 科研 / 混合）和当前意图，自动决定是直接回答、拉多模型先辩论把关，还是开隔离工作区并行写代码并做独立审查。

---

## 为什么需要它？

用 AI 做真实项目或科研时，经常会遇到 4 个让人头疼的问题：

1. **“既当运动员又当裁判”**：同一个 AI 写完代码自己说“没问题”，有时甚至为了跑通测试偷偷改弱断言。
2. **“聊科研太爱夸人”**：你丢给 AI 一个不太成熟的 Idea，它顺着你说“太有创新性了”，结果白跑两周实验才发现早有论文做过或假设根本不成立。
3. **“多任务打架”**：同时改两个功能或开多个会话时，Git 分支切来切去互相覆盖。
4. **“换台电脑就重配一遍”**：脚本、规范、本机路径全散落在各个仓库里，多机同步很麻烦。

**Personal AI Orchestrator** 用一套极简底座同时解决这 4 件事：
- **规划审查与写代码分离**：主控 AI（Antigravity / Gemini）负责拆需求、审 Diff、跑本地测试门禁；编码 AI（本机 `codex` CLI）在隔离的 Git Worktree 里专心写代码。
- **科研立项先过“严厉审稿人”**：写代码前，先拉文献底稿，再让外部模型做**防奉承、限 2 轮**的盲审挑刺，直接给 **`GO / PIVOT / KILL`** 结论和最小证伪实验。
- **科研与工程规则解耦**：科研项目不需要写繁琐的工程任务单；工程项目也不会丢掉严格门禁。
- **零依赖、可多机同步**：纯 Python 3.12 标准库，一个 `git pull` 自动同步全部电脑。

---

## 工作方式一览

你只需要正常说话，框架会在底层自动路由到 **3 种互不重叠的工作模式**：

```mermaid
flowchart LR
    You["你用自然语言提需求"] --> Router{"自动判断意图 & 项目类型"}
    Router -->|"提问 / 查资料 / 改一两行"| Direct["Direct 直出<br/>零多余流程，直接搞定"]
    Router -->|"评估科研 Idea / 重大选型"| Council["Council 思辨<br/>只动脑不改代码，限 2 轮盲审<br/>输出 GO / PIVOT / KILL"]
    Router -->|"明确开发 / 跑实验 / 修 Bug"| Build["Build 隔离构建<br/>独立 Worktree 写码 + 门禁 + Diff 审查"]
    Council -->|"你拍板 GO"| Build
```

### 角色分工

| 角色 | 负责什么 | 当前默认实现 |
| :--- | :--- | :--- |
| **你（决策者）** | 定方向、拍板 `GO / PIVOT / KILL`、掌控关键里程碑 | 人类 |
| **主控 / 架构师 / 审稿主席** | 拆任务、查文献、定难度档位、独立审查 `git diff`、控制合并 | Antigravity（Gemini） |
| **执行工程师 / 外部审稿人** | 在隔离目录里写代码与测试，或扮演严厉 Reviewer #2 挑刺 | 本机 OpenAI `codex` CLI |
| **扩展席位（已预留接口）** | 跨家族异构辩论（防回音室），或与 Codex 互换编码/审查角色 | 本机 `claude` CLI（随时一行开启） |

---

## 快速开始（2 分钟上手）

### 前置条件
- Linux / macOS，**Python 3.12+**（不需要 `pip install` 任何包）
- 已安装并登录本机 [OpenAI Codex CLI](https://github.com/openai/codex)（`codex` 在 `PATH` 中）
- Antigravity（插件会自动发现，无需手动配置路径）

### 第 1 步：克隆并安装

```bash
git clone https://github.com/TerryShe/personal_ai_orchestrator.git ~/personal_ai_orchestrator
cd ~/personal_ai_orchestrator
./install.sh
```

> 默认采用**软链安装**：以后你在任意电脑执行 `git pull`，Antigravity 插件和全局 `codex-orch` 命令都会自动更新。

检查一下环境是否就绪：

```bash
codex-orch providers
codex-orch quota
```

### 第 2 步：在你的项目里初始化（每个项目只需一次）

进入任意 Git 项目目录，按项目性质三选一：

```bash
# 软件工程项目（App / 后端 / 工具库）：完整分支、任务单与严格门禁
codex-orch init --profile engineering

# 科研 / 算法实验项目（推荐轻量）：不生成工程样板，专注 Idea 评估与防数据泄露
codex-orch init --profile research

# 混合项目：实验脚本走轻规则，核心代码走工程规则
codex-orch init --profile hybrid
```

这一步会在项目里生成 `GEMINI.md`（让 Antigravity 在所有新会话里自动记住这套规则）和 `codex-orch.toml`（项目配置），并自动把临时记录与本机覆盖文件加入 `.gitignore`。

### 第 3 步：直接开始用自然语言工作

初始化完以后，**平时基本不需要再手敲 `codex-orch` 命令**——直接跟 Antigravity 对话即可。

---

## 四个最常见的真实使用场景

### 场景 1：聊出一个科研 Idea，想知道值不值得做（Council 模式）

> **你只需要说**：“我有个新想法：用 XXX 替代 YYY 来降低长上下文显存，帮我看看值不值得当论文方向。”

**系统会自动帮你做**：
1. 先联网/查资料整理一份简短的**真实文献底稿**（避免 AI 凭空编造“创新点”）。
2. 向你一句话确认后，调用 `codex-orch council`（严格只读，绝不改动仓库文件），让外部模型扮演**严厉顶会审稿人（Reviewer #2）**，围绕 5 个维度挑刺：新颖性碰撞、核心假设反例、基线公平性、最小证伪实验成本、以及最终裁决。
3. 最多交锋 2 轮（防止模型聊多了开始互相奉承），最后交给你一张 **`GO / PIVOT / KILL` 决策卡 + 24–48 小时最小验证实验方案**。
4. 只有当你拍板 `GO`，才会进入实验代码编写；并且审查重点自动放在**科研诚信检查**（随机种子有没有固定、有没有数据泄露、有没有偷偷改评测指标、图表和原始日志是否一致）。

---

### 场景 2：日常功能开发与修 Bug（Build 模式）

> **你只需要说**：“帮我实现用户认证模块，包含 JWT 刷新和单元测试。”

**系统会自动帮你做**：
1. **自动评估难度并选档**，省额度又不降质量：
   - 简单改动（1–3 个文件 / 小修小补）→ `simple`（`gpt-6.2-sol · xhigh`）
   - 常规功能（单子系统 / 接口 / UI）→ `medium`（`gpt-6.2-astra · high`）
   - 高难攻坚（并发 / 安全 / 复杂排障）→ `hard`（`gpt-6.2-astra · xhigh / max / ultra`）
2. **Git Worktree 物理隔离**：在 `.worktrees/<TICKET>` 独立目录里让 Codex 写代码，你的主工作区稳稳停留在 `main`，开多个窗口也不会互相覆盖。
3. **0-Token 门禁 + 独立审查**：代码写完先自动跑你在 `codex-orch.toml` 里配好的 `lint / test / build`（不花大模型 Token），再由 Antigravity 逐行审 `git diff`，重点拦截“删测试/改弱断言”等投机行为。
4. **自动检查点与卡壳破局**：每轮改动自动打回滚点；如果某个 Bug 连卡 2 轮解不开，自动升档并切新线程带着失败摘要重新排查，避免在死胡同里空转。
5. **UI 看图修界面**：遇到前端/Android 界面问题，可以直接把截图传给 Codex（`--image`）对照修复。

---

### 场景 3：一个大需求拆成多条线并行开发（Task DAG）

当你有一个明显可以并行的里程碑，比如“先定接口契约 `T1` → 同时开发后端 `T2` 和客户端 `T3` → 最后跑联调 `T4`”：

```mermaid
flowchart LR
    T1["Wave 1: T1 定接口契约"] --> T2["Wave 2: T2 后端实现"]
    T1 --> T3["Wave 2: T3 客户端实现"]
    T2 --> T4["Wave 3: T4 端到端联调"]
    T3 --> T4
```

- 在一个 TOML 文件里声明任务依赖（参考 [DAG_EXAMPLE.toml](./skills/dual-ai-codex-orchestrator/resources/DAG_EXAMPLE.toml)）。
- 同一波里互不依赖的任务（如 `T2` 和 `T3`）会在**各自的独立 Worktree 里同时跑 Codex**。
- **默认波次守门**：每波跑完自动暂停等你/主控审查合入，确认没问题再一键续跑下一波（对高置信 CI 流水线也支持开启 `--auto-merge` 全自动推进）。

---

### 场景 4：多机同步 & 以后一键接入 Claude

- **多机差异不冲突**：
  - `codex-orch.toml` 提交进 Git，全团队/全电脑共享门禁、环境钩子和模型档位；
  - `codex-orch.local.toml` 自动被 `.gitignore` 忽略，专门放某台电脑独有的路径（如本机 `JAVA_HOME`、代理、超时或额度阈值）。
- **以后想接入 Claude（零改代码）**：
  本框架已预置好 Claude Code CLI（`claude -p --output-format json`）的只读协议适配器。等你哪天想让 **Claude + Codex** 组队做异构双盲科研辩论，只需在 `codex-orch.local.toml` 加上几行：

  ```toml
  [providers.claude]
  enabled = true
  default_model = "opus"
  default_effort = "high"

  [roles]
  research_critic = "claude"
  council_critics = ["claude:reviewer2", "codex:theory_critic"]
  ```

---

## 进阶参考（按需展开）

<details>
<summary><strong>1. 常用 CLI 命令速查（平时大多由 Antigravity 自动代跑）</strong></summary>

```bash
# 查看项目画像、角色绑定与本机可用模型 CLI
codex-orch providers

# 查看 Codex 订阅剩余额度与历史任务耗时/Token 报表
codex-orch quota
codex-orch report

# 科研 Idea / 架构方案只读评审（支持 --dry-run 预览）
codex-orch council --topic my-idea \
  --pitch-file pitch.md --evidence-file evidence.md \
  --mode research --rounds 1 --save-to docs/research/my-idea-vet.md

# 异构双盲交叉质询（硬上限 2 轮，隐去模型名）
codex-orch council --topic my-idea \
  --pitch-file pitch.md --evidence-file evidence.md \
  --critics claude:reviewer2,codex:theory_critic --rounds 2

# 单任务隔离开发 + 0-Token 门禁 + 回滚点 + 配额护栏 + 可选截图
codex-orch new-task --ticket T1 --title "auth-api" --milestone M1
codex-orch run --ticket T1 --tier medium --worktree --verify --checkpoint --quota-guard \
  --image docs/ui.png --prompt-file spec.md

# 单独运行门禁 / 打回滚点 / 升档 / 管理 Worktree
codex-orch verify --ticket T1
codex-orch checkpoint --ticket T1 --label "before-refactor"
codex-orch escalate --ticket T1 --dry-run
codex-orch worktree list
codex-orch worktree remove --ticket T1 --delete-branch

# Task DAG 校验、导出 Mermaid 图与分波执行
codex-orch dag validate docs/dag.toml
codex-orch dag plan docs/dag.toml --format mermaid
codex-orch dag run docs/dag.toml --max-parallel 2
codex-orch dag mark-done docs/dag.toml --task T1 --merge
codex-orch dag run docs/dag.toml --resume
```

</details>

<details>
<summary><strong>2. 项目配置文件示例（codex-orch.toml）</strong></summary>

```toml
[project]
profile = "engineering"   # engineering | research | hybrid
auto_route = true

[worktree]
dir = ".worktrees"
# 新建 worktree 时自动执行的初始化命令（例如链接 .venv 或复制本机配置）
setup = []

[gates]
# codex-orch verify 运行的 0-Token 本地确定性检查
lint = "ruff check src tests"
test = "pytest -q"

[tiers.simple]
model = "gpt-6.2-sol"
effort = "xhigh"

[tiers.medium]
model = "gpt-6.2-astra"
effort = "high"

[tiers.hard]
model = "gpt-6.2-astra"
effort = "xhigh"
```

完整模板见 [CONFIG_TEMPLATE.toml](./skills/dual-ai-codex-orchestrator/resources/CONFIG_TEMPLATE.toml)。

</details>

<details>
<summary><strong>3. 仓库结构、测试与卸载</strong></summary>

为了避免日常对话加载无关上下文，本插件内部按**渐进式按需加载（Progressive Disclosure）**拆分为两个独立 Skill：

```text
personal_ai_orchestrator/
├── plugin.json                              # Antigravity 插件清单
├── install.sh / uninstall.sh / Makefile     # 安装、卸载与测试入口
├── skills/
│   ├── dual-ai-codex-orchestrator/          # [工程 Skill] Build 模式、Worktree、DAG
│   │   ├── SKILL.md
│   │   ├── resources/                       # 配置、DAG、研究 Pitch 与 GEMINI.md 模板
│   │   └── scripts/
│   │       ├── codex_orch.py                # CLI 主入口
│   │       ├── orch_config.py               # 双层 TOML 配置解析
│   │       ├── orch_worktree.py             # Worktree、门禁与 Checkpoint
│   │       ├── orch_dag.py                  # DAG 拓扑分波与并行调度
│   │       ├── orch_providers.py            # 多 CLI 适配器（Codex / Claude / Gemini）
│   │       ├── orch_council.py              # 防奉承盲审与交叉质询协议
│   │       └── test_codex_orch.py           # 零依赖单元测试套件
│   └── research-council/                    # [科研 Skill] 仅在讨论 Idea/架构辩论时加载
│       └── SKILL.md
└── LICENSE
```

```bash
# 运行全部单元测试
make test

# 复制模式安装（如不想使用软链）
./install.sh --copy

# 卸载插件与全局 CLI
./uninstall.sh
```

</details>

---

## License

Released under the [MIT License](./LICENSE) © 2026 TerryShe.
