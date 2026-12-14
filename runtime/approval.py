"""Bind a workflow checkpoint to an actual user decision. No approval by CLI flag."""

from __future__ import annotations

from copy import deepcopy
import re
import secrets

from .io import utc_now
from .router import route_task
from .security_changes import (EFFECT, approved, digest, latest_decision, originals_match)

ANSWERS = {"同意": "APPROVED", "拒绝": "REJECTED", "撤销": "REVOKED"}
ANSWER = re.compile(r"(同意|拒绝|撤销)(安全变更|流程审批)[ \t]+([0-9a-f]{12})")
CHECKPOINTS = {"human_approval", "review_approval"}


def parse_answer(text: str) -> tuple[str, str, str] | None:
    """Accept only a complete command, optionally bolded as a whole by the UI."""
    text = text.strip()
    if text.startswith("**") and text.endswith("**"):
        text = text[2:-2]
    match = ANSWER.fullmatch(text)
    if not match:
        return None
    return match[2], match[3], ANSWERS[match[1]]


def _scope(state: dict, session: str, summary: str) -> dict:
    bucket = state["security_changes"]
    if (state["current_node"] not in CHECKPOINTS or state["status"] == "DONE"
            or state["workflow_id"] == "security-review" or not session
            or bucket.get("owner") != digest(session) or not 0 < len(summary) <= 400):
        raise ValueError("workflow approval requires the active checkpoint and its original Codex session")
    return {
        "task_id": state["task_id"], "project": bucket["project"], "session": digest(session),
        "workflow": state["workflow_id"], "node": state["current_node"], "summary": summary,
        "context": digest([state["goal"], state.get("risk_level"), state["evidence"], state.get("side_effects", []),
                           state.get("rollback_count"), state.get("rollback_resume"),
                           state.get("rollback_fan_out"), bucket.get("required", [])]),
    }


def request_workflow(state: dict, session: str, summary: str) -> dict:
    """Register an independent decision for this visit, never a grant."""
    scope = _scope(state, session, summary.strip())
    current = state.get("workflow_request")
    if current and current["scope"] == scope:
        return current
    entry = {"id": secrets.token_hex(6), "scope": scope, "scope_hash": digest(scope),
             "requested_at": utc_now()}
    state["workflow_request"] = entry
    if state["current_node"] == "human_approval":
        # The independent risk outlives a rejected request or a session change.
        state["independent_approval_required"] = True
    return entry


def _check_scope(state: dict, request: dict, session: str) -> None:
    scope = request["scope"]
    if scope != _scope(state, session, scope["summary"]) or digest(scope) != request["scope_hash"]:
        raise ValueError("workflow request has changed; review its current scope")


def workflow_decision(state: dict, code: str, status: str, session: str, turn: str) -> bool:
    pending = state["workflow_request"]
    _check_scope(state, pending, session)
    if not turn or code != pending["id"] or status not in ANSWERS.values():
        raise ValueError("invalid workflow decision")
    proof = digest([session, turn, code, status])
    if any(entry.get("evidence") == proof for entry in state["human_approvals"]):
        return False
    state["human_approvals"].append({
        "effect": state["current_node"], "status": status, "task_id": state["task_id"],
        "request_id": code, "scope_hash": pending["scope_hash"], "approved_by": "codex-user",
        "approved_at": utc_now(), "source": "UserPromptSubmit", "session": digest(session),
        "evidence": proof,
    })
    return True


def check_dispatch(state: dict, session: str | None, *, initial: bool = False) -> None:
    """Check the actual caller separately from the existing patch and Git gates."""
    bucket = state.get("security_changes", {})
    if not bucket.get("requests"):
        return
    if bucket.get("owner") and (not session or bucket["owner"] != digest(session)):
        raise ValueError("return to the original Codex session for this task")
    for code in bucket.get("required", []):
        item = bucket["requests"][code]
        if not approved(state, item, session):
            raise ValueError("the decision belongs to a different session")
        if initial and not originals_match(item["scope"]):
            raise ValueError("original files changed; register the updated proposal")


