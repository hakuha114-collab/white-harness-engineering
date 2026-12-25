---
name: white-harness-engineering
description: AI 研发全流程工程管控框架。触发：写/审 SPEC、代码审查、写测试、修 Bug、重构、部署、项目初始化，或需强制 AI 开发遵循先思考再编码、简洁优先、精准修改、目标驱动验证。支持分级工作流和代码评审；安全审查按用户要求启动，安全相关代码或配置在真人批准具体改动后才可修改。
metadata:
  version: "2.6.0"
  agent_created: "true"
---

# White Harness Engineering

White Harness Engineering 是面向 AI 软件研发的管控技能。v2.0.0 的核心定位是：

```text
Skill-driven + Graph-orchestrated + State-persistent + Evidence-gated Agent Runtime
```

## When To Use

Use this skill for:

- SPEC / requirements analysis.
- Solution design.
- Risk review.
- Code implementation.
- Code review.
- Test and coverage validation.
- Bug fix, refactor, deploy, project setup.
- Any task that needs durable state, graph rollback, evidence gates, or clean-context review.

Do not use it for casual Q&A that does not touch software delivery or project management.

## 业务安全工作的授权范围

- 普通开发、修复或评审中顺带发现的风险，主会话用 `record-finding` 记录文件、原因和影响。钩子已记录的无需重复登记。保留原访问条件，跳过相关写入，拆出独立改动继续开发和测试。不要暂停询问、重试被拦写入、升级风险流程或发起审批。交付时一次汇总未处理项，如实标明未完成的需求。仅凭发现不得新增业务限制、专项扫描、阻断项或自动修复。
- 用户明确要求安全审查时，才在约定范围运行只读校验并交付发现。仅要求审查的任务到报告为止。首次写入任何安全相关代码或改变安全行为的配置前，必须核对真人对本次具体改动的明确同意。新增、调整、关闭和删除均适用。改动范围或生效行为变化时，先重新确认；已批准的相同范围无需重复询问。审查授权和修改授权分别核对。普通的“审代码”“修复问题”“准备上线”或审查器输出均不扩展授权范围。
- 保留现有防护和功能回归。已有系统和工具的操作权限、凭据保密、生产变更审批照常执行。将任务的授权范围传给设计、实现、评审和测试角色。具体判定见 [安全规则](rules/security-rules.md) 和 [生产取图案例](assets/lesson-learned/2026-11-30-生产取图与安全审查范围.md)。

用户确实要改变业务访问条件时，才按[运行指南](docs/runtime.md)逐项登记提案。主会话先说明真实调用方、受影响的合法请求、原行为和新行为，再由用户单独回复带编号的决定。禁止让智能体模拟审批事件、代填状态或绕过被拒绝的写入。拒绝一项额外限制后，保持原行为并继续其余业务工作。

同一任务、会话及原始补丁只需一次明确的编号决定。用户回复后，先用 `approval-status <state>` 查看记录。只有安全变更需要审批且风险检查通过时，直接推进 `human_approval`，不要另发流程提案。若缺少回执，先排查钩子启动和信任状态，不能从聊天记录补写。独立风险、回退或评审例外用 `approval-request` 登记当前节点，由真人单独决定。

## Host selection

Use the current client. For Antigravity, add `--client antigravity` to `route`, `init` and `next`.
Use the path returned by `init` (`state.antigravity.json`). Use the `antigravity` plan, native `white-<role>` names, and inherit the active host model.
Supply its actual identifier for agent nodes at `advance`. Do not guess a missing model, use a
Codex model as a substitute, activate Codex hooks, or bypass an approval. Keep review read-only
and in an independent context. Other clients can use the documented workflows within their capabilities.

## Codex dispatch

On Codex only, use the Codex policy from `config/harness.yaml` → `harness.agents.codex_model` for the main session, every role, nested dispatch, retry, resumption and review. Read the `codex` plan from `route` or `init`. Use its native role name, model and `model_reasoning_effort` when spawning. Generated profiles carry both defaults. If native roles are unavailable, supply the corresponding `agents/<id>/AGENT.md` instructions and the same explicit model. Start a fresh independent reviewer without the developer's chat. Report a host model conflict or unavailable model and stop the affected dispatch. Never silently substitute another model or present the plan as proof of execution.

For tracked tasks, use `advance` from [the runtime guide](docs/runtime.md) to record each result. Report the effective model from the host for agent nodes. If unknown, report that verification is pending. Never copy the requested model as evidence. Use one current batch ID per parallel group. Do not skip a pending gate or infer approval.

## Required v2 Runtime Rules

