# Dual-AI Engineering Governance & Orchestration Protocol

本项目采用 **双 AI 工程级主从协同（Master-Worker + Automated Review Loop）** 模式进行开发与迭代，使用全局编排工具 `codex-orch` 驱动本机 Codex CLI。

## 1. 角色与权限划分

| 角色 | 执行主体 | 核心职责 | 权限边界 |
| :--- | :--- | :--- | :--- |
| **Master Controller / Architect / Reviewer** | Antigravity (主控 AI) | 架构设计、接口契约冻结、拆解 Ticket、派发编码任务、执行编译/测试/静态检查门禁、逐行审查 `git diff`、决策放行或打回返工、维护主干分支 | 拥有仓库全生命周期决策权；不绕过 Codex 直接堆砌业务实现代码 |
| **Implementation Engineer** | Local `codex` CLI | 严格按照 Ticket Spec 在指定目录编写实现代码与测试，根据 Review Findings 迭代修复 | 在 `--sandbox workspace-write` 约束下执行，禁止泄露或提交任何本机凭据 |

## 2. 迭代闭环工作流（Ticket Lifecycle）

1. **Spec & Branch**：主控通过 `codex-orch new-task --ticket <ID> --title "<slug>" --milestone <M#>` 在 `docs/tasks/` 生成独立任务工作记录单，锁定验收标准并创建特性分支（如 `feat/t1-...`）。
2. **Dispatch to Codex**：主控通过 `codex-orch run --ticket <ID> --prompt-file <spec.md>` 启动本机 `codex exec --json`。
3. **Artifact Capture**：编排器自动将 JSONL 事件流、`thread_id`、Token 消耗、耗时、超时标记与退出码落盘到 `.agent_runs/<TICKET>/run_<NN>/summary.json`（不入 Git）；随时可用 `codex-orch report` 汇总成本报表。
4. **Automated Quality Gates**：主控执行本项目的自动化门禁（单元测试、静态检查、编译构建）。
5. **Independent Diff Review**：主控以只读审阅视角逐行检查 `git diff`（契约一致性、安全性、边界容错、测试质量）。
6. **Approve or Resume-Fix Loop**：
   * 存在 Blocker / Major 缺陷：记录到 `docs/tasks/<TICKET>-*.md`，通过 `codex-orch resume --ticket <ID> --thread-id <TID> --prompt-file <review.md>` 原上下文精准打回修复（单 Ticket 最多 3 轮）。
   * 全部通过：在任务单记录 `APPROVED` 与 `codex-orch report --ticket <ID>` 快照，在分支提交并 `--no-ff` 合并回主干，更新 `docs/BACKLOG.md` 与 `docs/REVIEW_LOG.md` 索引。

## 3. 安全红线（Zero-Trust Guardrails）

* 严禁将任何真实 OAuth Token、API Key、私钥或敏感个人信息写入仓库、测试夹具或运行日志。
* 单元测试必须使用构造的 Mock/Fixture，严禁依赖本机真实账号登录态才能通过 CI。
