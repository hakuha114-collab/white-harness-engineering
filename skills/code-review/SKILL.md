<!-- 子资源：由主 SKILL.md 路由引用，不独立注册为技能 -->

# Skill: 代码审查

## 元信息

```yaml
name: code-review
version: 2.3.0
description: 全维度校验代码规范、逻辑漏洞、性能隐患、安全bug，做好技术质量收口
trigger:
  - "代码审查"
  - "code review"
  - "review"
  - "PR 审查"
  - "代码检查"
inputs:
  - name: pr_url
    type: string
    required: true
    description: PR 地址或变更文件路径
  - name: spec_doc
    type: string
    required: false
    description: 关联的 SPEC 文档路径
outputs:
  - name: review_report
    type: html
    description: Review 报告（含问题清单和改进建议），按主 SKILL.md「报告输出规范」的 HTML 骨架输出
rules:
  - rules/coding-standards.md
  - rules/security-rules.md
  - rules/review-checklist.md
  - rules/prohibited-actions.md
scripts:
  - scripts/check-code-style/
  - scripts/check-security/
  - scripts/run-code-review/
  - scripts/check-review-pass/
```

## 标准执行步骤

### Step 1: 加载上下文

- 读取 PR 变更内容
- 读取关联的 SPEC 文档（如有）
- 加载 Review 检查清单：`rules/review-checklist.md`

### Step 2: 自动化检查

运行自动化脚本：

1. `scripts/check-code-style/` — 代码风格校验
2. `scripts/check-security/` — 安全合规校验

### Step 3: 自动运行 OpenCodeReview

`normal`、`feature`、`high-risk` 审查必须自动执行，不需要用户再次指定：

```bash
python scripts/run-code-review/run_code_review.py \
  --repo <PROJECT_ROOT> \
  --task-id <TASK_ID> \
  --workflow <WORKFLOW> \
  --spec <TECH_SPEC> \
  --evidence style=<STYLE_JSON> \
  --evidence security=<SECURITY_JSON> \
  --evidence test=<TEST_JSON>
```

- 分支或 PR 审查应追加 `--from <BASE> --to <HEAD>`；单提交使用 `--commit <SHA>`。
- 保存输出的 `review-evidence.json` 路径。
- `WARN` 时仅 normal/feature 可转内置净上下文 Review；high-risk 必须 BLOCK。
- OCR 只读，不使用 delegate/auto-fix，不把模型 thinking 写入证据。

### Step 4: 净上下文人工级 Review

按 `rules/review-checklist.md` 逐项审查：

| 维度 | 检查项 |
|------|--------|
| 功能正确性 | 逻辑正确、边界处理、异常处理 |
| 代码质量 | 可读性、可维护性、DRY、SOLID |
| 安全合规 | 注入风险、认证授权、数据安全 |
| 测试覆盖 | 单元测试、边界测试、异常测试 |
| 架构一致 | 分层正确、依赖方向、模块边界 |

### Step 5: 生成 Review 报告

> **按分类模板 `assets/templates/reports/review-report.html` 输出的 HTML 文件**（`.html`，自包含、浅色主题）。保留以下分区，使用 `<table>` + `.tag` 分级色标，问题清单优先用「问题 | 修改方案」两列 `.grid`：

- `<h1>` 标题 + 基本信息（PR / 审查人 / 审查时间）；
- `.banner` 结论横幅：通过 / 不通过 / 有条件通过；
- 分级色标标签：MUST（红）/ SHOULD（黄）/ NICE（蓝）；
- 问题清单：分 MUST / SHOULD / NICE 三组，每行含 文件、行号、问题描述、修改建议；
- 亮点区：值得肯定的做法。

落盘建议：`reports/review-<PR 或日期>.html`，并在对话中预览交付。

### Step 6: Evidence Gate 判定与流转

```bash
python scripts/check-review-pass/check_review_pass.py <REVIEW_REPORT> \
  --workflow <WORKFLOW> \
  --engine-evidence <REVIEW_EVIDENCE_JSON> \
  --evidence <STYLE_JSON> \
  --evidence <SECURITY_JSON> \
  --evidence <TEST_JSON> \
  --json
```

- **通过**: 无 MUST 项 → 移交测试验收 Agent
- **不通过**: 有 MUST 项 → 回退开发执行 Agent，附修改建议
- **有条件通过**: 仅有 SHOULD/NICE 项 → 标记后推进，由 PM 决策

### Step 7: 沉淀

- 共性问题归入 `assets/lesson-learned/`：按其中的落盘规范新建 `YYYY-MM-DD-问题关键词.md`（模板见该目录 README），并在经验索引表登记一行
- 好的做法归入 `assets/knowledge-base/`
