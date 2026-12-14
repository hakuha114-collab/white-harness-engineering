"""Task-scoped authorization for proposed access-control edits. Never store patch text."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import json
import re
import secrets

from .change_delta import baseline, change_counts, changed_counts, git_root
from .change_scope import classify
from .io import utc_now
from .policy import blocked_without_approval, load_policies

EFFECT = "modify_security_code"
POLICIES = Path(__file__).resolve().parents[1] / "rules/policies.yaml"
LABELS = {"network": "IP、域名或内外网", "origin": "同源或跨域", "auth": "登录、令牌或鉴权",
          "files": "上传、下载或文件访问", "other": "其他已声明的安全行为"}
HEADER = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$")


def digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def prepare(state: dict, cwd: Path, effects: list[str]) -> None:
    if state["workflow_id"] == "security-review" and EFFECT in effects:
        raise ValueError("a read-only review cannot authorize changes")
    project = git_root(cwd) or cwd.resolve()
    if "security_changes" not in state:
        state["security_changes"] = {
            "project": str(project), "requests": {},
            "baseline": None if state["workflow_id"] == "security-review" else baseline(project),
        }
    elif state["security_changes"]["project"] != str(project):
        raise ValueError("resume this task in its original project")
    state["side_effects"] = sorted(set(state.get("side_effects", [])) | set(effects))


def _relative(project: Path, cwd: Path, raw: str) -> str:
    path = cwd / raw
    if path.is_symlink():
        raise ValueError("review linked file separately")
    return path.resolve().relative_to(project.resolve()).as_posix()


def describe(patch: str, cwd: Path, project: Path, *, declared: bool = False) -> dict:
    """Parse native Codex patches. Inspect deleted files because their patch has no minus lines."""
    changes = {}
    current = None
    lines = patch.replace("\r\n", "\n").strip("\n").splitlines()
    if not lines or lines[0].strip() != "*** Begin Patch" or lines[-1].strip() != "*** End Patch":
        raise ValueError("expected a complete Codex patch")
    for line in lines[1:-1]:
        header = HEADER.fullmatch(line.strip())
        if header:
            kind, raw = header.groups()
            current = _relative(project, cwd, raw)
            removed, added = changes.setdefault(current, ([], []))
            if kind == "Delete":
                source = project / current
                if source.is_file():
                    removed.extend(source.read_text(encoding="utf-8", errors="replace").splitlines())
        elif line.startswith("*** Move to: ") and current is not None:
            new = _relative(project, cwd, line[len("*** Move to: "):])
            original = (project / current).read_text(encoding="utf-8", errors="replace").splitlines()
            changes[current][0].extend(original)
            changes.setdefault(new, ([], []))[1].extend(original)
            current = new
        elif current is not None and line.startswith(("+", "-")):
            changes[current][int(line.startswith("+"))].append(line[1:])
    if not changes:
        raise ValueError("no files in patch")
    affected, marks, originals = {}, {}, {}
    for name, (removed, added) in changes.items():
        categories = classify(name, removed, added)
        if categories or declared:
            affected[name] = sorted(categories or {"other"})
            marks[name] = dict(change_counts(name, removed, added))
            target = project / name
            originals[name] = sha256(target.read_bytes()).hexdigest() if target.is_file() else None
    return {"files": affected, "marks": marks, "patch_hash": digest(lines), "originals": originals}


def request_change(state: dict, proposal: dict, summary: str, session: str, *, required: bool = False) -> dict:
    if state["workflow_id"] == "security-review" or state["status"] == "DONE":
        raise ValueError("read-only or completed task")
    if not summary.strip() or len(summary) > 400 or not proposal["files"]:
        raise ValueError("specify concrete behavior and files")
    bucket = state["security_changes"]
    if session and bucket.get("owner") not in {None, digest(session)}:
        raise ValueError("register this proposal in the task owner's session")
    scope = dict(proposal, project=bucket["project"], task_id=state["task_id"], summary=summary.strip(),
                 session=digest(session) if session else None)
    key = digest(scope)
    for item in bucket["requests"].values():
        if item["scope_hash"] == key:
            break
    else:
        item = {"id": secrets.token_hex(6), "scope": scope, "scope_hash": key, "requested_at": utc_now()}
        bucket["requests"][item["id"]] = item
    if required:
        required_ids = bucket.setdefault("required", [])
        if item["id"] not in required_ids:
            required_ids.append(item["id"])
        state["side_effects"] = sorted(set(state.get("side_effects", [])) | {EFFECT})
    return item


def decision(state: dict, code: str, status: str, session: str, turn: str) -> bool:
    """Called for an exact user-prompt event. Never infer consent from tool or assistant text."""
    bucket = state["security_changes"]
    item = bucket["requests"][code]
    scope = item["scope"]
    if (not session or not turn or item["id"] != code or status not in {"APPROVED", "REJECTED", "REVOKED"}
            or bucket.get("owner") not in {None, digest(session)}
            or scope["task_id"] != state["task_id"] or scope["project"] != bucket["project"]
            or scope["session"] not in {None, digest(session)} or digest(scope) != item["scope_hash"]
            or state["status"] == "DONE" or state["workflow_id"] == "security-review"):
        raise ValueError("invalid, changed or unrelated request")
    proof = digest([session, turn, code, status])
    # A retried hook delivery must never resurrect an approval after revocation.
    if any(entry.get("evidence") == proof for entry in state["human_approvals"]):
        return False
    if status == "APPROVED" and not originals_match(scope):
        raise ValueError("target changed since this request")
    state["human_approvals"].append({
        "effect": EFFECT, "status": status, "task_id": state["task_id"], "request_id": code,
        "scope_hash": item["scope_hash"], "approved_by": "codex-user", "approved_at": utc_now(),
        "source": "UserPromptSubmit", "session": digest(session), "evidence": proof,
    })
    if status == "REJECTED" and code in bucket.get("required", []):
        # Drop the declined work from the plan. Keep the audit trail and Git checks.
        bucket["required"].remove(code)
        if not bucket["required"]:
            del bucket["required"]
            state["side_effects"] = [effect for effect in state["side_effects"] if effect != EFFECT]
    return True


def originals_match(scope: dict) -> bool:
    for name, expected in scope["originals"].items():
        project = Path(scope["project"])
        if _relative(project, project, name) != name:
            return False
        file = project / name
        if (sha256(file.read_bytes()).hexdigest() if file.is_file() else None) != expected:
            return False
    return True


def latest_decision(state: dict, effect: str, code: str) -> dict | None:
    return next((entry for entry in reversed(state["human_approvals"])
                 if entry.get("effect") == effect and entry.get("request_id") == code), None)


def approved(state: dict, item: dict, session: str | None = None) -> bool:
    scope = item["scope"]
    if (scope["task_id"] != state["task_id"] or scope["project"] != state["security_changes"]["project"]
            or digest(scope) != item["scope_hash"]):
        return False
    latest = latest_decision(state, EFFECT, item["id"])
    if not latest:
        return False
    if (latest.get("scope_hash") != item["scope_hash"] or latest.get("task_id") != state["task_id"]
            or state["security_changes"].get("owner") not in {None, latest.get("session")}
            or scope["session"] not in {None, latest.get("session")}
            or (session is not None and latest.get("session") != digest(session))):
        return False
    return not blocked_without_approval([EFFECT], [latest], load_policies(POLICIES))


def require_authorization(state: dict, *, verify_worktree: bool = False) -> None:
    """Check declarations before dispatch and actual changes before accepting work."""
    bucket = state.get("security_changes", {})
    requests = bucket.get("requests", {})
    if EFFECT in state.get("side_effects", []) or "required" in bucket:
        required_ids = bucket.get("required", [])
        if not required_ids or any(k not in requests or requests[k]["id"] != k
                                   or not approved(state, requests[k]) for k in required_ids):
            raise ValueError("modify_security_code requires explicit approval of the proposed change")
    if not verify_worktree or bucket.get("baseline") is None:
        return
    pending = changed_counts(Path(bucket["project"]), bucket["baseline"])
    for item in requests.values():
        if approved(state, item):
            for name, marks in item["scope"]["marks"].items():
                if name in pending:
                    pending[name].subtract(marks)
    missing = sorted(name for name, marks in pending.items() if +marks)
    if missing:
        raise ValueError("unapproved access-control changes, review before continuing: " + ", ".join(missing))
