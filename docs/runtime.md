# White Harness 2.0 Runtime

White Harness 2.0 upgrades the repository from a prompt-and-document framework to an executable runtime:

- Executable Graph: `runtime/graphs/*.yaml` defines Node, Edge, State, and Policy flow.
- TaskState: `runtime/schema/task_state.schema.json` defines the durable handoff object.
- Feature Memory: `.harness/features/<TASK_ID>/TECH_SPEC.md`, `state.json`, `subtasks.json`, `timeline.ndjson`.
- Evidence Gate: all gate scripts emit one JSON result schema and enforce `No Evidence, No Pass`.
- Clean Review: reviewer input is limited to spec, diff, tests, evidence, rules, and policies.
- Review engine selection: ordinary code reviews use the built-in reviewer. Explicit security reviews may use OpenCodeReview when the user permits the engine, the workflow selects it, and provider transfer permissions apply.
- Trace/Replay: `timeline.ndjson` is append-only and replayable by `scripts/harness_runtime.py replay`.

## v2.4 · Codex 与本机配置

模型的唯一配置项为 `config/harness.yaml` 中的 `harness.agents.codex_model`。当前值为 `gpt-6.3-astra`。角色清单 `config/agents.yaml` 已从带 Markdown 示例的文档改为可直接读取的 JSON 兼容 YAML。增减角色时同步更新角色目录、超时表、安装清单与测试。

### 两台电脑分别安装

Windows 使用 `setup-windows.cmd`，macOS 使用 `setup-macos.command`。需 Python 3.11+。新安装复制本包到 `~/.agents/skills/white-harness-engineering`。已有用户级副本会优先复用，包含 `$CODEX_HOME/skills/white-harness-engineering`。两个不同副本并存、目录存在冲突或用户做过修改时停止。需要更新已有 Git 副本时，仅允许从本仓库的干净 main 分支快进。旧的非 Git 副本如有差异，请先备份并移到技能搜索目录之外。

可单独运行以下命令。Windows 将 `python3` 换为 `py -3`。

```bash
python3 scripts/configure_codex.py --catalog
python3 scripts/configure_codex.py --apply
python3 scripts/configure_codex.py --project "/path/to/project" --apply
python3 scripts/configure_codex.py --restore "/path/to/models-backup"
```

- 缺省预览。加 `--apply` 更新 `$CODEX_HOME`（默认 `~/.codex`）的 `config.toml`、`*.config.toml`、`agents/*.toml` 和目录内引用的角色配置。为主会话、`review_model` 和 `agents.default_subagent_model` 指定同一模型。已有自定义角色保留其他字段，八个 `white_*` 角色由仓库生成。请在角色源文件中维护这些生成内容。未登记的同名文件会阻止覆盖。
- `--project` 可重复，只处理所指项目已有的 `.codex` 目录。默认不会遍历其他仓库。启动参数、项目配置、组织策略或显式指定其他模型的指令仍可能改变实际选择。无权限、模型不可用或已切换到其他模型时停止对应派发，避免静默降级。
- 写入前在 `$CODEX_HOME/white-harness-backups` 按批次备份。备份可能包含原配置中的私有数据，请仅在本机保管。使用安装器输出的完整恢复命令。恢复会校验摘要，保留迁移后产生的新修改。恢复范围为本次的 Codex TOML 文件，框架版本单独管理。
- `--catalog` 调用本机 `codex debug models`。LISTED 只表示目录包含该模型。NOT_LISTED 或 UNKNOWN 时仍按指定目标写入配置，请检查客户端和账号，在新会话用模型选择器或 `/model` 核对主线程，再用 `/subagents` 核对子线程。安装器不会发起模型推理。
- 宿主负责真正的模型调用。路由返回的 `runtime_verified: false` 表示配置计划。重试、续跑和独立评审必须遵守相同模型要求。外部 OpenCodeReview 使用独立提供商，仅在既有范围和授权内运行，不会自动继承 Codex 配置。

### 从并行任务恢复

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
| 人工审批 | 真人决定须由宿主记入 `human_approvals`，`effect` 对应 `human_approval` 或 `review_approval`。APPROVED 对应 PASS，REJECTED 对应 FAIL。每条记录只用一次，独立副作用授权仍按原策略执行。 |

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
