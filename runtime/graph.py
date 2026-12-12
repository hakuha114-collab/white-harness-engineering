"""Executable graph loading, transition, and checkpoint routing."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

from .io import load_json_yaml
from .status import normalize_status


def load_graph(workflow_id: str, graph_dir: str | Path = "runtime/graphs") -> dict[str, Any]:
    path = Path(graph_dir) / f"{workflow_id}.yaml"
    graph = load_json_yaml(path)
    if graph.get("id") != workflow_id:
        raise ValueError(f"graph id mismatch: expected {workflow_id}, got {graph.get('id')}")
    return graph


def next_targets(graph: dict[str, Any], node_id: str, status: str) -> list[str]:
    status = normalize_status(status)
    matches = [
        edge for edge in graph.get("edges", [])
        if edge.get("from") == node_id and edge.get("on") in {status, "*"}
    ]
    if not matches:
        return []

    edge = matches[0]
    if "fan_out" in edge:
        return list(edge["fan_out"])
    target = edge.get("to")
    return [target] if target else []


def _validate_batch(graph: dict[str, Any], marker: str, batch: dict[str, Any]) -> None:
    """A truncated checkpoint must not turn missing receipts into completed gates."""
    merge = batch.get("merge")
    required = graph["nodes"].get(merge, {}).get("fan_in", [])
    if not required or set(marker.removeprefix("fan_out:").split(",")) != set(required):
        raise ValueError("fan_out does not match fan_in")
    results = batch.get("results")
    pending = batch.get("pending")
    if not isinstance(results, dict) or not isinstance(pending, list):
        raise ValueError("missing fan_out receipt ledger")
    expected = set(required)
    for name, result in results.items():
        targets = next_targets(graph, name, result)
        if targets != [merge]:
            if len(targets) != 1 or graph["nodes"].get(targets[0], {}).get("action") != "report_only":
                raise ValueError("invalid fan_out receipt")
            expected.add(targets[0])
    if expected != set(pending) | results.keys() or len(expected) != len(pending) + len(results):
        raise ValueError("incomplete or duplicate fan_out receipts")


def transition_state(
    state: dict[str, Any], graph: dict[str, Any], status: str, *,
    branch: str | None = None, batch_id: str | None = None,
) -> dict[str, Any]:
    """Apply one serial event, or one named receipt for the active parallel batch."""
    status = normalize_status(status)
    nodes = graph["nodes"]
    current = state.get("current_node", "start")
    batch = state.get("fan_out")
    if current.startswith("fan_out:"):
        if not isinstance(batch, dict) or not batch_id or batch_id != batch.get("batch_id"):
            raise ValueError("missing or stale fan_out batch_id")
        _validate_batch(graph, current, batch)
        if not branch or branch not in batch["pending"]:
            raise ValueError("missing, unknown or duplicate fan_out branch")
        current = branch
    elif batch is not None or branch is not None or batch_id is not None:
        raise ValueError("no active fan_out batch")

    node = nodes.get(current, {})
    if current == "done" or "terminal_status" in node:
        state["status"] = node.get("terminal_status", "DONE")
        return state
    targets = next_targets(graph, current, status)
    if current == "human_approval":
        # A refusal follows the declared edge, even with an exhausted budget.
        if status in {"PASS", "FAIL"} and targets:
            resume = state.pop("rollback_resume", None)
            suspended = state.pop("rollback_fan_out", None)
            if status == "PASS":
                state["rollback_count"] = 0
                if suspended:
                    suspended["batch_id"] = uuid4().hex
                    state.update(current_node=resume, fan_out=suspended, status="RUNNING")
                    return state
                if resume:
                    # Resuming human_approval itself requires a second, fresh decision.
                    targets = [resume]
    elif status in {"FAIL", "BLOCK"}:
        state["rollback_count"] = int(state.get("rollback_count", 0)) + 1
        if state["rollback_count"] > int(state.get("budget", {}).get("max_rollbacks", 3)):
            fallback = node.get("rollback_limit_target", graph.get("rollback_limit_target", "human_approval"))
            target = node.get("block_limit_target", fallback) if status == "BLOCK" else fallback
            if target == "human_approval":
                state["rollback_resume"] = targets[0] if targets else state["current_node"]
                if batch and not targets:
                    state["rollback_fan_out"] = batch
            state.pop("fan_out", None)
            state["current_node"] = target if target in nodes else current
            state["status"] = "BLOCKED"
            return state

    if len(targets) > 1:
        merges = [name for name, spec in nodes.items() if set(spec.get("fan_in", [])) == set(targets)]
        if batch or len(merges) != 1 or len(set(targets)) != len(targets):
            raise ValueError("expected distinct branches and one matching fan_in")
        state["fan_out"] = {"batch_id": uuid4().hex, "merge": merges[0], "pending": targets, "results": {}}
        state["current_node"] = "fan_out:" + ",".join(targets)
        state["status"] = "RUNNING"
        return state

    target = targets[0] if targets else None
    if nodes.get(target, {}).get("fan_in") and (not batch or target != batch["merge"]):
        raise ValueError("fan_in requires its matching fan_out batch")
    if batch:
        if not target:
            state["status"] = "BLOCKED"
            return state
        state["status"] = "RUNNING"
        # A report-only detour replaces just its branch. A rollback cancels the batch.
        if target == batch["merge"] or nodes.get(target, {}).get("action") == "report_only":
            batch["results"][current] = status
            batch["pending"].remove(current)
            if target != batch["merge"]:
                batch["pending"].append(target)
            if batch["pending"]:
                return state
        state.pop("fan_out")

    if target == "done":
        state.update(current_node="done", status="DONE")
    elif target in nodes:
        state.update(current_node=target, status=nodes[target].get("terminal_status", "RUNNING"))
    else:
        state.update(current_node=current, status="BLOCKED")
    return state
