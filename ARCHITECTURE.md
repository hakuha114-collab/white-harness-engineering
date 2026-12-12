# Architecture

White Harness Engineering v2.4.0 is an executable AI engineering runtime built around the existing Harness assets.

## Layers

```text
User Intent
  -> PM Dispatcher / Dynamic Router
  -> Executable Graph
  -> Agent Node or Gate Node
  -> TaskState
  -> Evidence
  -> Policy Decision
  -> Trace / Replay
```

## Codex execution boundary in v2.4

The host starts agents. `runtime/codex.py` joins the active registry with each graph and the global model policy. It renders native role files and returns per-node dispatch plans. Script gates, human decisions and the optional external review engine stay outside the Codex role set.

`runtime/advance.py` checks a host-reported model and the applicable result or decision under a per-task lock. It atomically replaces task state, then appends a trace. The plan and the host's report are distinct. This is local workflow validation, not provider attestation. Persistent state is authoritative if an interrupted process misses the subsequent trace append.

## Core Runtime Components

| Component | Path | Purpose |
| --- | --- | --- |
| Router | `runtime/router.py`, `config/router.yaml` | Select the applicable development graph or the explicit read-only `security-review` graph. |
| Graph | `runtime/graph.py`, `runtime/graphs/*.yaml` | Define nodes, edges, rollback, checkpoint, fan-out/fan-in. |
| State | `runtime/state.py`, `runtime/schema/task_state.schema.json` | Persist cross-agent machine state. |
| Policy | `runtime/policy.py`, `rules/policies.yaml` | Evaluate rule levels and side-effect approvals. |
| Gate | `runtime/gates.py`, `scripts/check-*/` | Produce evidence-based PASS/WARN/FAIL/BLOCK results. |
| Trace | `runtime/trace.py` | Append and replay `timeline.ndjson`. |

## Graph Model

Each graph is `G = (V, E, S, P)`:

- `V`: agent, gate, merge, checkpoint, or human approval nodes.
- `E`: conditional transitions by gate status.
- `S`: `TaskState` stored in `.harness/features/<TASK_ID>/state.json`.
- `P`: policy rules from `rules/policies.yaml`.

## State Model

`TaskState` is the only machine handoff contract. It stores:

- task id and goal
- selected workflow and current node
- artifacts and evidence
- subtasks
- rollback count
- human approvals
- budget
- audit pointers

## Evidence Model

Gates cannot return `PASS` without durable evidence. Evidence can be a spec, design doc, report, diff, coverage file, scan output, or another stored artifact with hash metadata.

## Clean-context Review

The reviewer is isolated from Developer reasoning and chat history. It receives only:

- spec and acceptance criteria
- diff and relevant code
- test and gate evidence
- rules and policies
- repository map entries

Ordinary work uses the independent built-in reviewer. For an explicitly requested security review, the runner can invoke a configured read-only external engine when permitted. The adapter freezes the accepted inputs, strips model reasoning from stored output, normalizes coverage and findings, and records artifact hashes. The White Harness reviewer then independently evaluates the diff and OpenCodeReview evidence; the external engine never owns the final gate decision.

See `docs/open-code-review-integration.md` and `config/review-engines.yaml` for the executable contract and fallback policy.

## Compatibility

The original Rule / Skill / Agent / Workflow / Script / MCP / Asset framework remains intact. v2.0.0 adds Runtime, State, Evidence, and Policy execution around it.
