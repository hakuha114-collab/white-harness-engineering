# White Harness 2.0 Runtime

White Harness 2.0 upgrades the repository from a prompt-and-document framework to an executable runtime:

- Executable Graph: `runtime/graphs/*.yaml` defines Node, Edge, State, and Policy flow.
- TaskState: `runtime/schema/task_state.schema.json` defines the durable handoff object.
- Feature Memory: `.harness/features/<TASK_ID>/TECH_SPEC.md`, `state.json`, `subtasks.json`, `timeline.ndjson`.
- Evidence Gate: all gate scripts emit one JSON result schema and enforce `No Evidence, No Pass`.
- Clean Review: reviewer input is limited to spec, diff, tests, evidence, rules, and policies.
- Review engine selection: ordinary code reviews use the built-in reviewer. Explicit security reviews may use OpenCodeReview when the user permits the engine, the workflow selects it, and provider transfer permissions apply.
- Trace/Replay: `timeline.ndjson` is append-only and replayable by `scripts/harness_runtime.py replay`.

## Antigravity

从 v2.6.0 起支持 Antigravity 作为独立宿主。将发行包的清单文件放入 `~/.gemini/config/skills/white-harness-engineering/`。下例在解压后的项目根目录生成八个角色到空白暂存目录，供检查后安装到 `~/.gemini/config/agents/`。保留本地自定义文件。Python 3.11+ 仅需标准库。

```bash
python3 -B -c 'from pathlib import Path; from runtime.antigravity import native_agents; d=Path("export-agents"); d.mkdir(); [(d/(name+".md")).write_bytes(data) for name,data in native_agents().items()]'
```

每份角色使用 `model: inherit` 和 `white-<role>` 名称。用 `agy agents` 检查发现结果，用 `agy models` 查看当前账号实际可用的模型。模型档位由客户端决定。先在项目根目录运行以下命令，`WH` 是技能目录。

```bash
python3 -B "$WH/scripts/harness_runtime.py" route --client antigravity --task-type feature --risk-level normal --changed-files 8
python3 -B "$WH/scripts/harness_runtime.py" init --client antigravity --task-id EXAMPLE --goal "验证示例" --workflow feature
```

`route`、`init`、`next` 的 `--client` 默认值为 `codex`。旧任务继续使用 Codex。`advance` 读取已保存的客户端。Antigravity 第一个角色节点须传入宿主真实回报的 `--model` 标识，后续节点沿用同一标识。无法确认时先保留未验证状态。不能将 `inherit`、角色发现或命令成功当成推理证明。不同客户端使用不同任务编号。始终读取 `init` 返回的状态路径。Codex 使用 `state.json`，Antigravity 使用 `state.antigravity.json`，均位于各自的 `.harness/features/<任务编号>/` 中。不得用 `WHITE_HARNESS_STATE` 将 Codex 指向其他客户端。`security-request` 与 `approval-request` 只支持能接收 Codex 事件的任务。Codex 审批钩子不迁移到 Antigravity。需要相应回执的节点若缺少凭据，保留阻塞并继续其他独立工作。

## v2.5.2 · 记录额外风险，继续开发

日常开发中发现可能需要限制访问的情况，保留现有业务行为。主会话在任务所属项目中记录一次，继续独立改动和测试。无需用户当场决定。示例中的路径相对项目根目录，未知时可省略 `--file`。原因和影响只写简短的脱敏说明。

```bash
python "$WH/scripts/harness_runtime.py" record-finding "$STATE" --file src/images.py --reason "取图依赖内网地址" --impact "限制为公网地址可能中断已有调用"
python "$WH/scripts/harness_runtime.py" approval-status "$STATE"
```

`STATE` 指向任务的 `state.json`。`findings` 中的 `F-` 编号仅供查阅，重复记录会合并。它不会登记提案、增加副作用或充当审批决定。只在交付时汇总仍未处理的事项，不将跳过的需求计作完成。实际开发范围内的独立风险、生产操作和已计划的安全变更继续执行原有检查。

主会话的钩子识别出未授权的访问条件改动时，拒绝该次写入并记录分类。补丁会记录涉及的文件，shell 命令不推断文件名。记录不含补丁和命令正文。多个任务无法唯一归属或会话不符时仍拒绝相关写入，不向其他任务写记录。此时由主会话核对归属并补记。混合补丁拆出普通部分继续执行，保留原访问条件。

## v2.5.1 · 安全变更审批

### 一次决定的适用范围

普通高风险任务从 `risk` 以 PASS 到达 `human_approval` 时，如果唯一副作用为 `modify_security_code`，同一主会话中每份必需提案的最新有效决定可同时用于这次开发准入。决定保留原始效果、来源与补丁摘要。进入开发时记下 `workflow_use` 及对应事件中的 `decision_ids`，不创建第二份同意。写入仍须核对原始文件、实际补丁及授权有效性。范围变了就另行提案。后续撤销仍有效。

