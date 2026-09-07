# White Harness Engineering v2.3.0

## Overview

v2.3.0 integrates Alibaba OpenCodeReview as the automatic external review engine while keeping White Harness as the control plane and final decision authority.

OpenCodeReview runs automatically for `normal`, `feature`, and `high-risk` workflows. Users do not need to request it separately after enabling White Harness. The `trivial` workflow continues to use the built-in lightweight reviewer.

## Architecture changes

- Added a pluggable ReviewEngine adapter in `runtime/review_engine.py`.
- Added machine-readable engine selection and fallback policy in `config/review-engines.yaml`.
- Added `scripts/run-code-review/run_code_review.py` as the single automatic execution entry point.
- Added `white-harness.review-evidence/v1` for normalized findings, coverage, source identity, artifact hashes, execution attempts, budgets, and audit metadata.
- Added `TaskState.review_runs` and trace events for completed, partial, failed, skipped, and unavailable reviews.
- Updated `normal`, `feature`, and `high-risk` graphs with deterministic gates, fan-in, OpenCodeReview, clean-context review, and human-approval routing.

## Review guarantees

- OpenCodeReview runs in a separate, read-only process.
- Developer chat history and reasoning are never supplied to the reviewer.
- Delegate mode and automatic fixes are disabled.
- Required SPEC, style, security, and test evidence must exist before code transmission.
- The review source is frozen before execution and checked again afterward.
- Model reasoning and credential-shaped values are removed from persisted evidence.
- A process exit code alone can never approve a review: `No Evidence, No Pass` remains mandatory.

## Fallback behavior

| Workflow | OpenCodeReview unavailable or incomplete |
| --- | --- |
| `trivial` | Use the built-in lightweight reviewer; OCR is not started. |
| `normal` | Return `WARN` and run the built-in clean-context reviewer. |
| `feature` | Return `WARN` and run the built-in clean-context reviewer. |
| `high-risk` | Return `BLOCK` and require approval or restored provider access. |

Missing required upstream evidence returns `FAIL`. Missing external-code-transmission approval returns `BLOCK` for every workflow.

## Installation and configuration

The integration is pinned to OpenCodeReview `1.11.5`. It supports project-level incremental overrides through `.white-harness/review-engines.yaml`.

OpenCodeReview still requires an independently configured LLM endpoint, model, and credential. Keep credentials outside the repository, preferably in environment variables. Verify with:

```powershell
ocr llm test
python scripts/run-code-review/run_code_review.py --repo . --preflight
```

See `docs/open-code-review-integration.md` for the complete setup and security boundary.

## Compatibility

The existing Rule / Skill / Agent / Workflow / Script / MCP / Asset structure remains intact. PM Dispatcher, Risk Controller, Project Recorder, dynamic workflow routing, evidence gates, project memory, and Git topology integrations continue to work.

Projects that do not want automatic OpenCodeReview can add a project override:

```json
{
  "automatic": false
}
```

The built-in clean-context reviewer remains available in this mode.

## Verification

- Repository self-check: 17 tests passed.
- Ruff static checks: passed.
- Machine-readable configuration/schema parsing: passed.
- OpenCodeReview executable/version preflight: passed with `1.11.5`.
- Live LLM connectivity is not included in offline self-checks and must be verified after provider credentials are configured.
