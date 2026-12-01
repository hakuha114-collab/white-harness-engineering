# White Harness 2.0 Runtime

White Harness 2.0 upgrades the repository from a prompt-and-document framework to an executable runtime:

- Executable Graph: `runtime/graphs/*.yaml` defines Node, Edge, State, and Policy flow.
- TaskState: `runtime/schema/task_state.schema.json` defines the durable handoff object.
- Feature Memory: `.harness/features/<TASK_ID>/TECH_SPEC.md`, `state.json`, `subtasks.json`, `timeline.ndjson`.
- Evidence Gate: all gate scripts emit one JSON result schema and enforce `No Evidence, No Pass`.
- Clean Review: reviewer input is limited to spec, diff, tests, evidence, rules, and policies.
- Review engine selection: ordinary code reviews use the built-in reviewer. Explicit security reviews may use OpenCodeReview when the user permits the engine, the workflow selects it, and provider transfer permissions apply.
- Trace/Replay: `timeline.ndjson` is append-only and replayable by `scripts/harness_runtime.py replay`.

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
