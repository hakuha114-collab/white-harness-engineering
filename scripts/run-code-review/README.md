# Automatic Code Review Runner

For an ordinary code review, leave off `--security-review-requested`. The runner selects the built-in independent reviewer. Its `external_review: skipped` result only records engine selection. Complete the read-only business review in the review node and report any incidental security concerns as advice.

Use the external runner example below only when the user explicitly requests a security review and the configured provider has transmission approval. Security implementation takes a separate explicit request. Preflight checks the local executable version.

```bash
python scripts/run-code-review/run_code_review.py --preflight

python scripts/run-code-review/run_code_review.py \
  --repo . \
  --task-id FEAT-001 \
  --workflow feature \
  --security-review-requested \
  --from main \
  --to feature-branch \
  --spec .harness/features/FEAT-001/TECH_SPEC.md \
  --evidence style=.harness/features/FEAT-001/evidence/style.json \
  --evidence security=.harness/features/FEAT-001/evidence/security.json \
  --evidence test=.harness/features/FEAT-001/evidence/tests.json
```

The runner invokes OpenCodeReview in a separate process, removes model thinking and credential patterns from persisted output, creates a frozen input manifest plus bounded clean-context background, and writes normalized evidence under `.harness/features/<TASK_ID>/evidence/review/`. Custom output directories must remain below the repository's `.harness/` directory.

`trivial` workflows retain the built-in reviewer. For a requested external review, missing required SPEC/style/security/test evidence returns `FAIL` without transmitting code. Normal and feature workflows fall back with `WARN` when OCR cannot complete. High-risk workflows return `BLOCK`. Missing external-transmission approval always returns `BLOCK`.