def _development_receipts(state: dict, session: str) -> list[dict]:
    """Only an ordinary PASS from risk to development can share patch consent."""
    bucket = state.get("security_changes", {})
    required = bucket.get("required", [])
    if (state["workflow_id"] != "high-risk" or state["current_node"] != "human_approval"
            or state["status"] != "RUNNING" or not required or not session
            or bucket.get("owner") != digest(session)
            or set(state.get("side_effects", [])) != {EFFECT}
            or route_task({"risk_level": state.get("risk_level")}) == "high-risk"
            or state.get("independent_approval_required")
            or any(r.get("effect") == "human_approval" for r in state["human_approvals"])
            or state.get("rollback_resume") or state.get("rollback_fan_out")
            or state["evidence"].get("risk", {}).get("status") != "PASS"):
        return []
    entries = []
    for code in required:
        item = bucket["requests"].get(code)
        entry = latest_decision(state, EFFECT, code)
        if (not item or item["id"] != code or not entry or entry.get("workflow_use")
                or entry.get("used") or item["scope"]["session"] != digest(session)
                or not approved(state, item, session) or not originals_match(item["scope"])):
            return []
        entries.append(entry)
    return entries


def status_report(state: dict, session: str) -> dict:
    """Read-only diagnosis. Neither consume an approval nor infer one from text."""
    bucket = state.get("security_changes", {})
    required = bucket.get("required", [])
    decisions = {}
    for code, item in bucket.get("requests", {}).items():
        entry = latest_decision(state, EFFECT, code)
        status = entry["status"] if entry else "PENDING"
        if status == "APPROVED":
            if not approved(state, item, session):
                status = "INVALID"
            elif entry.get("workflow_use"):
                status = "USED_FOR_DEVELOPMENT"
            elif not originals_match(item["scope"]):
                status = "ORIGINAL_CHANGED"
        decisions[code] = {"status": status, "required": code in required}
    pending = state.get("workflow_request")
    result = {"task_id": state["task_id"], "node": state["current_node"], "security": decisions,
              "findings": bucket.get("findings", {}),
              "session_matches": bool(session and bucket.get("owner") == digest(session)),
              "workflow_request": pending["id"] if pending else None}
    if state["current_node"] in CHECKPOINTS:
        try:
            consume(deepcopy(state), state["current_node"], "PASS", session)
            result["checkpoint_decision"] = "APPROVED"
        except ValueError:
            result["checkpoint_decision"] = "NOT_APPROVED"
    return result


def consume(state: dict, node: str, status: str, session: str) -> list[str]:
    """Called under the state lock. Failed transitions persist no receipt."""
    expected = {"PASS": "APPROVED", "FAIL": "REJECTED"}.get(status)
    pending = state.get("workflow_request")
    last = next((r for r in reversed(state["human_approvals"]) if r.get("effect") == node), None)
    if pending:
        _check_scope(state, pending, session)
        if (not last or last.get("request_id") != pending["id"]
                or last.get("scope_hash") != pending["scope_hash"] or last.get("session") != digest(session)
                or last.get("task_id") != state["task_id"] or last.get("source") != "UserPromptSubmit"
                or not last.get("evidence")):
            raise ValueError(f"missing fresh human decision for {node}")
    elif last and last.get("source") == "UserPromptSubmit" and last.get("request_id"):
        # An old scoped receipt is never a generic host decision.
        last = None
    if last and expected and last.get("status") == expected and not last.get("used"):
        last["used"] = True
        state.pop("workflow_request", None)
        return [last["request_id"]] if "request_id" in last else []
    if not pending and not last and node == "human_approval" and status == "PASS":
        receipts = _development_receipts(state, session)
        if receipts:
            for entry in receipts:
                entry["workflow_use"] = {"node": node, "used_at": utc_now()}
            return [entry["request_id"] for entry in receipts]
    if node == "human_approval" and not pending and state.get("security_changes", {}).get("required"):
        raise ValueError("no valid decision for this checkpoint; run approval-status and verify "
                         "the active session, proposal, original files and independent risks")
    raise ValueError(f"missing fresh human decision for {node}")