只接受单独一条带编号的完整回复，支持整行加粗。解释、引用、含附加文字的消息和单独的“同意”都不会生效。相同事件重投不会重新授权。多个补丁分别确认，不得用一次确认批准其他补丁。审批不会授权无关的提交、推送、部署、删除或审查操作。

```bash
# 查看回执，不会生成或消耗授权。使用原主会话的环境。
python3 "$CLI" approval-status "$DIR/state.json"
# 仅在开发节点的有效决定已具备时推进。失败不会消耗授权。
python3 "$CLI" advance "$DIR/state.json" --node human_approval --status PASS
```

若回执仍为 PENDING，请核对活动任务、会话、工具事件和 /hooks 的执行结果。Windows 旧版带引号的可执行路径缺少 PowerShell 调用运算符。更新后确认两个命令都以 `&` 调用已安装的 Python，指向实际技能目录，重新信任并开启新会话。不要从历史对话、日志、助手消息或测试数据重建用户决定。未登记的授权不能放行。

### 独立的流程决定

风险未通过、另有副作用、回退恢复和评审例外均保留独立检查。只有当前确实需要独立决定的节点才用下列命令。它只登记提案。不要在已经满足一次授权条件的任务上重复发起。

```bash
python3 "$CLI" approval-request "$DIR/state.json" --summary "说明独立风险或评审例外及影响"
```

在登记任务的同一主会话中单独发送 `同意流程审批 <编号>`、`拒绝流程审批 <编号>` 或 `撤销流程审批 <编号>`。同意对应 PASS，拒绝对应 FAIL。撤销使该决定失效。该提案绑定当前任务、会话、节点和证据上下文，离开节点后失效。流程决定不能授权具体安全补丁。

普通业务开发沿用现有接口契约和防护。记录 IP、下载已有权限内的图片、撰写文档或增加测试通常无需安全变更提案。若打算让下载器只接受公网地址，先说明这会不会挡住生产对象存储、局域网设备等合法来源。普通审查只报告额外风险。专项审查仍按用户授权运行，不能借审查权限写入产品。

### 从初始化到决定

