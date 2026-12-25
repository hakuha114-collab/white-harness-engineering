# Changelog

## [2.6.0] - 2026-12-25

- 八个 Codex 角色从统一策略显式生成模型和推理强度。新装、升级和重复生成均写入 ultra，调度计划显示目标值。
- 新增 Antigravity 原生角色和客户端路由。继承该客户端的模型，工作流记录对应宿主的真实模型。两端使用独立的状态文件，旧任务继续走 Codex。
- 快捷安装仅更新主配置和托管角色。保留已有独立角色、项目配置与钩子，提供预检、回滚、版本校验和 2.5.2 升级路径。
- macOS 自检解析临时目录的实际路径。Windows、macOS 的启动器均可寻找 Codex 运行环境的 Python。

## [2.5.2] - 2026-12-14

- 普通开发中的额外风险用 `record-finding` 留档。钩子只拦下涉及访问条件的未授权写入，记录分类与受影响文件（如可识别），不再自动创建审批提案或催促回复。重复发现合并，普通开发和测试继续。
- `approval-status` 单列发现记录。记录不能用于授权，已登记的提案、原有业务访问限制、写入和交付检查继续生效。
- 支持从未改动的 v2.5.1 安装和官方 ZIP 备份升级。

## [2.5.1] - 2026-12-14

- 修复 Windows 上旧钩子命令在 PowerShell 解析失败的问题。升级后在 /hooks 重新核对两个已变更的命令。
- 同一会话中，单独发送的完整安全决定支持纯文本或整行 Markdown 加粗。相同事件不会再次登记或恢复已撤销的授权。
- 风险检查通过、仅涉及已声明安全变更的高风险任务，可用本次提案决定一次性通过开发入口。保留独立风险、回退、评审、原文件及交付校验。
- 增加 approval-status、approval-request 和独立流程决定，保留已有用户钩子。支持备份并升级官方 2.5.0 安装及完整 ZIP。

## [2.5.0] - 2026-12-12

- 将安全变更授权接入开发派发、Codex 写入前检查和 Git 交付核对。覆盖 IP、域名、内外网、同源与跨域、鉴权和文件访问控制的增删改。
- 用户用提案编号同意、拒绝或撤销。授权仅覆盖相应任务、会话及补丁。拒绝一项额外限制后，其他业务工作可继续。保留原有审批及全部检查。
- Windows 和 macOS 安装器合并并备份用户钩子。支持从未修改的 2.4.0 解压安装升级。安装后需在 Codex CLI 的 `/hooks` 审阅并信任两个事件。
- 增加 OCR 原图取图误拦、合法业务操作、过期提案、重复写入、跨会话和交付前复核等回归测试。

## [2.4.0] - 2026-12-12

- Codex 主会话、子智能体与独立评审统一使用 GPT-6.3 Astra。补齐项目记录角色，五张流程图共用一份模型策略。
- 提供 Windows 和 macOS 配置迁移、差异检查、备份与恢复。区分模型配置、目录可见性与实际运行证据。
- 修复 feature、high-risk 并行检查提前结束及回退超限后的审批循环。并行分支分别回执，拒绝过期批次，按原回退目标恢复。
- 新增 `advance`，校验宿主上报的模型、门禁结果和审批记录。原 `set-node` 仅更新当前节点状态，不再用于跨节点跳转。

## [2.3.2] - 2026-12-01

- 将安全相关代码和生效配置的修改列为必须事先获得真人明确同意的操作。批准仅覆盖已确认的改动，变更范围后须重新确认。

## [2.3.1] - 2026-12-01

- 区分生产防护确认、安全专项审查和安全功能开发。普通业务任务只提示范围外的风险；审查和实现分别以用户明确要求为准。
- 收录 OCR 原图误拦案例，更新审查、门禁和交付规则，保留业务回归和外部操作授权。
- 提供 WorkBuddy 原生版本声明，并在自检中核对两个客户端使用的版本。

## [2.3.0] - 2026-09-07

### Added
- Added automatic Alibaba OpenCodeReview execution for `normal`, `feature`, and `high-risk` graphs while retaining the existing White Harness reviewer as the final clean-context decision layer.
- Added `config/review-engines.yaml`, `runtime/review_engine.py`, the `run-code-review` CLI, and a normalized review-evidence schema with source binding, artifact hashes, coverage reconciliation, budget fields, attempts, and audit metadata.
- Added TaskState `review_runs` history and graph trace events for every completed, partial, failed, or unavailable external review.

