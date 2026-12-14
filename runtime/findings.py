"""Task-local observations. A finding never creates a decision or a required change."""

from __future__ import annotations

from pathlib import Path

from .advance import persist
from .io import utc_now
from .security_changes import digest
from .trace import append_event


def relative_file(project: Path, name: str) -> str:
    """Manual entries accept project-relative names, never absolute paths or escapes."""
    path = Path(name)
    if not name.strip() or path.anchor or ".." in path.parts or not path.name:
        raise ValueError("specify a project-relative file")
    return (project / path).resolve().relative_to(project.resolve()).as_posix()


def record(path: Path, state: dict, session: str, *, source: str, files: list[str],
           reason: str, impact: str, fingerprint: str = "") -> dict:
    """Caller holds the task lock. Never pass command text or a patch as metadata."""
    bucket = state["security_changes"]
    if state["status"] == "DONE" or (bucket.get("owner") and
                                     (not session or bucket["owner"] != digest(session))):
        raise ValueError("record findings in the active task owner's session")
    if any(not text.strip() or len(text) > 240 or len(text.splitlines()) != 1
           for text in (reason, impact)):
        raise ValueError("provide a short, single-line reason and impact without sensitive details")
    details = {"source": source, "files": sorted(set(files)),
               "reason": reason.strip(), "impact": impact.strip()}
    # The prefix deliberately cannot be parsed as a numbered human decision.
    code = "F-" + digest([state["task_id"], details, fingerprint])[:16]
    findings = bucket.setdefault("findings", {})
    if code not in findings:
        findings[code] = dict(details, id=code, recorded_at=utc_now())
        persist(path, state)
        append_event(path.parent / "timeline.ndjson", {
            "type": "finding_recorded", "task_id": state["task_id"], "finding_id": code,
            "source": source, "files": details["files"],
        })
    return findings[code]
