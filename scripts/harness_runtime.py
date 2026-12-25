#!/usr/bin/env python3
"""CLI for White Harness 2.0 runtime operations."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime.advance import advance, locked, persist
from runtime.approval import request_workflow, status_report
from runtime.antigravity import CLIENTS, client_plan
from runtime.findings import record, relative_file
from runtime.graph import load_graph, next_targets
from runtime.router import route_task
from runtime.state import (checkpoint, ensure_feature_memory, feature_dir, feature_state_path, load_state,
                           validate_task_state)
from runtime.security_changes import EFFECT, describe, digest, prepare, request_change
from runtime.trace import append_event, replay


def cmd_init(args: argparse.Namespace) -> int:
    if not args.workflow:
        args.workflow = route_task({"side_effects": args.side_effect, "risk_level": args.risk_level})
    graph = load_graph(args.workflow, ROOT / "runtime/graphs")
    if args.workflow == "security-review" and EFFECT in args.side_effect:
        raise ValueError("a read-only review cannot authorize changes")
    base = feature_dir(args.root, args.task_id)
    base.mkdir(parents=True, exist_ok=True)
    # Serialize creation across clients before locking the selected task file.
    with locked(base / "init"):
        ensure_feature_memory(args.task_id, args.goal, args.workflow, root=args.root,
                              risk_level=args.risk_level, dispatch_client=args.client)
        path = feature_state_path(base, args.client)
    with locked(path):
        state = load_state(path)
        if state.get("dispatch_client", "codex") != args.client:
            raise ValueError("existing task has a different dispatch client")
        plan = client_plan(graph, args.client, state.get("host_model"))
        if state["workflow_id"] != args.workflow:
            raise ValueError("existing task has a different workflow, resume with its original workflow")
        prepare(state, Path.cwd(), args.side_effect)
        guard = state["security_changes"]
        if args.client == "codex" and os.environ.get("CODEX_THREAD_ID"):
            owner = digest(os.environ["CODEX_THREAD_ID"])
            if guard.get("owner") not in {None, owner}:
                # A new primary session must propose any planned edits again.
                # Preserve the task baseline, side effects, requests and decision history.
                guard.pop("required", None)
                state.pop("workflow_request", None)
            guard["owner"] = owner
        persist(path, state)
    print(json.dumps({"feature_dir": str(base), "state": str(path), args.client: plan,
                      "security_change_declared": EFFECT in state["side_effects"],
                      "git_baseline": guard["baseline"] is not None}, ensure_ascii=False, indent=2))
    return 0


def cmd_record_finding(args: argparse.Namespace) -> int:
    path = Path(args.state)
    with locked(path):
        state = load_state(path)
        project = Path(state["security_changes"]["project"])
        if not Path.cwd().resolve().is_relative_to(project):
            raise ValueError("record findings from the task project")
        item = record(path, state, os.environ.get("CODEX_THREAD_ID", ""), source="manual",
                      files=[relative_file(project, name) for name in args.file],
                      reason=args.reason, impact=args.impact)
    print(json.dumps(item, ensure_ascii=False, indent=2))
    return 0


def _codex_request_state(path: Path) -> dict:
    state = load_state(path)
    if state.get("dispatch_client", "codex") != "codex":
        raise ValueError("Codex approval events are unavailable on this client. Required steps stay pending.")
    return state


def cmd_security_request(args: argparse.Namespace) -> int:
    path = Path(args.state)
    with locked(path):
        state = _codex_request_state(path)
        if "security_changes" not in state:
            raise ValueError("run init before requesting approval")
        project = Path(state["security_changes"]["project"])
        proposal = describe(Path(args.patch).read_text(encoding="utf-8-sig"), Path.cwd(), project, declared=True)
        item = request_change(state, proposal, args.summary, os.environ.get("CODEX_THREAD_ID", ""), required=True)
        persist(path, state)
        event = {"type": "security_request", "task_id": state["task_id"], "request_id": item["id"],
                 "files": proposal["files"], "scope_hash": item["scope_hash"]}
        append_event(path.parent / "timeline.ndjson", event)
    print(json.dumps({**event, "summary": args.summary}, ensure_ascii=False, indent=2))
    return 0


def cmd_workflow_request(args: argparse.Namespace) -> int:
    path = Path(args.state)
    with locked(path):
        state = _codex_request_state(path)
        item = request_workflow(state, os.environ.get("CODEX_THREAD_ID", ""), args.summary)
        persist(path, state)
        event = {"type": "workflow_request", "task_id": state["task_id"], "node": state["current_node"],
                 "request_id": item["id"], "scope_hash": item["scope_hash"]}
        append_event(path.parent / "timeline.ndjson", event)
    print(json.dumps({**event, "summary": item["scope"]["summary"]}, ensure_ascii=False, indent=2))
    return 0


def cmd_approval_status(args: argparse.Namespace) -> int:
    report = status_report(load_state(args.state), os.environ.get("CODEX_THREAD_ID", ""))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_route(args: argparse.Namespace) -> int:
    workflow = route_task({
        "task_type": args.task_type,
        "risk_level": args.risk_level,
        "changed_files": args.changed_files,
        "side_effects": args.side_effect,
    })
    graph = load_graph(workflow, ROOT / "runtime/graphs")
    print(json.dumps({"workflow": workflow, args.client: client_plan(graph, args.client),
                      "side_effects": args.side_effect,
                      "security_change_declared": EFFECT in args.side_effect}, indent=2))
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    graph = load_graph(args.workflow, ROOT / "runtime/graphs")
    targets = next_targets(graph, args.node, args.status)
    plan = client_plan(graph, args.client)
    dispatch = {name: plan["nodes"][name] for name in targets if name in plan["nodes"]}
    print(json.dumps({"workflow": args.workflow, "from": args.node, "status": args.status,
                      "next": targets, f"{args.client}_dispatch": dispatch}, indent=2))
    return 0


def cmd_validate_state(args: argparse.Namespace) -> int:
    state = load_state(args.state)
    errors = validate_task_state(state)
    print(json.dumps({"state": args.state, "valid": not errors, "errors": errors}, ensure_ascii=False, indent=2))
    return 1 if errors else 0


def cmd_checkpoint(args: argparse.Namespace) -> int:
    target = checkpoint(args.state, name=args.name)
    print(json.dumps({"checkpoint": str(target)}, ensure_ascii=False, indent=2))
    return 0


def cmd_advance(args: argparse.Namespace) -> int:
    outcome = advance(Path(args.state), args.node, args.status, batch_id=args.batch_id,
                      model=args.model, result=args.result, session=os.environ.get("CODEX_THREAD_ID", ""))
    print(json.dumps(outcome, indent=2))
    return 3 if outcome["status"] == "BLOCKED" else 0


def cmd_set_node(args: argparse.Namespace) -> int:
    # Legacy status updates may pause/resume the current step, never skip checks.
    path = Path(args.state)
    with locked(path):
        state = load_state(path)
        if (args.node != state["current_node"] or state.get("fan_out") or
                state["status"] in {"BLOCKED", "DONE"} or args.status not in {"RUNNING", "BLOCKED"}):
            raise ValueError("use advance for workflow transitions")
        state["status"] = args.status
        persist(path, state)
    print(json.dumps({"state": args.state, "current_node": args.node, "status": args.status}, indent=2))
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    print(json.dumps(replay(args.timeline), ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="White Harness 2.0 runtime CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="create feature-level task memory")
    init.add_argument("--task-id", required=True)
    init.add_argument("--goal", required=True)
    init.add_argument("--workflow")
    init.add_argument("--risk-level", default="normal")
    init.add_argument("--root", default=".harness")
    init.add_argument("--side-effect", action="append", default=[])
    init.set_defaults(func=cmd_init)

    finding = sub.add_parser("record-finding", help="log an incidental risk without requesting approval")
    finding.add_argument("state")
    finding.add_argument("--file", action="append", default=[], help="project-relative file, repeat if needed")
    finding.add_argument("--reason", required=True, help="brief, sanitized risk description")
    finding.add_argument("--impact", required=True, help="possible impact, without sensitive details")
    finding.set_defaults(func=cmd_record_finding)

    request = sub.add_parser("security-request", help="register the precise proposed edit without executing it")
    request.add_argument("state")
    request.add_argument("--patch", required=True, help="native Codex patch file")
    request.add_argument("--summary", required=True, help="describe the previous and proposed access behavior")
    request.set_defaults(func=cmd_security_request)

    workflow = sub.add_parser("approval-request", help="request a separate decision at the current checkpoint")
    workflow.add_argument("state")
    workflow.add_argument("--summary", required=True, help="describe the independent risk or review exception")
    workflow.set_defaults(func=cmd_workflow_request)

    info = sub.add_parser("approval-status", help="inspect decisions without approving or consuming them")
    info.add_argument("state")
    info.set_defaults(func=cmd_approval_status)

    route = sub.add_parser("route", help="choose a development graph or an explicitly requested security-review graph")
    route.add_argument("--task-type", default="normal")
    route.add_argument("--risk-level", default="normal")
    route.add_argument("--changed-files", type=int, default=0)
    route.add_argument("--side-effect", action="append", default=[])
    route.set_defaults(func=cmd_route)

    nxt = sub.add_parser("next", help="show next node(s) for a graph transition")
    nxt.add_argument("--workflow", required=True)
    nxt.add_argument("--node", required=True)
    nxt.add_argument("--status", required=True, choices=["PASS", "WARN", "FAIL", "BLOCK"])
    nxt.set_defaults(func=cmd_next)
    for command in (init, route, nxt):
        command.add_argument("--client", choices=CLIENTS, default="codex")

    validate = sub.add_parser("validate-state", help="validate a TaskState file")
    validate.add_argument("state")
    validate.set_defaults(func=cmd_validate_state)

    cp = sub.add_parser("checkpoint", help="create a state checkpoint")
    cp.add_argument("state")
    cp.add_argument("--name")
    cp.set_defaults(func=cmd_checkpoint)

    step = sub.add_parser("advance", help="process one node or parallel branch receipt")
    step.add_argument("state")
    step.add_argument("--node", required=True)
    step.add_argument("--status", required=True, choices=["PASS", "WARN", "FAIL", "BLOCK"])
    step.add_argument("--batch-id")
    step.add_argument("--model", help="effective model reported by the host for an agent node")
    step.add_argument("--result", type=Path, help="JSON output of the corresponding gate or runner")
    step.set_defaults(func=cmd_advance)

    set_node = sub.add_parser("set-node", help="legacy status update on the current node only")
    set_node.add_argument("state")
    set_node.add_argument("--node", required=True)
    set_node.add_argument("--status", default="RUNNING")
    set_node.set_defaults(func=cmd_set_node)

    replay_cmd = sub.add_parser("replay", help="summarize a timeline.ndjson trace")
    replay_cmd.add_argument("timeline")
    replay_cmd.set_defaults(func=cmd_replay)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "BLOCK", "error": str(exc)}), file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
