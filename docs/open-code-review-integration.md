# OpenCodeReview Integration

White Harness uses its built-in reviewer for ordinary changes. OpenCodeReview also checks security and is eligible only when the user explicitly requests a security review within an agreed scope.

## Review selection

- For ordinary reviews at any risk level, use the built-in reviewer. An observed risk may be reported as advice.
- For an explicit security review, the `normal`, `feature`, and `high-risk` workflows may select OpenCodeReview if permitted for this project and provider. An instruction to skip OpenCodeReview takes precedence. The `trivial` workflow keeps its built-in reviewer.
- OpenCodeReview runs in standalone read-only mode. Approval to review does not authorize implementing a finding.
- The White Harness evidence gate makes the final review decision.

```text
implementation -> test/style gates -> built-in clean-context review -> review gate
explicit security review with permitted external engine -> external evidence -> clean-context review -> review gate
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

For an explicitly requested security review using the approved external engine:

```powershell
python scripts/run-code-review/run_code_review.py `
  --repo . `
  --task-id FEAT-001 `
  --workflow feature --security-review-requested `
  --spec .harness/features/FEAT-001/TECH_SPEC.md `
  --evidence style=.harness/features/FEAT-001/evidence/style.json `
  --evidence security=.harness/features/FEAT-001/evidence/security.json `
  --evidence test=.harness/features/FEAT-001/evidence/tests.json
```

Supply security evidence within the requested review scope. Pass the same review flag and the resulting engine evidence to the review gate when the external engine ran.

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

For a requested security review that selects the external engine, the gate evaluates its evidence:

- Complete coverage, a recognized manifest, matching frozen input, valid artifact hashes, and no open high or critical findings are required for `PASS`.
- A partial or unavailable engine produces `WARN` in `normal` and `feature`, and requires the built-in reviewer fallback.
- A partial or unavailable engine produces `BLOCK` in `high-risk` until a human approves the exception or provider access is restored.
- High or critical findings produce `FAIL`; medium findings produce `WARN`.

## Security boundary

OpenCodeReview may transmit selected repository content to the configured model provider. `rules/policies.yaml` classifies this as `external_code_transmission`. The default integration records the user's installation request as approval for the configured provider only. Changing providers, enabling PR comments, or allowing a reviewer to modify code requires a new approval record.

Project-specific overrides may be placed in `.white-harness/review-engines.yaml`. Keep `delegate_enabled` and `auto_fix_enabled` false unless the architecture and approval policy are deliberately redesigned.
