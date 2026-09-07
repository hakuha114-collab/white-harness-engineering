# OpenCodeReview Integration

White Harness 2.3.0 uses Alibaba OpenCodeReview as an automatic review engine. It does not replace the White Harness reviewer, evidence gate, risk policy, or rollback graph.

## Automatic behavior

- `normal`, `feature`, and `high-risk` workflows automatically run OpenCodeReview before the clean-context White Harness reviewer.
- `trivial` workflows keep the built-in lightweight review and do not start the external engine.
- The user does not need to mention OpenCodeReview in each request.
- OpenCodeReview always runs in standalone, read-only mode. White Harness never passes `--delegate` or an auto-fix option.
- The final review decision comes from the White Harness evidence gate, not from the OpenCodeReview process exit code alone.

The executable graph is:

```text
implementation -> deterministic test/security/style gates
               -> OpenCodeReview (separate process)
               -> clean-context White Harness reviewer
               -> evidence-based review gate
```

## Installation

The pinned Windows packages are:

```powershell
npm install -g @alibaba-group/ocr-win32-x64@1.11.5 `
  @alibaba-group/open-code-review@1.11.5 `
  --include=optional --install-links=true
```

Verify the executable without transmitting repository content:

```powershell
python scripts/run-code-review/run_code_review.py --repo . --preflight
```

## Model provider configuration

OpenCodeReview still needs an LLM provider. Keep credentials in environment variables or the provider's secure credential mechanism; never store credentials in this repository or in evidence artifacts.

Use the OpenCodeReview configuration command appropriate for the selected provider, then verify connectivity with:

```powershell
ocr llm test
```

Preflight deliberately reports connectivity as `NOT_TESTED`; it only confirms executable discovery and the version pin.

## Run manually

Automatic workflows call the same runner below:

```powershell
python scripts/run-code-review/run_code_review.py `
  --repo . `
  --task-id FEAT-001 `
  --workflow feature `
  --spec .harness/features/FEAT-001/TECH_SPEC.md `
  --evidence style=.harness/features/FEAT-001/evidence/style.json `
  --evidence security=.harness/features/FEAT-001/evidence/security.json `
  --evidence test=.harness/features/FEAT-001/evidence/tests.json
```

The runner freezes a clean input manifest, starts OpenCodeReview in a separate process, removes model reasoning from persisted output, and writes normalized evidence to:

```text
.harness/features/<TASK_ID>/evidence/review/
  review-input.json
  ocr-result.attempt-<N>.json
  ocr-result.json
  review-evidence.json
```

It also appends a summary to `state.json.review_runs` and `timeline.ndjson`.

## Gate policy

`No Evidence, No Pass` applies to the review engine:

- Complete coverage, a recognized manifest, matching frozen input, valid artifact hashes, and no open high or critical findings are required for `PASS`.
- A partial or unavailable engine produces `WARN` in `normal` and `feature`, and requires the built-in reviewer fallback.
- A partial or unavailable engine produces `BLOCK` in `high-risk` until a human approves the exception or provider access is restored.
- High or critical findings produce `FAIL`; medium findings produce `WARN`.

## Security boundary

OpenCodeReview may transmit selected repository content to the configured model provider. `rules/policies.yaml` classifies this as `external_code_transmission`. The default integration records the user's installation request as approval for the configured provider only. Changing providers, enabling PR comments, or allowing a reviewer to modify code requires a new approval record.

Project-specific overrides may be placed in `.white-harness/review-engines.yaml`. Keep `delegate_enabled` and `auto_fix_enabled` false unless the architecture and approval policy are deliberately redesigned.