### Changed
- Review gates now enforce `No Evidence, No Pass` against OpenCodeReview evidence, including manifest recognition, full coverage, version checks, clean context, input binding, and finding severity.
- Review graphs now place deterministic gates before OpenCodeReview, use an explicit fan-in barrier, and route incomplete reviews to fallback or human approval according to risk.
- Reviewer policy explicitly forbids inherited Developer reasoning/chat history and keeps OpenCodeReview in standalone read-only mode with delegation and auto-fix disabled.
- Machine policy now classifies external code transmission, PR comments, and reviewer code modification as approval-controlled side effects.

### Compatibility
- Existing Rule / Skill / Agent / Workflow / Script / MCP / Asset behavior is retained. `trivial` reviews remain built-in; `normal` and `feature` can fall back with `WARN`; `high-risk` review-engine failures `BLOCK`.
- OpenCodeReview requires separately configured model-provider credentials. Preflight validates installation and version only.

## [2.2.1] - 2026-09-03

### Fixed
- 修正 2.2.0 漏落：SKILL.md 实际未写入 `git-impact-topology` Intent Routing 触发项（仅 harness.yaml / CHANGELOG 升到 2.2.0），导致已发布的 2.2.0 无法真正路由 git 影响拓扑。本次补齐该行。

### Added
- Intent Routing 新增 `white-git-topology` 交叉引用项：white-harness 上下文可路由到独立 skill `white-git-topology` 做 Git 拉取后影响面/拓扑分析（基于 code-review-graph MCP）。
- 版本三处同步 2.2.0 → 2.2.1。

## [2.2.0] - 2026-09-03

### Added
- 新增独立工作流 `workflows/git-impact-topology.md`：Git 拉取后一键串联「变更检测（`detect_changes_tool`）→ 影响半径（`get_impact_radius_tool`）→ 受影响流程（`get_affected_flows_tool`）→ 拓扑图（`visualize`）」，产出影响面摘要 + D3 力导向拓扑图 + 高危点清单，并明确红线（本 workflow 不执行任何 git 命令，pull 由用户在其环境完成）
- SKILL.md Intent Routing 新增 `git-impact-topology` 触发项（用户说"Git 影响拓扑 / git-impact-topology"即路由到该 workflow）；Core Files 与 `description` 同步补充触发词
- 版本三处同步 2.1.0 → 2.2.0（Git 拉取后影响面/拓扑一键能力，复用已接入的 code-review-graph MCP 图谱）

## [2.1.0] - 2026-08-19

