# Automatic Code Review Runner

This command is the only supported automatic entry point for White Harness code review engines.

```bash
python scripts/run-code-review/run_code_review.py --preflight

python scripts/run-code-review/run_code_review.py \
  --repo . \
  --task-id FEAT-001 \
  --workflow feature \
  --from main \
  --to feature-branch \
  --spec .harness/features/FEAT-001/TECH_SPEC.md \
  --evidence style=.harness/features/FEAT-001/evidence/style.json \
  --evidence security=.harness/features/FEAT-001/evidence/security.json \
  --evidence test=.harness/features/FEAT-001/evidence/tests.json
```

The runner invokes OpenCodeReview in a separate process, removes model thinking and credential patterns from persisted output, creates a frozen input manifest plus bounded clean-context background, and writes normalized evidence under `.harness/features/<TASK_ID>/evidence/review/`. Custom output directories must remain below the repository's `.harness/` directory.

`trivial` workflows retain the built-in reviewer. Missing required SPEC/style/security/test evidence returns `FAIL` without transmitting code. Normal and feature workflows fall back with `WARN` when OCR cannot complete. High-risk workflows return `BLOCK`. Missing external-transmission approval always returns `BLOCK`.
