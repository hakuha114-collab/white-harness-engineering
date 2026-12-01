# 安全合规校验脚本

## 校验说明

专项检查只在用户明确要求安全审查后运行。先确认实际业务、生产已有防护和本次范围，再执行 `python scripts/check-security/check_security.py <范围内的文件或目录> --security-review-requested --json`。普通开发省略此步骤；未传授权参数时，脚本返回 `WARN`，记录 `review_performed=false`、检查文件数为 0。

内置检查在文本中查找疑似硬编码凭据，在代码文件中查找动态执行模式。以下是专项审查可按需选用的其他工具及核查事项，各项的适用性须以实际业务和生产配置为准。

## 校验工具

| 工具 | 用途 | 扫描范围 |
|------|------|---------|
| SAST | 静态代码安全扫描 | 源代码 |
| 依赖扫描 | 第三方依赖漏洞扫描 | package.json / requirements.txt |
| 密钥扫描 | 硬编码密钥检测 | 全部文件 |
| 敏感信息扫描 | 日志中敏感信息检测 | 全部文件 |

## 专项审查可核对的高风险事项

| # | 检查项 | 检测方式 |
|---|--------|---------|
| 1 | 硬编码密钥/密码/Token | 正则匹配 + entropy 检测 |
| 2 | 日志中打印敏感信息 | 模式匹配 |
| 3 | 使用 eval/exec 执行动态代码 | AST 分析 |
| 4 | SQL 语句拼接 | AST 分析 |
| 5 | 未参数化的数据库查询 | AST 分析 |
| 6 | 用户输入未校验 | 数据流分析 |

## 需结合生产环境评估的事项

| # | 检查项 | 检测方式 |
|---|--------|---------|
| 1 | HTTP 通信（应使用 HTTPS） | URL 模式匹配 |
| 2 | 未认证的 API 接口 | 注解/装饰器分析 |
| 3 | 密码明文存储 | 数据流分析 |
| 4 | 缺少 CORS 配置 | 配置文件检查 |
| 5 | 文件上传未校验 | 代码模式匹配 |

## 依赖安全扫描

```bash
# Node.js
npm audit --json > security-report.json

# Python
safety check --json > security-report.json
pip-audit --format json > security-report.json

# Java
mvn org.owasp:dependency-check:check

# Go
nancy sleuth < go.sum
```

## 密钥扫描

```bash
# 使用 detect-secrets 或 trufflehog
detect-secrets scan --all-files --json > secrets-report.json
trufflehog filesystem ./src --json > secrets-report.json
```

## 判定标准

| 结果 | 条件 | 后续动作 |
|------|------|---------|
| WARN | 未请求专项审查 | 标记未执行，继续普通业务验证 |
| PASS | 本次内置检查未发现匹配项 | 记录已检查范围 |
| FAIL | 命中动态执行模式 | 交付发现，说明上下文和业务影响 |
| BLOCK | 命中疑似硬编码凭据 | 停止受影响操作，报告发现并保护凭据 |

需要修改安全代码时，须由用户明确要求具体改动。