1. 在两台电脑各自完成下方安装。进入 Codex CLI 的 [`/hooks`](https://developers.openai.com/codex/hooks/) 检查命令指向本机安装目录的 `scripts/security_hook.py`，分别审阅并信任 `PreToolUse` 与 `UserPromptSubmit`，再开启新会话。安装器不替用户信任钩子。
2. 每个写入任务都由主会话从项目根目录运行 `init`，包括 trivial 和 normal。使用原任务编号续跑时保留原基线。升级前的在途任务须先人工复核已有差异，再用原工作流初始化。避免在同一 Git 工作区并行修改相同文件。使用自定义状态目录时，为启动 Codex 的环境设置 `WHITE_HARNESS_STATE`，值为该任务 `state.json` 的绝对路径。
3. 已计划改变安全行为时，在 `route` 和 `init` 都声明 `--side-effect modify_security_code`。默认进入 high-risk 并执行上文的审批规则。由主会话准备独立的 Codex 原生补丁（以 `*** Begin Patch` 开头），存入任务目录。通过 `security-request` 登记提案，此命令不会执行补丁。摘要要描述前后差异，不要写入令牌、用户信息或其他秘密。
4. 主会话展示文件、实际行为变化、受影响的合法样本、回归方案和命令返回的 `request_id`。用户在同一会话单独发送下表中的决定，用返回的 12 位编号替换占位符。仅回复“同意”、同意审查或同意发布都不会批准补丁。
5. 进入 `implement` 后用 `apply_patch` 提交获批原文。开发中临时发现的额外限制按上文记录并跳过，不得改用其他写入方式规避拒绝。无钩子时先补全配置，暂缓相关安全变更。

示例在业务项目根目录执行。将 `WH` 设为本机安装包路径。普通任务省略副作用参数，按照 `route` 的结果指定工作流。

```bash
WH="$HOME/.agents/skills/white-harness-engineering"
CLI="$WH/scripts/harness_runtime.py"
python3 "$CLI" route --side-effect modify_security_code
python3 "$CLI" init --task-id IMG-01 --goal "调整取图范围" --side-effect modify_security_code
DIR=".harness/features/IMG-01"
# 先在该任务目录准备待审阅的 access.patch
python3 "$CLI" security-request "$DIR/state.json" --patch "$DIR/access.patch" --summary "原范围为 A，拟允许 B，其他调用方保持不变"
```

| 用户单独发送 | 效果 |
| --- | --- |
| `同意安全变更 <编号>` | 仅适用于本任务、本会话和这份补丁。变更原文件或扩大范围后重新提案。 |
| `拒绝安全变更 <编号>` | 从当前计划中移除这项改动，继续其他独立工作，保留审计记录和其他审批。 |
| `撤销安全变更 <编号>` | 使该授权失效。不会自动回滚用户文件。已落地的改动需复核，未解决时无法通过对应检查。 |

### 检查范围

- `advance` 在派发开发前检查已声明的授权。Git 项目在接受开发完成和交付时核对初始化以后的差异，按文件、增删方向、识别到的代码行摘要及数量匹配。原有未提交的变更计入基线。没有 Git 时，`init` 返回 `git_baseline: false`，只保留声明核验和钩子检查。
- 钩子只处理当前目录下可定位的活动任务。任务状态保存提案摘要、路径和指纹，钩子不保存完整提示词或补丁。提案文件由提案人保管，不要把本机状态和补丁提交到公开仓库。
- 写入前检查针对原生补丁及部分能直接识别的命令，无法覆盖所有工具。行级规则适用于常见的 IP、域名、内外网、跨域、同源、鉴权和文件访问条件。单独变化的多行配置值、动态生成代码、别名封装、忽略文件等可能漏识别。项目中的状态文件不具备防篡改能力。继续人工复核实际行为、授权来源和合法样本，不能把自动识别当作完整的权限隔离。

## Codex 与本机配置

主配置和八个原生角色的推理强度由 `harness.agents.codex_reasoning_effort` 控制，默认 `ultra`。模型配置项为 `config/harness.yaml` 中的 `harness.agents.codex_model`。当前值为 `gpt-6.3-astra`。角色清单 `config/agents.yaml` 已从带 Markdown 示例的文档改为可直接读取的 JSON 兼容 YAML。增减角色时同步更新角色目录、超时表、安装清单与测试。

### 两台电脑分别安装

Windows 使用 `setup-windows.cmd`，macOS 使用 `setup-macos.command`。需 Python 3.11+。新安装复制本包到 `~/.agents/skills/white-harness-engineering`。已有用户级副本会优先复用，包含 `$CODEX_HOME/skills/white-harness-engineering`。两个不同副本并存、目录存在冲突或用户做过修改时停止。需要更新已有 Git 副本时，仅允许从本仓库的干净 main 分支快进。与清单一致的 2.4.0 至 2.5.2 的已知解压安装及 2.5.0 至 2.5.2 的完整 ZIP 会自动备份后升级。其他有差异的非 Git 副本请先备份并移到技能搜索目录之外。

Windows 将 `python3` 换为 `py -3`。快捷安装只更新用户级默认值和八个托管角色，保留已有项目、其他角色、配置档、钩子、权限以及 MCP 设置。安装器发现同名文件内容不同会先停止，包括角色注释、模型和推理强度的手动改动。旧版可以先备份并移出技能与角色扫描目录，再进行全新安装。

```bash
# 预览和检查模型目录
python3 -B scripts/configure_codex.py --managed-only --catalog
# 应用托管设置
python3 -B scripts/configure_codex.py --managed-only --apply
```

`--catalog` 只读取客户端模型目录。无权限或不支持模型时请停止受影响的派发。实际运行模型以新会话回报为准。切换项目配置、启动参数或组织策略可能改变最终选择。

### 恢复本机配置

备份位于 `$CODEX_HOME/white-harness-backups`，可能包含个人设置，仅限本机保管。使用安装器输出的恢复命令并核对备份路径。恢复会检查摘要并保留之后的手动修改。技能包版本单独管理。

```bash
python3 -B scripts/configure_codex.py --restore "/path/to/models-backup"
```

### 完整迁移仅适用于明确需要改写其他配置的场景

不带 `--managed-only` 的迁移会处理用户配置档、引用的角色和指定的项目配置，重新生成托管角色并合并 `PreToolUse` 和 `UserPromptSubmit` 注册。角色中的手动修改可能被覆盖。钩子信任由本人决定。需要保留原有钩子或角色时请使用上面的快捷安装。完整迁移的预览命令如下。

```bash
python3 -B scripts/configure_codex.py --project "/path/to/project"
```

## 从并行任务恢复

`next` 只预览路由。用 `advance` 写入状态，先读取当前 `state.json`。下例从开发节点开始，环境变量 `MODEL` 必须来自本轮宿主回报的实际模型。没有回报时保留未验证状态。将 `BATCH` 设置为首次推进返回的 `fan_out.batch_id`。并行检查按原有规则运行，再用同一工作目录收取结果。

```bash
STATE=.harness/features/FEAT-001/state.json
python3 scripts/harness_runtime.py advance "$STATE" --node implement --status PASS --model "$MODEL"
# Read BATCH from fan_out.batch_id. Store each result in its own batch directory.
mkdir -p ".harness/features/FEAT-001/evidence/$BATCH"
STYLE=".harness/features/FEAT-001/evidence/$BATCH/style.json"
python3 scripts/check-code-style/check_code_style.py . --output "$STYLE" --json
# Use the actual JSON status, including WARN, FAIL or BLOCK when applicable.
python3 scripts/harness_runtime.py advance "$STATE" --node style_gate --batch-id "$BATCH" --status "$STATUS" --result "$STYLE"
```

| 节点 | 提交内容 |
| --- | --- |
| 有 `agent` 的节点 | `--model` 传宿主报告的实际模型。缺失或不符合策略时拒绝推进。 |
| 有 `gate` 或 `runner` 的节点 | `--result` 传对应程序的 JSON 文件。状态须匹配。通过的门禁还要核对原始证据。兼有角色及门禁时两项都传。 |
| 并行检查 | 以分支名作为 `--node`，同时提供 `--batch-id`。文件放到同名批次目录下。重复、旧批次和缺项不会使流程完成。 |
| 合流 | 全部回执齐备后进入 `verify_merge`。按原图推进到 `review_engine`，再单独完成独立评审。 |
| 人工审批 | 符合上述单次授权条件的开发准入使用原决定。其余真人决定须由宿主记入 `human_approvals`，`effect` 对应 `human_approval` 或 `review_approval`。APPROVED 对应 PASS，REJECTED 对应 FAIL。每条记录只用一次，独立副作用授权仍按原策略执行。 |

`feature` 和 `high-risk` 分别等待样式、范围检查和单元或覆盖率结果。未请求专项审查时仍按原检查器的 WARN 路径处理。报告分支须先交回报告，阻断终点不可通过重复 PASS 解除。超过预算进入人工审批时按 `rollback_resume` 记录恢复目标。旧版本只有 `fan_out:…` 字符串而无批次明细的任务，请从开发前的完整检查点重新运行并行验证。

`advance` 的退出码 0 表示回执已受理，请继续查看输出的下一节点。状态阻塞或回执无效时返回 3。原 `set-node` 仅用于标记当前普通步骤的运行或暂停状态，不能跳过门禁、越过审批或宣布完成。旧集成如用它跳转，请迁移到 `advance`。同机进程共享状态文件锁，状态文件是恢复依据。跨机器并发需由单一调度端汇集回执。

## Runtime CLI

```bash
python scripts/harness_runtime.py route --task-type feature --risk-level normal --changed-files 8
python scripts/harness_runtime.py init --task-id FEAT-001 --goal "Add export" --workflow feature
python scripts/harness_runtime.py next --workflow feature --node implement --status PASS
python scripts/harness_runtime.py validate-state .harness/features/FEAT-001/state.json
python scripts/harness_runtime.py replay .harness/features/FEAT-001/timeline.ndjson
```

## Gate CLI

```bash
python scripts/check-spec/check_spec.py SPEC.md --json
python scripts/check-design/check_design.py DESIGN.md --spec SPEC.md --json
python scripts/check-risk/check_risk.py RISK.md --json
python scripts/check-code-style/check_code_style.py . --json
python scripts/check-review-pass/check_review_pass.py review.md --json
python scripts/check-test-coverage/check_test_coverage.py coverage.json --json
```

Dedicated security checks require an explicit user request for a security review. Ordinary work needs no security evidence.

## Code review

For an ordinary review, prepare a clean-context review report and run the review gate on that report. The example below applies to an explicitly requested security review with an approved external engine. Honor an instruction to skip OpenCodeReview. Authorization to review does not authorize code changes.

```bash
python scripts/run-code-review/run_code_review.py --repo . --preflight
python scripts/run-code-review/run_code_review.py --repo . --task-id FEAT-001 --workflow feature --security-review-requested \
  --spec .harness/features/FEAT-001/TECH_SPEC.md \
  --evidence style=.harness/features/FEAT-001/evidence/style.json \
  --evidence security=.harness/features/FEAT-001/evidence/security.json \
  --evidence test=.harness/features/FEAT-001/evidence/tests.json
python scripts/check-review-pass/check_review_pass.py review.md --workflow feature --security-review-requested \
  --engine-evidence .harness/features/FEAT-001/evidence/review/review-evidence.json --json
```

See [OpenCodeReview Integration](./open-code-review-integration.md) for provider setup, fallback behavior, and security boundaries.

## Exit Codes

| Status | Exit | Meaning |
| --- | ---: | --- |
| PASS | 0 | Gate passed with evidence. |
| FAIL | 1 | Must fix and roll back to the mapped node. |
| WARN | 2 | May continue only when policy allows warning carry-forward. |
| BLOCK | 3 | Stop for human intervention. |
