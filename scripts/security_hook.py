#!/usr/bin/env python3
"""Local, synchronous Codex hooks for active White Harness tasks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runtime.advance import locked, persist
from runtime.approval import parse_answer, workflow_decision
from runtime.change_scope import classify
from runtime.security_changes import LABELS, approved, decision, describe, digest, request_change
from runtime.state import load_state
from runtime.trace import append_event

WRITES = re.compile(r"(?:\b(?:sed\s+-\w*i|tee|Set-Content|Add-Content|Out-File|write_text|"
                    r"write_bytes|writeFile(?:Sync)?|WriteAllText|apply_patch)\b|"
                    r"\bopen\([^\n]*?,\s*['\"][wa+]|(?<![=\d])>{1,2}\s*[^&\s])", re.I)


def deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def message(text: str) -> dict:
    return {"systemMessage": text, "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                         "additionalContext": text}}


def candidates(cwd: Path, session: str, code: str | None = None) -> list[Path]:
    explicit = os.environ.get("WHITE_HARNESS_STATE")
    if explicit:
        paths = [Path(explicit).resolve()]
    else:
        paths = []
        for root in (cwd, *cwd.parents):
            features = root / ".harness/features"
            if features.is_dir():
                if features.resolve() != features:
                    raise ValueError("linked state directory")
                paths = list(features.glob("*/state.json"))
                break
            if (root / ".git").exists():
                break
    active, owned, unbound = [], [], []
    for path in paths:
        if path.resolve() != path or not path.is_file():
            continue
        state = load_state(path)
        bucket = state.get("security_changes")
        if state.get("status") == "DONE" or not bucket:
            continue
        if not cwd.is_relative_to(Path(bucket["project"])):
            continue
        if code and code not in bucket["requests"] and code != state.get("workflow_request", {}).get("id"):
            continue
        active.append(path)
        if bucket.get("owner") == digest(session):
            owned.append(path)
        elif not bucket.get("owner"):
            unbound.append(path)
    return owned or unbound or active


def handle(event: dict) -> dict:
    name = event.get("hook_event_name")
    session = event.get("session_id", "")
    answer = None
    if name == "UserPromptSubmit":
        answer = parse_answer(event.get("prompt", ""))
        if not answer:
            return {}
    elif name != "PreToolUse" or event.get("tool_name") not in {"apply_patch", "Bash"}:
        return {}
    command = event.get("tool_input", {}).get("command", "")
    shell = event.get("tool_name") == "Bash"
    if not answer and shell and not WRITES.search(command):
        return {}
    cwd = Path(event["cwd"]).resolve()
    paths = candidates(cwd, session, answer[1] if answer else None)
    if answer:
        kind, code, status = answer
        if len(paths) != 1:
            return message("未找到对应的活动任务。没有记录授权。")
        path = paths[0]
        with locked(path):
            state = load_state(path)
            record = decision if kind == "安全变更" else workflow_decision
            if not record(state, code, status, session, event.get("turn_id", "")):
                return message(f"已处理过这条回复，未重复记录 {code}。")
            persist(path, state)
            append_event(path.parent / "timeline.ndjson",
                         {"type": "security_decision" if kind == "安全变更" else "workflow_decision",
                          "task_id": state["task_id"], "request_id": code, "decision": status})
        return message(f"已记录{kind} {code} 的决定（{status}），仅限本次提案。")
    if not paths:
        return {}
    if shell:
        # Inspect literal shell write bodies as well as unquoted arguments.
        bodies = re.findall(r"""['"]([^'"\n]+)['"]""", command)
        if classify("command.sh", [], command.splitlines() + bodies):
            return deny("命令可能改变访问控制。请用独立的 apply_patch 提交拟议变更，先核对授权。")
        return {}
    # An ordinary patch is unaffected even if several independent tasks share this checkout.
    project = Path(load_state(paths[0])["security_changes"]["project"])
    proposal = describe(command, cwd, project)
    if len(paths) != 1:
        if not proposal["files"]:
            return {}
        return deny("多个任务共用此目录。请先用 WHITE_HARNESS_STATE 指定当前任务。")
    path = paths[0]
    with locked(path):
        state = load_state(path)
        bucket = state["security_changes"]
        if state["status"] == "DONE":
            return {}
        matching = [item for item in bucket["requests"].values()
                    if item["scope"]["patch_hash"] == proposal["patch_hash"]]
        if not proposal["files"] and not matching:
            return {}
        if state["workflow_id"] == "security-review":
            return deny("本次审查只读。安全改动必须另行授权。")
        if not session or state["current_node"] != "implement" or state["status"] == "BLOCKED":
            return deny("仅可在已授权的开发节点执行访问控制改动。请先说明改动范围。")
        if bucket.get("owner") not in {None, digest(session)}:
            return deny("请在登记任务的主会话中提交安全变更。普通业务改动可继续。")
        if matching:
            declared = describe(command, cwd, project, declared=True)
            matching = [item for item in matching
                        if item["scope"]["session"] in {None, digest(session)}
                        and item["scope"]["originals"] in (proposal["originals"], declared["originals"])]
            if any(approved(state, item, session) for item in matching):
                return {}  # Never override Codex permissions or another hook.
        if matching:
            item = next((r for r in matching if r["id"] in bucket.get("required", [])), matching[-1])
        elif not proposal["files"]:
            return deny("会话或目标文件已变化。请在当前任务重新登记具体改动。")
        else:
            text = "、".join(sorted({LABELS[k] for kinds in proposal["files"].values() for k in kinds}))
            item = request_change(state, proposal, text, session)
            persist(path, state)
            append_event(path.parent / "timeline.ndjson",
                         {"type": "security_request", "task_id": state["task_id"],
                          "request_id": item["id"], "scope_hash": item["scope_hash"]})
        files = ", ".join(item["scope"]["files"])
        return deny(f"尚未授权 {item['scope']['summary']}（{files}）。先说明哪些请求会被允许或拒绝。"
                    f"用户可单独发送“同意安全变更 {item['id']}”或“拒绝安全变更 {item['id']}”。"
                    "保持原有行为，可继续其他业务开发。")


def main() -> int:
    event = {}
    try:
        event = json.loads(sys.stdin.buffer.read())
        response = handle(event)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
        if isinstance(event, dict) and event.get("hook_event_name") == "UserPromptSubmit":
            response = message("审批信息不匹配或已过期，没有记录授权。")
        else:
            response = deny("无法核对 White Harness 变更范围。请检查当前提案和任务状态。")
    print(json.dumps(response, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