### Added
- 新增可选审查图谱契约 `mcp/code-review-graph.md`：接入 code-review-graph（[@tirth8205/code-review-graph](https://github.com/tirth8205/code-review-graph)，Python 包 v2.3.3），含能力清单（实测 30 个 MCP 工具）、双端接入（WorkBuddy `~/.workbuddy/mcp.json` 6 个按项目根 `cwd` 区分的实例 / Codex `config.toml` 镜像）、Preflight 检测、与 CodeGraph 的选型路由表
- `mcp/codegraph.md` 顶部新增「与 code-review-graph 的分工（一文读懂选哪个）」：输入是符号 → CodeGraph，输入是 diff/PR → code-review-graph
- `agents/code-reviewer/AGENT.md` 的「Required Evidence」补 `get_review_context_tool` / `get_impact_radius_tool` / `get_affected_flows_tool` 审查上下文证据（Preflight 检测后使用），并标注选型路由
- `agents/risk-controller/AGENT.md` 的「Code intelligence」补 code-review-graph 的 `get_impact_radius_tool` 作为 diff/PR 级波及半径补充，标注选型路由
- SKILL.md Core Files 增加 `mcp/codegraph.md` 与 `mcp/code-review-graph.md` 两条可选增强契约
- 版本三处同步 2.0.4 → 2.1.0（双图谱可选能力：CodeGraph 理解 / code-review-graph 审查）

## [2.0.4] - 2026-08-18

### Fixed
- `mcp/codegraph.md` 能力清单与 env 对齐 CodeGraph v1.5.0 真实工具集：移除不存在的 `codegraph_affected` / `codegraph_query`（实测 `tools/list` 仅返回 `explore,callers,callees,impact` 四个），`CODEGRAPH_MCP_TOOLS` 修正为 `explore,callers,callees,impact`（WorkBuddy `mcp.json` 与 Codex `config.toml` 同步修正）

## [2.0.3] - 2026-08-18

### Added
- `mcp/codegraph.md` 新增「使用前置检测（Preflight）」小节：Agent 调用任何 `codegraph_*` 工具前必须先探测（1）MCP 服务是否可用（2）目标项目是否已 `codegraph init`（存在 `.codegraph/`），任一不满足则显式退回 Read/Grep/Glob 并在报告标注，不靠盲目试错
- `agents/risk-controller/AGENT.md` 与 `agents/code-reviewer/AGENT.md` 的「when available」措辞改为先引用 Preflight 检测再使用
- 修正 `mcp/codegraph.md` WorkBuddy 配置示例：MCP 服务实际为隐藏子命令 `serve --mcp`，`args` 须为 `["serve","--mcp"]`（此前 `args: []` 会导致 MCP 起不来）
- 版本三处同步 2.0.2 → 2.0.3（CodeGraph 接入健壮性增强）

## [2.0.2] - 2026-08-18

### Added

- 新增可选代码智能契约 `mcp/codegraph.md`：接入本地代码知识图谱 CodeGraph（[@colbymchenry/codegraph](https://www.npmjs.com/package/@colbymchenry/codegraph)），含能力清单、MCP 工具启用（`CODEGRAPH_MCP_TOOLS`）、双端接入（Codex `codegraph install` 自动 / WorkBuddy 手动 `~/.workbuddy/mcp.json`）、隐私与依赖、与门禁的对应关系
- Risk Gate 文档 `agents/risk-controller/AGENT.md` 增加证据指引：优先用 `codegraph impact` 取影响面、`codegraph affected` 取必跑测试
- Review Pass 文档 `agents/code-reviewer/AGENT.md` 增加证据指引：优先用 `codegraph callers` / `codegraph callees` 验证调用链一致性
- 版本三处同步 2.0.1 → 2.0.2（可选能力新增）

## [2.0.1] - 2026-08-14

### Changed

- README 全面中文化：保留 1.x 整体介绍（项目定位/核心理念/Vibe vs Harness 对比/七大组件/八大 Agent/设计原则/文档分工），合并 v2.0 变更说明（Runtime/TaskState/Evidence Gate/动态路由/人工审批策略），目录树补齐英文版遗漏的 `skills/`、`mcp/` 与全部 8 个 Agent
- 版本三处同步 2.0.0 → 2.0.1（文档修订号）

## [2.0.0] - 2026-08-14

### Added

- Executable Harness Runtime in `runtime/` with graph loading, dynamic routing, TaskState helpers, policy helpers, trace/replay, and evidence-based gates.
- Machine-readable graph definitions for `trivial`, `normal`, `feature`, and `high-risk` workflows, including rollback, checkpoint/resume, and feature fan-out/fan-in.
- Unified `TaskState` schema at `runtime/schema/task_state.schema.json`.
- Feature memory layout and templates for `TECH_SPEC.md`, `subtasks.json`, `state.json`, evidence, reports, checkpoints, and timeline.
- `rules/policies.yaml` as the machine-readable policy source, including side-effect approval policy.
- Real executable gate wrappers for spec, design, risk, code style, security, review pass, test coverage, and knowledge stale checks.
- Repository Map L1/L2/L3 structure under `assets/project-wiki/` plus stale detector.
- Runtime docs, migration docs, release notes, unit tests, fixtures, and `scripts/self-check.py`.

### Changed

- Upgraded `config/harness.yaml` from a human explanation file to machine-readable JSON-compatible YAML.
- Updated `README.md` and `SKILL.md` for v2.0.0 Runtime usage.
- Updated PM Dispatcher, Risk Controller, Code Reviewer, and Project Recorder agent docs for runtime responsibilities.
- Reviewer policy now explicitly forbids inheriting Developer reasoning or chat history.

### Compatibility

- Existing Rule / Skill / Agent / Workflow / Script / MCP / Asset layout remains intact.
- Existing Markdown workflows remain human guidance; executable routing is now in `runtime/graphs/*.yaml`.

本文件记录 white-harness-engineering 的版本演进，遵循「全程追溯」原则。

## [1.2.2] - 2026-08-06

### 优化（减法审计落地，对照《模型越来越强，harness 该留下什么？》）

- rules 去重：`prohibited-actions.md` 改为分级索引，具体红线以 `security-rules.md` / `coding-standards.md` 为 SSOT，消除逐条双写漂移（A1/A2）
- 沉降工具层：`security-rules.md` / `coding-standards.md` 顶部明确「以 `scripts/check-security` / `check-code-style` 为准，违反即拦截」，指令层不再重复列清单（D1/D2）
- 穷举禁令改判据：命名法改为引用语言官方 style guide；函数/类/文件尺寸、依赖、结构复杂度改为可读性/单一职责判据；保留「禁止直推 main」与 commit 意图判据（B3/B5/B6/F1）
- 删 L0 公开知识：基础安全常识（HTTPS/密码加密/参数化查询）与命名风格法收敛为判据，不再逐条复述（F2）
- 示例→接口：review-checklist 安全/性能项改为判据+引用 SSOT；project-recorder 记录 schema 由完整样例改为字段枚举；ARCHITECTURE 的 yaml 示例标注为「参考性」（C1/C2/C3）
- 删冗余安全条目：容器/网络/最小权限/RBAC/Session 等平台默认或 L0 常识收敛为判据（E1-E4）
- README 版本标注补同步（V1，此前漏改）

## [1.2.1] - 2026-08-04

### 优化

- 精简 `SKILL.md` 的 `description`（281 字 → 150 字，降约 47%），触发词前置并补充「何时不触发」边界，提升 Codex 等兼容客户端的隐式匹配准确率与渐进式披露（progressive disclosure）效率
- README 顶部补版本徽章（version / license / clients）与版本三处同步说明，并打 `v1.2.0` 标签，使版本号在 GitHub Tags/Releases 可见
- README「使用方式」由 CodeBuddy 改为 Codex + WorkBuddy 双客户端安装与触发（Codex 走 `~/.agents/skills/` 或 `npx skills add`）

## [1.2.0] - 2026-08-03

### 新增

- 10 类报告的分类 HTML 模板（`assets/templates/reports/`）：代码审查 / 覆盖率 / 测试验证结果 / Bug 修复 / 重构 / 部署 / 项目初始化 / 风控 / 测试验收 / 代码库分析（repomix），全部基于统一骨架、预置分区结构
- 主 SKILL.md 报告规范增加「报告类型 → 模板文件」映射表；各子 Skill 的报告步骤改为直接引用对应分类模板
- 版本管理机制：SKILL.md frontmatter 增加 `version` 字段，与 `config/harness.yaml`、`CHANGELOG.md` 三处强制同步；新增「版本管理（维护者约定）」章节（SemVer 规则）

## [1.1.0] - 2026-08-03

### 修复（一致性缺陷）

- 补齐流水线引用但缺失的门禁：`scripts/check-design/` 与 `scripts/check-risk/`（校验项表 + 伪代码 + 判定标准）
- Karpathy 四原则三处副本 SSOT 化：`skills/karpathy-guidelines/SKILL.md` 为唯一事实源，`rules/` 版改为红线清单，`assets/knowledge-base/principles/` 版改为索引指针
- 修正 `pm-dispatcher` 路由表与主 SKILL.md 的矛盾：修 Bug → bug-fix-pipeline（code-developer + fix-bug skill）；重构默认走轻量 refactor 路径，仅架构级重构升级为 full-dev-pipeline
- USAGE.md 移除过时的 `F:\code\...` 硬编码路径，改为用户级技能自动触发为第一使用方式

### 优化

- HTML 报告骨架从主 SKILL.md 抽离为 `assets/templates/report-template.html`，SKILL.md 仅保留规范要点与模板引用
- `scripts/check-spec/check_spec.py` 落地为真实可执行 Python 脚本（stdlib only，exit 0/1/2 对应 PASS/FAIL/WARN，支持 --json）
- 子 Skill 头部统一：移除非标准 `disable: true` frontmatter，改为统一注释（repomix 补齐）
- 流水线超时数字单一源化：各阶段超时统一引用 `config/harness.yaml` timeout_overrides
- `assets/lesson-learned/` 补充强制落盘规范（`YYYY-MM-DD-问题关键词.md` + 索引表），fix-bug / code-review 沉淀步骤同步具体化
- SPEC.md 非功能量化指标标注生效阶段；README 补充「七大组件 vs 八大 Agent」说明；USAGE.md「效查清单」勘误为「效果检查清单」

## [1.0.0] - 2026-04

- 首次发布：Rule / Skill / Agent / Workflow / Scripts / MCP / Assets 七大组件与八分级 Agent 体系
