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
from runtime.findings import record
from runtime.security_changes import LABELS, approved, decision, describe, digest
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


def skip_write(path: Path, state: dict, session: str, source: str, files: list[str],
               kinds: set[str], fingerprint: str) -> dict:
    """Record only the affected operation. An incidental write is not a proposal."""
    if not session or state["security_changes"].get("owner") not in {None, digest(session)}:
        return deny("无法将此写入归入当前会话。跳过该改动，继续独立工作。")
    reason = "涉及" + "、".join(LABELS[k] for k in sorted(kinds))
    item = record(path, state, session, source=source, files=files, reason=reason,
                  impact="可能改变业务访问条件，本次写入已拦截。", fingerprint=fingerprint)
    target = f"（{', '.join(item['files'])}）" if files else ""
    pending = "已登记的必需提案仍须核对原授权。" if state["security_changes"].get("required") else ""
    return deny(f"已记录 {item['id']}，{reason}{target}。跳过这次写入，保持原访问条件。"
                f"{pending}不要反复询问或重试，拆出独立的普通改动继续开发和测试。")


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
        kinds = classify("command.sh", [], command.splitlines() + bodies)
        if not kinds:
            return {}
        if len(paths) != 1:
            return deny("多个任务共用此目录，无法归档。跳过该命令，继续独立工作。")
        path = paths[0]
        with locked(path):
            state = load_state(path)
            return skip_write(path, state, session, "Bash", [], kinds, digest(command))
    # An ordinary patch is unaffected even if several independent tasks share this checkout.
    project = Path(load_state(paths[0])["security_changes"]["project"])
    proposal = describe(command, cwd, project)
    if len(paths) != 1:
        if not proposal["files"]:
            return {}
        return deny("多个任务共用此目录，无法归档。跳过该补丁，继续独立工作。可用 WHITE_HARNESS_STATE 指定任务。")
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
        can_edit = (session and state["workflow_id"] != "security-review"
                    and state["current_node"] == "implement" and state["status"] != "BLOCKED"
                    and bucket.get("owner") in {None, digest(session)})
        if matching and can_edit:
            declared = describe(command, cwd, project, declared=True)
            matching = [item for item in matching
                        if item["scope"]["session"] in {None, digest(session)}
                        and item["scope"]["originals"] in (proposal["originals"], declared["originals"])]
            if any(approved(state, item, session) for item in matching):
                return {}  # Never override Codex permissions or another hook.
        files = proposal["files"] or describe(command, cwd, project, declared=True)["files"]
        kinds = {kind for values in files.values() for kind in values}
        return skip_write(path, state, session, "apply_patch", list(files), kinds, proposal["patch_hash"])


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
