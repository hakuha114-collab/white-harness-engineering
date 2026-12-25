"""TaskState schema helpers and feature-level memory layout."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .antigravity import CLIENTS, valid_host_model
from .io import utc_now, write_json
from .trace import append_event


SCHEMA_VERSION = "2.0.0"
DEFAULT_BUDGET = {
    "max_tokens": 150000,
    "max_tool_calls": 100,
    "max_rollbacks": 3,
    "max_wall_minutes": 240,
}
REQUIRED_FIELDS = [
    "schema_version",
    "task_id",
    "goal",
    "workflow_id",
    "current_node",
    "status",
    "artifacts",
    "evidence",
    "subtasks",
    "rollback_count",
    "human_approvals",
    "budget",
    "audit",
]


def new_task_state(
    task_id: str,
    goal: str,
    workflow_id: str,
    *,
    risk_level: str = "normal",
    dispatch_client: str = "codex",
    budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now()
    return {
        "schema_version": SCHEMA_VERSION,
        "task_id": task_id,
        "goal": goal,
        "workflow_id": workflow_id,
        "dispatch_client": dispatch_client,
        "current_node": "start",
        "status": "READY",
        "risk_level": risk_level,
        "artifacts": {},
        "evidence": {},
        "subtasks": [],
        "review_runs": [],
        "rollback_count": 0,
        "human_approvals": [],
        "budget": {**DEFAULT_BUDGET, **(budget or {})},
        "audit": {
            "created_at": now,
            "updated_at": now,
            "trace": "timeline.ndjson",
            "checkpoint_dir": "checkpoints",
        },
    }


def feature_dir(root: str | Path, task_id: str) -> Path:
    return Path(root) / "features" / task_id


def validate_task_state(state: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in REQUIRED_FIELDS:
        if field not in state:
            errors.append(f"missing required field: {field}")
    client = state.get("dispatch_client", "codex")
    if client not in CLIENTS:
        errors.append("invalid dispatch client")
    if "host_model" in state and (client != "antigravity" or not valid_host_model(state["host_model"])):
        errors.append("invalid reported host model")
    current = state.get("current_node", "")
    if not isinstance(current, str):
        errors.append("current_node must be a string")
    elif current.startswith("fan_out:") != isinstance(state.get("fan_out"), dict):
        errors.append("parallel state requires a matching fan_out ledger")
    elif current.startswith("fan_out:"):
        batch = state["fan_out"]
        if not batch.get("batch_id") or not batch.get("pending") or not isinstance(batch.get("results"), dict):
            errors.append("incomplete fan_out ledger")
    if state.get("status") == "DONE" and current != "done":
        errors.append("only an explicit end node can be DONE")
    if state.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    if not isinstance(state.get("evidence", {}), dict):
        errors.append("evidence must be an object keyed by gate id")
    if not isinstance(state.get("subtasks", []), list):
        errors.append("subtasks must be a list")
    if "review_runs" in state and not isinstance(state["review_runs"], list):
        errors.append("review_runs must be a list")
    if not isinstance(state.get("budget", {}), dict):
        errors.append("budget must be an object")
    return errors


def save_state(path: str | Path, state: dict[str, Any]) -> None:
    state.setdefault("audit", {})["updated_at"] = utc_now()
    write_json(path, state)


def load_state(path: str | Path) -> dict[str, Any]:
    import json

    return json.loads(Path(path).read_text(encoding="utf-8"))


def checkpoint(state_path: str | Path, *, name: str | None = None) -> Path:
    source = Path(state_path)
    state = load_state(source)
    checkpoint_name = name or utc_now().replace(":", "").replace("-", "")
    target = source.parent / "checkpoints" / f"{checkpoint_name}.state.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    append_event(
        source.parent / "timeline.ndjson",
        {"type": "checkpoint", "state": str(source), "checkpoint": str(target), "task_id": state["task_id"]},
    )
    return target


def feature_state_path(base: Path, client: str | None = None) -> Path:
    """Keep the new host's records separate from the Codex state file."""
    paths = {"codex": base / "state.json", "antigravity": base / "state.antigravity.json"}
    present = [key for key, path in paths.items() if path.exists()]
    if len(present) > 1 or present and client and client not in present:
        raise ValueError("existing task has a different dispatch client")
    return paths[client or (present[0] if present else "codex")]


def ensure_feature_memory(
    task_id: str,
    goal: str,
    workflow_id: str,
    *,
    root: str | Path = ".harness",
    risk_level: str = "normal",
    dispatch_client: str = "codex",
) -> Path:
    base = feature_dir(root, task_id)
    state_path = feature_state_path(base, dispatch_client)
    base.mkdir(parents=True, exist_ok=True)
    for child in ["evidence", "reports", "checkpoints"]:
        (base / child).mkdir(exist_ok=True)

    tech_spec = base / "TECH_SPEC.md"
    if not tech_spec.exists():
        tech_spec.write_text(
            f"# {task_id} TECH_SPEC\n\n"
            f"## Goal\n\n{goal}\n\n"
            "## Acceptance Criteria\n\n- [ ] Replace with measurable acceptance criteria.\n\n"
            "## Architecture Notes\n\n- Capture affected modules and constraints.\n\n"
            "## Handover Notes\n\n- Keep this file sufficient for a clean-context agent to continue.\n",
            encoding="utf-8",
        )

    subtasks = base / "subtasks.json"
    if not subtasks.exists():
        write_json(subtasks, [])

    if not state_path.exists():
        save_state(state_path, new_task_state(task_id, goal, workflow_id, risk_level=risk_level,
                                             dispatch_client=dispatch_client))

    timeline = base / "timeline.ndjson"
    if not timeline.exists():
        append_event(timeline, {"type": "task_created", "task_id": task_id, "workflow_id": workflow_id})
    return base
