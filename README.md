# Personal AI Orchestrator

[![CI](https://github.com/TerryShe/personal_ai_orchestrator/actions/workflows/ci.yml/badge.svg)](https://github.com/TerryShe/personal_ai_orchestrator/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-zero%20(stdlib)-brightgreen.svg)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](./LICENSE)

一个轻量、零外部依赖的 **多 AI 协同工作流框架**（Antigravity 全局插件 + `codex-orch` 命令行工具）。

它的核心理念很简单：**你不需要记住一堆命令或参数，平时只管用自然语言提需求**——系统会根据你的项目类型（工程 / 科研 / 混合）和当前意图，自动决定是直接回答、拉多模型先开会辩论并输出可读纪要，还是开隔离工作区并行写代码并做独立审查。

---

## 为什么需要它？

用 AI 做真实项目、重大决策或科研时，经常会遇到 4 个痛点：

1. **“既当运动员又当裁判”**：同一个 AI 写完代码自己说“没问题”，有时甚至为了跑通测试偷偷改弱断言。
2. **“爱拍马屁 + 黑盒讨论容易跑偏”**：你丢给 AI 一个想法，它顺着你说“太棒了”；就算拉多个模型讨论，要么只给一句黑盒结论，要么甩出几千字聊天记录，你根本不知道它们吵了什么、核心方向有没有被带偏。
3. **“多任务打架”**：同时改两个功能或开多个会话时，Git 分支切来切去互相覆盖。
4. **“换台电脑就重配一遍”**：脚本、规范、本机路径全散落在各个仓库里，多机同步很麻烦。

**Personal AI Orchestrator** 用一套极简底座同时解决这 4 件事：
- **规划审查与写代码分离**：主控 AI（Antigravity / Gemini）负责拆需求、审 Diff、跑本地测试门禁；编码 AI（本机 `codex` CLI）在隔离的 Git Worktree 里专心写代码。
- **动手前先过通用 AI Council，并交付《人类可读会议纪要》**：不只是科研——只要是**高不确定性、做错返工贵**的事（科研立项、架构选型、重大决策、疑难 Bug 会诊），先锁死你的核心目标（North Star），让外部模型盲审挑刺（限 2 轮防奉承），最后交给你一份自带**防跑偏自检、争论焦点矩阵、立场变化审计**的清晰纪要，原始发言折叠可溯源。
- **科研与工程规则解耦**：科研项目不需要写繁琐的工程任务单；工程项目也不会丢掉严格门禁。
- **零依赖、可多机同步**：纯 Python 3.12 标准库，一个 `git pull` 自动同步全部电脑。

---

## 工作方式一览

你只需要正常说话，框架会在底层自动路由到 **3 种互不重叠的工作模式**：

```mermaid
flowchart LR
    You["你用自然语言提需求"] --> Router{"自动判断意图 & 项目类型"}
    Router -->|"提问 / 查资料 / 改一两行"| Direct["Direct 直出<br/>零多余流程，直接搞定"]
    Router -->|"科研 / 架构 / 重大决策 / 疑难会诊"| Council["Council 多模型思辨<br/>锁死目标，只动脑不改代码<br/>交付可读纪要 + 防跑偏检查"]
    Router -->|"明确开发 / 跑实验 / 修 Bug"| Build["Build 隔离构建<br/>独立 Worktree 写码 + 门禁 + Diff 审查"]
    Council -->|"你审完纪要拍板 GO"| Build
```

### 角色分工

| 角色 | 负责什么 | 当前默认实现 |
| :--- | :--- | :--- |
| **你（决策者）** | 定核心目标、看会议纪要纠偏/拍板 `GO / PIVOT / KILL` | 人类 |
| **主控 / 架构师 / 会议主席** | 拆任务、查证据、写可读会议纪要（含防跑偏审计）、独立审 Diff | Antigravity（Gemini） |
| **执行工程师 / 外部审稿人** | 在隔离目录里写代码与测试，或扮演严厉审稿人/盲诊专家挑刺 | 本机 OpenAI `codex` CLI |
| **扩展席位（已预留接口）** | 跨家族异构辩论（防回音室），或与 Codex 互换编码/审查角色 | 本机 `claude` CLI（随时一行开启） |

---

## 快速开始（2 分钟上手）

### 前置条件
- Linux / macOS / **Windows（PowerShell）**，**Python 3.12+**（不需要 `pip install` 任何包）
- 已安装并登录本机 [OpenAI Codex CLI](https://github.com/openai/codex)（`codex` 在 `PATH` 中，或 Windows 已安装 Codex Desktop / VS Code 插件）
- Antigravity（插件会自动发现，无需手动配置路径）

### 第 1 步：克隆并安装

```bash
# Linux / macOS（默认软链安装，`git pull` 即自动同步）
git clone https://github.com/TerryShe/personal_ai_orchestrator.git ~/personal_ai_orchestrator
cd ~/personal_ai_orchestrator
./install.sh
```

```powershell
# Windows（PowerShell：自动安装插件、`codex-orch.cmd`、原生 `codex.exe` 动态垫片并写入 User PATH）
git clone https://github.com/TerryShe/personal_ai_orchestrator.git
cd personal_ai_orchestrator
.\install.ps1
```

> Linux / macOS 默认采用**软链安装**（`git pull` 即自动生效）；Windows 默认采用**复制模式**（兼容 Antigravity Windows 插件扫描器跳过 NTFS Junction 的特性，更新后重跑一次 `.\install.ps1` 即可）。

检查环境是否就绪：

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

这一步会在项目里生成 `GEMINI.md`（让 Antigravity 在所有新会话里自动记住这套规则）和 `codex-orch.toml`（项目配置），把所有需要入库的 AI 协作记录统一收口在 **`docs/ai-orchestration/`** 下，同时自动把机器运行态（`.agent_runs/`、`.worktrees/`、`codex-orch.local.toml`）加入 `.gitignore`。

<details>
<summary><strong>查看项目内统一文档存放规范（零污染你的业务 docs/）</strong></summary>

```text
<你的项目>/
├── GEMINI.md                        # Antigravity 规则入口
├── codex-orch.toml                  # 共享项目配置（可通过 [paths].docs_dir 自定义路径）
├── docs/
│   └── ai-orchestration/            # 【唯一入库目录】所有 AI 编排协作记录集中于此
│       ├── council/                 #   所有 Council 会议纪要与拍板/ADR（自动按日期归档）
│       ├── tasks/                   #   任务单、DAG 定义与 Prompt（engineering / hybrid）
│       ├── BACKLOG.md               #   （仅 engineering / hybrid）
│       └── REVIEW_LOG.md            #   （仅 engineering / hybrid）
├── .agent_runs/                     # [git-ignored] 纯机器原始日志与断点 state.json
└── .worktrees/                      # [git-ignored] 隔离的临时 Git worktree
```

</details>

### 第 3 步：直接开始用自然语言工作

初始化完以后，**平时基本不需要再手敲 `codex-orch` 命令**——直接跟 Antigravity 对话即可。

---

## 四个最常见的真实使用场景

### 场景 1：任何重要决策/科研/架构/疑难会诊，先开 AI Council 拿《会议纪要》

Council **不限于科研**，覆盖 4 类“做错返工成本高”的高频场景：

| 模式 | 什么时候触发 | 审稿重点 |
| :--- | :--- | :--- |
| **`research`** | 科研 Idea 立项、论文假设、实验设计 | 新颖性碰撞、核心假设反例、基线公平性、最小证伪实验 |
| **`architecture`** | 技术选型、存储/并发设计、重构 vs 重写 | 瓶颈匹配度、生产故障模式、更简替代方案、回滚安全性 |
| **`decision`** | 产品路线取舍、需求优先级、重大策略权衡 | 目标是否跑偏、隐性机会成本、可逆性判断、低成本试探 |
| **`debug`** | 卡了很久查不清根因的疑难 Bug / 指标异常 | 独立盲诊 Top-3 根因假设（打破锚定思维）+ 最小定位实验 |

> **你只需要说**：“我想把本地存储从 JSON 换成 SQLite，但不确定复杂度值不值，帮我开个 Council 评估一下。”（或提出科研 Idea / 甩出疑难 Bug 日志）

**`v1.7.0`“轻协议、重推理（Thin Protocol, Thick Reasoning）”设计亮点**：
- **真·异构双核盲审（`--chair-stance-file`）**：即使本机尚未安装 `claude` CLI，Antigravity（Gemini）也会在调用外部模型**之前**先落盘自己的独立盲审结论（`Peer A`），再并发调用 1 席高强度 `codex`（`Peer B`）独立盲审——杜绝“同一模型套多个人设左右互搏”，用一半的调用成本实现真正的跨家族异构碰撞（若双方盲审一致 `GO/KILL` 则第 1 轮后直接早停；若有分歧则第 2 轮交叉质询）。
- **解除基模推理束缚**：无任何人为字数上限（移除旧版 700 词封顶），5 轴变为弹性诊断透镜（无风险维度一行略过，集中全部算力深挖 1–3 个致命根因并要求进只读仓库核查真实源码/日志），同时要求指出重大缺陷时给出**能保住 North Star 的建设性重构方案（Constructive Salvage）**，防止“为了挑刺而挑刺”。
- **分级输出免除仪式税（`--brief` vs `full`）**：中等技术取舍或卡壳排障传 `--brief` 直接输出 3 段式《异构盲审简报》；仅在科研立项与不可逆架构决策时输出完整 7 段式《Council 会议纪要》（含 Drift Check、Mermaid 全景图、争论矩阵、少数派保留报告与 Revisit Triggers）。
1. **核心目标锚点、Steelman 核对与防跑偏检查（Drift Check）**：把你的原始目标（`--north-star`）写死在顶部；强制每个审稿人先用 2–3 句 **Steelman（最强善意复述）**证明“没理解错、没打稻草人”再开批，并支持 `premortem`（事前验尸）视角与 **Round 1 结束暂停 + 人类中途插话纠偏**（`--pause-after-r1` / `--continue-session latest --steer`）。
2. **30 秒决策摘要 + 5 秒 Mermaid 辩论全景图**：各方结论速览表（清晰标出所用模型、思考强度 `effort` 与耗时）+ 主席一句话建议 + 一眼看全局的争论关系图；支持按议题分量动态选档并自动解析本地最新 Astra 版本（`research` 科研立项默认 `hard`：`gpt-6.3-astra · xhigh`，常规评审默认 `medium`：`gpt-6.3-astra · high`，也支持 `--tier simple|medium|hard` 与 `--effort max|ultra|persistent`）；如果 Round 1 各方结论已强一致，还会**自动早停**跳过 Round 2，省额度又防强行吹毛求疵。
3. **核心关注点与争论焦点矩阵**：一张表摊开“大家在吵什么、各自论据是什么、哪里已达成共识、哪里仍有尖锐分歧”。
4. **未被反驳的少数派保留意见（Minority Report）**：严禁按票数淹没少数派有效警告，防止“共识坍塌”。
5. **立场演变与防奉承审计**（2 轮乱序匿名辩论时）：记录谁坚持了立场、谁因具体证据改口，无依据迎合直接标红预警。
6. **最小验证动作、人类拍板与推翻条件（ADR 留档）**：给出最低成本的决胜检验方案，并记录 **Revisit Triggers（什么新数据/条件出现时应推翻今天这个决定）**；所有模型的原始逐字稿折叠在 `<details>` 区里，既不糊脸又能随时溯源。

---

### 场景 2：日常功能开发与修 Bug（Build 模式）

> **你只需要说**：“帮我实现用户认证模块，包含 JWT 刷新和单元测试。”

**系统会自动帮你做**：
1. **自动评估难度并动态解析最新模型**，省额度又不滞后于新基模：
   - 简单改动（1–3 个文件 / 小修小补）→ `simple`（`auto-sol`，当前 `gpt-6.2-sol · xhigh`）
   - 常规功能（单子系统 / 接口 / UI）→ `medium`（`auto-astra`，自动解析最新旗舰，当前 `gpt-6.3-astra · high`）
   - 高难攻坚（并发 / 安全 / 复杂排障）→ `hard`（`auto-astra`，当前 `gpt-6.3-astra · xhigh / max / ultra / persistent`）
2. **Git Worktree 物理隔离**：在 `.worktrees/<TICKET>` 独立目录里让 Codex 写代码，你的主工作区稳稳停留在 `main`，开多个窗口也不会互相覆盖。
3. **0-Token 门禁 + 独立审查**：代码写完先自动跑你在 `codex-orch.toml` 里配好的 `lint / test / build`（不花大模型 Token），再由 Antigravity 逐行审 `git diff`，工程项目拦截“删测试/改弱断言”，科研项目重点查“固定种子/零数据泄露/未篡改评测逻辑”。
4. **自动检查点与卡壳破局**：每轮改动自动打回滚点；连卡 2 轮解不开时自动升档并换新线程带摘要重排，避免在死胡同空转。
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

- 在 TOML 文件里声明任务依赖（参考 [DAG_EXAMPLE.toml](./skills/dual-ai-codex-orchestrator/resources/DAG_EXAMPLE.toml)）。
- 同一波里互不依赖的任务（如 `T2` 和 `T3`）会在**各自的独立 Worktree 里同时跑 Codex**。
- **默认波次守门**：每波跑完自动暂停等你/主控审查合入，确认没问题再一键续跑下一波（对高置信 CI 流水线也支持开启 `--auto-merge` 全自动推进）。

---

### 场景 4：多机同步 & 以后一键接入 Claude

- **多机差异不冲突**：
  - `codex-orch.toml` 提交进 Git，全电脑共享门禁、环境钩子和模型档位；
  - `codex-orch.local.toml` 自动被 `.gitignore` 忽略，专门放某台电脑独有的路径（如本机 `JAVA_HOME`、代理、超时或额度阈值）。
- **以后想接入 Claude（零改代码）**：
  本框架已预置好 Claude Code CLI（`claude -p --output-format json`）的只读协议适配器。等你哪天想让 **Claude + Codex** 组队做异构双盲辩论，只需在 `codex-orch.local.toml` 加上几行：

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

# 推荐：异构双核盲审（Antigravity 先落盘盲审意见 + 1 席 Codex 独立盲审，一致自动早停，分歧自动进入 R2）
codex-orch council --topic storage-tradeoff \
  --mode architecture \
  --north-star "单机零运维持久化，读延迟 < 10ms，无需外部数据库服务" \
  --pitch-file pitch.md --evidence-file evidence.md \
  --chair-stance-file chair_r1.md \
  --critics codex:architect \
  --pause-after-r1

# 轻量异构二诊简报（--brief：省去 Mermaid 与长表格，直出核心分歧、建设性修正与最小验证动作）
codex-orch council --topic cache-race --mode debug --brief \
  --pitch-file pitch.md --chair-stance-file chair_r1.md --critics codex:debugger

# 看完 Round 1 纪要后中途插话纠偏，再进入 Round 2 乱序匿名交叉质询（自动原地更新同一份归档纪要）
codex-orch council --continue-session latest \
  --steer "不要讨论多机分片，聚焦崩溃恢复和单机读延迟"

# 异构双盲交叉质询（硬上限 2 轮，强一致自动早停，可用 --no-early-stop 强制跑第 2 轮）
codex-orch council --topic sparse-routing \
  --mode research \
  --north-star "不重训模型的前提下降低 >=40% KV 显存且 PPL 损失 <0.1" \
  --pitch-file pitch.md --evidence-file evidence.md \
  --critics claude:reviewer2,codex:theory_critic --rounds 2

# 单任务隔离开发（任务单自动生成在 docs/ai-orchestration/tasks/）+ 0-Token 门禁 + 回滚点 + 配额护栏 + 可选截图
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
codex-orch dag validate docs/ai-orchestration/tasks/dag.toml
codex-orch dag plan docs/ai-orchestration/tasks/dag.toml --format mermaid
codex-orch dag run docs/ai-orchestration/tasks/dag.toml --max-parallel 2
codex-orch dag mark-done docs/ai-orchestration/tasks/dag.toml --task T1 --merge
codex-orch dag run docs/ai-orchestration/tasks/dag.toml --resume
```

</details>

<details>
<summary><strong>2. 项目配置文件示例（codex-orch.toml）</strong></summary>

```toml
[project]
profile = "engineering"   # engineering | research | hybrid
auto_route = true

[paths]
docs_dir = "docs/ai-orchestration"   # 所有入库 AI 协作记录的唯一目录，可按项目自定义

[worktree]
dir = ".worktrees"
# 新建 worktree 时自动执行的初始化命令（例如链接 .venv 或复制本机配置）
setup = []

[gates]
# codex-orch verify 运行的 0-Token 本地确定性检查
lint = "ruff check src tests"
test = "pytest -q"

[tiers.simple]
model = "auto-sol"        # 自动解析 ~/.codex/models_cache.json 最新 gpt-*-sol（如 gpt-6.2-sol）
effort = "xhigh"

[tiers.medium]
model = "auto-astra"      # 自动解析 ~/.codex/models_cache.json 最新 gpt-*-astra 或跨代旗舰（如 gpt-6.3-astra）
effort = "high"

[tiers.hard]
model = "auto-astra"
effort = "xhigh"

[council]
default_mode = "auto"     # auto | research | architecture | decision | debug
default_detail = "full"   # full（7 节完整纪要）| brief（3 节快速二诊简报）
max_rounds = 2
anonymize_peers = true
```

完整模板见 [CONFIG_TEMPLATE.toml](./skills/dual-ai-codex-orchestrator/resources/CONFIG_TEMPLATE.toml)。

</details>

<details>
<summary><strong>3. 仓库结构、测试与卸载</strong></summary>

为了避免日常对话加载无关上下文，本插件内部按**渐进式按需加载（Progressive Disclosure）**拆分为两个独立 Skill：

```text
personal_ai_orchestrator/
├── plugin.json                              # Antigravity 插件清单
├── install.sh / uninstall.sh                # Linux & macOS 安装与卸载脚本
├── install.ps1 / uninstall.ps1              # Windows PowerShell 安装与卸载脚本
├── Makefile                                 # 测试入口
├── skills/
│   ├── dual-ai-codex-orchestrator/          # [构建 Skill] Build 模式、Worktree、DAG
│   │   ├── SKILL.md
│   │   ├── resources/                       # 配置、DAG、研究 Pitch 与 GEMINI.md 模板
│   │   └── scripts/
│   │       ├── codex_orch.py                # CLI 主入口
│   │       ├── orch_config.py               # 双层 TOML 配置解析
│   │       ├── orch_worktree.py             # Worktree、门禁与 Checkpoint
│   │       ├── orch_dag.py                  # DAG 拓扑分波与并行调度
│   │       ├── orch_providers.py            # 多 CLI 适配器（Codex / Claude / Gemini）
│   │       ├── orch_council.py              # 通用 AI Council 与人类可读纪要引擎
│   │       └── test_codex_orch.py           # 零依赖单元测试套件
│   └── ai-council/                          # [思辨 Skill] 科研/架构/重大决策/疑难会诊按需加载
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