1. Use `scripts/harness_runtime.py route` to choose `trivial`, `normal`, `feature`, or `high-risk` graph when task risk is not obvious.
2. Before any edits, including trivial and normal work, run `init` from the project root in the primary session. Use the routed workflow. Check local hook availability without enabling or trusting hooks. A missing required receipt blocks that operation. For a planned access-control change, pass `--side-effect modify_security_code` to both route and init, then register the proposed patch with `security-request` before dispatching implementation.

```bash
python scripts/harness_runtime.py init --task-id <TASK_ID> --goal "<GOAL>" --workflow feature
```

3. Treat `state.json` as the machine handoff object. Do not use chat history as the state source.
4. Treat `TECH_SPEC.md` and `subtasks.json` as cross-session memory.
5. Run gates through executable scripts and keep their JSON evidence.
6. Enforce `No Evidence, No Pass`.
7. Reviewer must run in clean context and may only read spec, diff, tests, evidence, rules, policies, and relevant code.
8. Side effects covered by `rules/policies.yaml` require approval records before execution.
9. Use the built-in independent reviewer for ordinary code reviews. The review runner selects an external engine only within an explicitly requested security review. Respect engine skips and existing transmission approvals.
10. Keep reviews read-only. A finding does not authorize implementation, including automatic fixes or delegation to a fixer.
11. Record the independent review. When an external engine runs, also pass its normalized evidence to the review gate. Engine selection or process exit alone does not complete a review.

## Core Files

```text
config/harness.yaml                 Runtime configuration
config/router.yaml                  Dynamic routing policy
config/gates.yaml                   Gate registry and rollback mapping
config/review-engines.yaml          Review-engine selection by authorized scope
runtime/graphs/*.yaml               Executable graphs
runtime/schema/task_state.schema.json
runtime/schema/review_evidence.schema.json
runtime/review_engine.py             OpenCodeReview adapter and evidence normalization
rules/policies.yaml                 Machine-readable policy source
scripts/harness_runtime.py          Runtime CLI
scripts/run-code-review/             Scope-aware code review runner
scripts/check-*/                    Evidence gate scripts
assets/templates/feature-memory/    TECH_SPEC, subtasks, state templates
assets/project-wiki/                L1/L2/L3 repository map
mcp/codegraph.md                  CodeGraph 代码图对接（可选增强：影响面/调用链）
mcp/code-review-graph.md          code-review-graph 审查图谱对接（可选增强：diff/PR 审查上下文）
workflows/git-impact-topology.md  Git 拉取后影响面/拓扑一键工作流（detect→radius→flows→visualize）
```

## Gate Contract

| Status | Exit | Meaning |
| --- | ---: | --- |
| PASS | 0 | Passed with durable evidence. |
| FAIL | 1 | Roll back and fix. |
| WARN | 2 | Continue only when policy allows. |
| BLOCK | 3 | Stop for human approval. |

## Intent Routing

| User intent | Use |
| --- | --- |
| Write SPEC / requirements | `skills/create-spec/SKILL.md`, `scripts/check-spec/check_spec.py` |
| Design feature | `agents/solution-designer/`, `scripts/check-design/check_design.py` |
| Risk / approval / side effect | `agents/risk-controller/`, `rules/policies.yaml`, `scripts/check-risk/check_risk.py` |
| Implement code | `agents/code-developer/`, selected runtime graph |
| Review code | Use the independent reviewer in `agents/code-reviewer/` and the review gate. Report incidental security concerns as advice. |
| Explicit security review | Read `rules/security-rules.md`, confirm the business scenario and production controls, then run checks only within scope. For a review-only task, select the read-only graph with `route --task-type security-review`. Set `--security-review-requested` on the applicable entry points and deliver the findings. |
| Write or validate tests | `skills/write-test/SKILL.md`, `scripts/check-test-coverage/check_test_coverage.py` |
| Maintain project memory | `agents/project-recorder/`, `.harness/features/<TASK_ID>/`, `assets/project-wiki/` |
| Git 拉取后影响面/拓扑（git-impact-topology） | `workflows/git-impact-topology.md`（一键 detect→radius→flows→visualize）；独立 skill `white-git-topology` 亦可单独调用 |
| 路由到独立 skill white-git-topology | 调用 `white-git-topology` skill（Git 影响拓扑分析，基于 code-review-graph MCP） |

## Verification

Before release or handoff, run:

```bash
python scripts/self-check.py
```

To check a configured external engine for an explicitly requested review, run the local preflight:

```bash
python scripts/run-code-review/run_code_review.py --preflight
```

## Version Management

Keep these synchronized:

- `SKILL.md` frontmatter `metadata.version`
- `config/harness.yaml` `harness.version`
- `skill.json` `version` for WorkBuddy
- newest `CHANGELOG.md` entry
