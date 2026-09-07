---
name: white-harness-engineering
version: 2.3.0
description: AI 研发全流程工程管控框架。触发：写/审 SPEC、代码审查、写测试、修 Bug、重构、部署、项目初始化，或需强制 AI 开发遵循先思考再编码、简洁优先、精准修改、目标驱动验证。v2.3.0 在保留 Executable Graph、TaskState、Evidence Gate、Clean-context Reviewer、Policy YAML 和项目记忆的基础上，自动使用 OpenCodeReview 执行 normal/feature/high-risk 代码审查。
agent_created: true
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

## Required v2 Runtime Rules

1. Use `scripts/harness_runtime.py route` to choose `trivial`, `normal`, `feature`, or `high-risk` graph when task risk is not obvious.
2. For feature and high-risk work, create feature memory before implementation:

```bash
python scripts/harness_runtime.py init --task-id <TASK_ID> --goal "<GOAL>" --workflow feature
```

3. Treat `state.json` as the machine handoff object. Do not use chat history as the state source.
4. Treat `TECH_SPEC.md` and `subtasks.json` as cross-session memory.
5. Run gates through executable scripts and keep their JSON evidence.
6. Enforce `No Evidence, No Pass`.
7. Reviewer must run in clean context and may only read spec, diff, tests, evidence, rules, policies, and relevant code.
8. Side effects covered by `rules/policies.yaml` require approval records before execution.
9. At every `normal`, `feature`, or `high-risk` review node, automatically run `scripts/run-code-review/run_code_review.py` before the Reviewer. Do not wait for the user to name OpenCodeReview again.
10. OpenCodeReview is read-only. Never use delegate mode or auto-fix from the Reviewer context. Developer/Fixer owns all code changes.
11. Pass the normalized `review-evidence.json` to `check-review-pass`; OCR process exit `0` alone is never review approval.

## Core Files

```text
config/harness.yaml                 Runtime configuration
config/router.yaml                  Dynamic routing policy
config/gates.yaml                   Gate registry and rollback mapping
config/review-engines.yaml          Automatic review-engine selection and OCR policy
runtime/graphs/*.yaml               Executable graphs
runtime/schema/task_state.schema.json
runtime/schema/review_evidence.schema.json
runtime/review_engine.py             OpenCodeReview adapter and evidence normalization
rules/policies.yaml                 Machine-readable policy source
scripts/harness_runtime.py          Runtime CLI
scripts/run-code-review/             Automatic OpenCodeReview runner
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
| Review code | Automatically run `scripts/run-code-review/run_code_review.py`, then use `agents/code-reviewer/` and `scripts/check-review-pass/check_review_pass.py` with the generated engine evidence |
| Write or validate tests | `skills/write-test/SKILL.md`, `scripts/check-test-coverage/check_test_coverage.py` |
| Maintain project memory | `agents/project-recorder/`, `.harness/features/<TASK_ID>/`, `assets/project-wiki/` |
| Git 拉取后影响面/拓扑（git-impact-topology） | `workflows/git-impact-topology.md`（一键 detect→radius→flows→visualize）；独立 skill `white-git-topology` 亦可单独调用 |
| 路由到独立 skill white-git-topology | 调用 `white-git-topology` skill（Git 影响拓扑分析，基于 code-review-graph MCP） |

## Verification

Before release or handoff, run:

```bash
python scripts/self-check.py
```

For machines using automatic code review, also run the local preflight once:

```bash
python scripts/run-code-review/run_code_review.py --preflight
```

## Version Management

Keep these synchronized:

- `SKILL.md` frontmatter `version`
- `config/harness.yaml` `harness.version`
- newest `CHANGELOG.md` entry
