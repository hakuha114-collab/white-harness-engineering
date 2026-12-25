"""Client-specific role names and dispatch. Codex is the legacy default."""

from __future__ import annotations

import json
from pathlib import Path
import re

from .codex import ROOT, dispatch_plan, policy

CLIENTS = ("codex", "antigravity")


def native_agents(root: Path = ROOT) -> dict[str, bytes]:
    """Render global Antigravity profiles without importing Codex credentials or hooks."""
    _, roles = policy(root)
    output = {}
    for key, role in roles.items():
        name = "white-" + key
        description = json.dumps("White Harness · " + role["role"], ensure_ascii=False)
        body = (root / role["path"] / "AGENT.md").read_text(encoding="utf-8")
        body = body.replace("state.json", "state.antigravity.json")
        body = body.replace("## Codex dispatch", "## Antigravity dispatch")
        body = body.replace("harness_runtime.py route ", "harness_runtime.py route --client antigravity ")
        output[name] = (
            f"---\nname: {name}\ndescription: {description}\n"
            "mainAgent: true\nsubagent: true\nmodel: inherit\n---\n\n"
            f"Follow White Harness as {key}. Use the installed white-harness-engineering skill. "
            "For route, init and next use --client antigravity. Report the actual host model. "
            "Do not claim an inherited model is a verified run. Keep independent review read-only. "
            "Respect the original scope, permissions, explicit human approvals and evidence gates. "
            "When a required approval receipt is unavailable, pause only that operation. "
            "Do not create approvals or run Codex hooks on this platform.\n\n" + body
        ).encode()
    return output


def client_plan(graph: dict, client: str, host_model: str | None = None) -> dict:
    if client not in CLIENTS:
        raise ValueError("unknown dispatch client")
    plan = dispatch_plan(graph)
    if client == "codex":
        return plan
    model = host_model or "inherit"
    nodes = {key: {"agent": item["agent"], "name": "white-" + item["agent"],
                   "clean_context": item["clean_context"], "model": model}
             for key, item in plan["nodes"].items()}
    return {"model": model, "nodes": nodes, "runtime_verified": False}


def valid_host_model(value: object) -> bool:
    """A real identifier is required at runtime, never an inheritance instruction."""
    return bool(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,159}", value)
                and value.lower() not in {"inherit", "unknown", "default", "auto", "pending", "pro", "flash"})
