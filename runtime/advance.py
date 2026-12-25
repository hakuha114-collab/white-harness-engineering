"""Serialize workflow receipts and persist only checked graph transitions."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .approval import CHECKPOINTS, check_dispatch, consume
from .antigravity import client_plan, valid_host_model
from .codex import ROOT
from .gates import file_sha256
from .graph import load_graph, transition_state
from .security_changes import require_authorization
from .state import load_state, save_state, validate_task_state
from .status import STATUS_EXIT_CODES
from .trace import append_event


@contextmanager
def locked(path: Path):
    # Keep a stable lock file across atomic state.json replacements. Kernel locks
    # are released on process exit, including crashes.
    with path.with_suffix(path.suffix + ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def persist(path: Path, state: dict) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
    try:
        save_state(tmp, state)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _check_result(spec: dict, status: str, result_path: Path | None, batch_id: str | None) -> dict:
    if result_path is None:
        raise ValueError("provide --result with the gate or runner JSON")
    raw = result_path.read_bytes()
    result = json.loads(raw)
    if result.get("status") != status:
        raise ValueError("result status mismatch")
    if "gate" in spec:
        if result.get("gate") != spec["gate"] or result.get("exit_code") != STATUS_EXIT_CODES[status]:
            raise ValueError("gate or exit code mismatch")
        if status == "PASS":
            # Gate scripts record paths relative to their working directory.
            items = [item for item in result.get("evidence", []) if item.get("exists") is True]
            if not items:
                raise ValueError("gate PASS requires evidence")
            for item in items:
                source = Path(item["path"])
                if not source.exists() or (source.is_file() and item.get("sha256") != file_sha256(source)):
                    raise ValueError("missing or changed gate evidence")
    elif result.get("engine") not in {"builtin", "open-code-review"} or "llm_connectivity" in result:
        raise ValueError("expected runner output, not a preflight")
    if batch_id and batch_id not in result_path.resolve().parent.parts:
        raise ValueError("store each parallel result under its batch_id directory")
    return {"status": status, "path": str(result_path.resolve()), "sha256": hashlib.sha256(raw).hexdigest(),
            "batch_id": batch_id}


def advance(path: Path, node: str, status: str, *, batch_id: str | None = None,
            model: str | None = None, result: Path | None = None, session: str | None = None) -> dict:
    with locked(path):
        state = load_state(path)
        problems = validate_task_state(state)
        if problems:
            raise ValueError(", ".join(problems))
        graph = load_graph(state["workflow_id"], ROOT / "runtime/graphs")
        client = state.get("dispatch_client", "codex")
        current = state["current_node"]
        batch = state.get("fan_out")
        if batch:
            if not batch_id or batch.get("batch_id") != batch_id or node not in batch["pending"]:
                raise ValueError("wrong batch or inactive branch")
        elif node != current or batch_id is not None:
            raise ValueError("expected the current node without a batch ID")
        spec = graph["nodes"].get(node)
        if not spec or spec.get("terminal_status") or state["status"] == "DONE":
            raise ValueError("unknown or terminal node")
        if client == "antigravity" and spec.get("agent"):
            if not valid_host_model(model) or state.setdefault("host_model", model) != model:
                raise ValueError("missing or unexpected host-reported Antigravity model")
        plan = client_plan(graph, client, state.get("host_model"))
        if model != plan["nodes"].get(node, {}).get("model"):
            label = "Codex" if client == "codex" else "Antigravity"
            raise ValueError(f"missing or unexpected host-reported {label} model")
        decisions = consume(state, node, status, session or "") if node in CHECKPOINTS else []
        if node in {"implement", "deliver"} and status in {"PASS", "WARN"}:
            require_authorization(state, verify_worktree=True)
            check_dispatch(state, session)
        evidence = None
        if "gate" in spec or "runner" in spec:
            evidence = _check_result(spec, status, result, batch_id)
            state["evidence"][node] = evidence
        entering = node in {"human_approval", "risk", "start", "plan"} and not state.get("rollback_resume")
        transition_state(state, graph, status, branch=node if batch else None, batch_id=batch_id)
        if state["current_node"] == "implement":
            require_authorization(state)
            check_dispatch(state, session, initial=entering)
        event = {"type": "transition", "task_id": state["task_id"], "from": node, "result": status,
                 "node": state["current_node"], "status": state["status"], "batch_id": batch_id,
                 "agent": spec.get("agent"), "reported_model": model, "evidence": evidence,
                 "opened_batch": state.get("fan_out", {}).get("batch_id") if not batch_id else None}
        if decisions:
            event["decision_ids"] = decisions
        persist(path, state)
        append_event(path.parent / "timeline.ndjson", event)
        active = state.get("fan_out", {}).get("pending", [state["current_node"]])
        return {"current_node": state["current_node"], "status": state["status"],
                "rollback_resume": state.get("rollback_resume"),
                "fan_out": state.get("fan_out"), f"{client}_dispatch": {
                    key: plan["nodes"][key] for key in active if key in plan["nodes"]}}
