"""OpenCodeReview adapter and normalized review-evidence contract."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterable

from .io import load_json_yaml, utc_now, write_json
from .status import STATUS_EXIT_CODES, worst_status


REVIEW_EVIDENCE_SCHEMA = "white-harness.review-evidence/v1"
OCR_MANIFEST_SCHEMA = "ocr.run-manifest/v1"
HARNESS_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = HARNESS_ROOT / "config" / "review-engines.yaml"
SECRET_KEYS = {
    "api_key",
    "auth_token",
    "authorization",
    "password",
    "reasoning_content",
    "thinking",
    "token",
}
TERMINAL_STATES = {"complete", "partial", "failed", "skipped", "unavailable"}


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_review_config(path: str | Path | None = None) -> dict[str, Any]:
    base = load_json_yaml(DEFAULT_CONFIG)
    if not path or Path(path).resolve() == DEFAULT_CONFIG.resolve():
        return base

    def merge(current: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
        result = dict(current)
        for key, value in override.items():
            if isinstance(value, dict) and isinstance(result.get(key), dict):
                result[key] = merge(result[key], value)
            else:
                result[key] = value
        return result

    override = load_json_yaml(Path(path))
    if not isinstance(override, dict):
        raise ValueError("review engine configuration must be an object")
    return merge(base, override)


def engine_required(
    config: dict[str, Any], workflow_id: str, *, security_review_requested: bool = False
) -> bool:
    # The pinned CLI has no verified business-only review mode. Use the built-in reviewer for that scope.
    return bool(
        security_review_requested
        and config.get("automatic")
        and config.get("default_engine") == "open-code-review"
        and workflow_id in config.get("enabled_workflows", [])
        and config.get("open_code_review", {}).get("enabled")
    )


def fallback_status(config: dict[str, Any], workflow_id: str) -> str:
    return "BLOCK" if config.get("fallback", {}).get(workflow_id) == "block" else "WARN"


def required_input_kinds(
    config: dict[str, Any], workflow_id: str, *, security_review_requested: bool = False
) -> list[str]:
    configured = config.get("required_context_evidence", {}).get(workflow_id, [])
    kinds = [kind for kind in configured if kind != "security"]
    if security_review_requested:
        kinds.append("security")
    return kinds


def external_transmission_approved(config: dict[str, Any]) -> bool:
    security = config.get("security", {})
    approval = security.get("approval", {})
    return bool(
        security.get("external_code_transmission_approved")
        and approval.get("status") == "APPROVED"
        and approval.get("scope")
    )


def resolve_ocr_executable(command: str | None = None) -> Path | None:
    if command and command != "auto":
        explicit = Path(command).expanduser()
        if explicit.is_file():
            return explicit.resolve()
        found = shutil.which(command)
        return Path(found).resolve() if found else None

    found = shutil.which("ocr")
    if found and Path(found).suffix.lower() not in {".cmd", ".bat", ".ps1"}:
        return Path(found).resolve()

    appdata = os.environ.get("APPDATA")
    if appdata:
        npm_root = Path(appdata) / "npm" / "node_modules" / "@alibaba-group"
        arch_names = ["ocr-win32-x64", "ocr-win32-arm64"]
        for package in arch_names:
            candidate = npm_root / package / "bin" / "opencodereview.exe"
            if candidate.is_file():
                return candidate.resolve()
    return None


def detect_ocr_version(executable: Path) -> str:
    result = subprocess.run(
        [str(executable), "version"],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    match = re.search(r"\bv?(\d+\.\d+\.\d+)\b", result.stdout + result.stderr)
    return match.group(1) if match else "unknown"


def _git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        capture_output=True,
    )
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(message or f"git {' '.join(args)} failed")
    return result.stdout


def _resolve_ref(repo: Path, ref: str) -> str:
    return _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").decode().strip()


def _is_excluded(relative: str, excludes: Iterable[str]) -> bool:
    normalized = relative.replace("\\", "/").strip("/")
    return any(
        normalized == prefix.replace("\\", "/").strip("/")
        or normalized.startswith(prefix.replace("\\", "/").strip("/") + "/")
        for prefix in excludes
    )


def _workspace_fingerprint(repo: Path, excludes: Iterable[str] = ()) -> str:
    excluded = list(excludes)
    pathspecs = ["--", "."]
    for prefix in excluded:
        normalized = prefix.replace("\\", "/").strip("/")
        pathspecs.extend([f":(exclude){normalized}", f":(exclude){normalized}/**"])
    payload = bytearray(_git(repo, "diff", "--binary", "HEAD", *pathspecs))
    untracked = _git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    for raw_path in filter(None, untracked.split(b"\0")):
        relative = raw_path.decode("utf-8", errors="surrogateescape")
        if _is_excluded(relative, excluded):
            continue
        target = (repo / relative).resolve()
        try:
            target.relative_to(repo)
        except ValueError as exc:
            raise ValueError(f"untracked path escapes repository: {relative}") from exc
        payload.extend(raw_path)
        payload.extend(b"\0")
        if target.is_file():
            payload.extend(target.read_bytes())
    return sha256_bytes(bytes(payload))


def source_identity(
    repo: Path,
    *,
    from_ref: str | None = None,
    to_ref: str | None = None,
    commit: str | None = None,
    workspace_excludes: Iterable[str] = (),
) -> dict[str, Any]:
    if commit:
        head = _resolve_ref(repo, commit)
        base = _resolve_ref(repo, f"{head}^")
        diff = _git(repo, "diff", "--binary", base, head)
        return {
            "mode": "commit",
            "requested_commit": commit,
            "resolved_base": base,
            "resolved_head": head,
            "source_artifact_sha256": sha256_bytes(diff),
        }
    if from_ref or to_ref:
        if not from_ref or not to_ref:
            raise ValueError("--from and --to must be supplied together")
        head = _resolve_ref(repo, to_ref)
        base = _git(repo, "merge-base", from_ref, head).decode().strip()
        diff = _git(repo, "diff", "--binary", base, head)
        return {
            "mode": "range",
            "requested_from": from_ref,
            "requested_to": to_ref,
            "resolved_base": base,
            "resolved_head": head,
            "source_artifact_sha256": sha256_bytes(diff),
        }
    return {
        "mode": "workspace",
        "resolved_head": _resolve_ref(repo, "HEAD"),
        "source_artifact_sha256": _workspace_fingerprint(repo, workspace_excludes),
    }


def _inside_repo(repo: Path, value: str | Path) -> Path:
    path = Path(value)
    target = (repo / path).resolve() if not path.is_absolute() else path.resolve()
    try:
        target.relative_to(repo)
    except ValueError as exc:
        raise ValueError(f"review input must stay inside repository: {value}") from exc
    return target


def artifact_record(repo: Path, value: str | Path, kind: str) -> dict[str, Any]:
    path = _inside_repo(repo, value)
    record: dict[str, Any] = {
        "kind": kind,
        "path": path.relative_to(repo).as_posix(),
        "exists": path.is_file(),
    }
    if path.is_file():
        record["sha256"] = sha256_file(path)
        record["bytes"] = path.stat().st_size
    return record


def build_review_context(
    repo: Path,
    task_id: str,
    workflow_id: str,
    *,
    from_ref: str | None = None,
    to_ref: str | None = None,
    commit: str | None = None,
    spec: str | Path | None = None,
    evidence: Iterable[tuple[str, str | Path]] = (),
    workspace_excludes: Iterable[str] = (),
) -> dict[str, Any]:
    inputs: list[dict[str, Any]] = []
    if spec:
        inputs.append(artifact_record(repo, spec, "spec"))
    inputs.extend(artifact_record(repo, path, kind) for kind, path in evidence)
    return {
        "schema_version": "white-harness.review-input/v1",
        "task_id": task_id,
        "workflow_id": workflow_id,
        "created_at": utc_now(),
        "clean_context": {
            "separate_process": True,
            "developer_history_inherited": False,
            "developer_reasoning_inherited": False,
            "delegate_mode": False,
            "auto_fix": False,
        },
        "source": source_identity(
            repo,
            from_ref=from_ref,
            to_ref=to_ref,
            commit=commit,
            workspace_excludes=workspace_excludes,
        ),
        "inputs": inputs,
    }


def existing_input_kinds(context: dict[str, Any]) -> set[str]:
    return {
        str(item.get("kind"))
        for item in context.get("inputs", [])
        if isinstance(item, dict) and item.get("exists") and item.get("sha256")
    }


def write_review_background(
    repo: Path,
    context: dict[str, Any],
    target: Path,
    *,
    max_bytes: int,
) -> None:
    sections = [
        "# White Harness Clean Review Context\n",
        f"Task: {context['task_id']}\nWorkflow: {context['workflow_id']}\n",
        "Use this context only as requirements and deterministic gate evidence. Review the repository diff independently.\n",
    ]
    if context.get("security_review_requested"):
        sections.append("Perform the requested read-only security review within the user's stated scope. Report findings for the user's decision. Do not implement fixes.\n")
    remaining = max_bytes
    for item in context.get("inputs", []):
        if not isinstance(item, dict) or not item.get("exists"):
            continue
        source = _inside_repo(repo, str(item["path"]))
        with source.open("rb") as stream:
            raw = stream.read(max(remaining, 0) + 1)
        clipped = raw[:max(remaining, 0)]
        content = clipped.decode("utf-8", errors="replace")
        sections.append(
            f"\n## {item.get('kind', 'evidence')}: {item['path']}\n"
            f"SHA-256: `{item.get('sha256', '')}`\n\n```text\n{content}\n```\n"
        )
        remaining -= len(clipped)
        if source.stat().st_size > len(clipped) or remaining <= 0:
            sections.append("\nContext byte limit reached; remaining content was not transmitted.\n")
            break
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("".join(sections), encoding="utf-8")


def sanitize_ocr_output(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: sanitize_ocr_output(item)
            for key, item in value.items()
            if key.lower() not in SECRET_KEYS
        }
    if isinstance(value, list):
        return [sanitize_ocr_output(item) for item in value]
    if isinstance(value, str):
        return redact_secret_text(value)
    return value


def redact_secret_text(value: str) -> str:
    result = re.sub(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)[^/\s:@]+(?::[^/\s@]+)?@", r"\1[REDACTED]@", value)
    result = re.sub(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+", r"\1 [REDACTED]", result)
    result = re.sub(
        r"(?i)\b(api[_-]?key|auth[_-]?token|authorization|password|secret)\b(\s*[:=]\s*)\S+",
        r"\1\2[REDACTED]",
        result,
    )
    return result


def sanitize_diagnostic(value: str) -> str:
    return redact_secret_text(value)[-4000:]


def _coverage(manifest: dict[str, Any]) -> dict[str, Any]:
    source = manifest.get("coverage", {}) if isinstance(manifest, dict) else {}
    result: dict[str, Any] = {}
    for name in ["selected", "completed", "reused", "failed", "waived"]:
        items = source.get(name, []) if isinstance(source, dict) else []
        result[name] = items if isinstance(items, list) else []
        result[f"{name}_count"] = len(result[name])
    return result


def _finding(comment: dict[str, Any]) -> dict[str, Any]:
    path = str(comment.get("path", ""))
    start = int(comment.get("start_line") or 0)
    end = int(comment.get("end_line") or 0)
    content = str(comment.get("content", ""))
    finding_id = sha256_bytes(f"{path}\0{start}\0{end}\0{content}".encode("utf-8"))[:16]
    return {
        "finding_id": finding_id,
        "status": "open",
        "severity": str(comment.get("severity", "unknown")).lower(),
        "category": str(comment.get("category", "other")).lower(),
        "path": path,
        "start_line": start,
        "end_line": end,
        "message": content,
        "suggestion_code": comment.get("suggestion_code", ""),
        "existing_code": comment.get("existing_code", ""),
    }


def _artifact_from_path(repo: Path, path: Path, kind: str) -> dict[str, Any]:
    return artifact_record(repo, path, kind)


def normalize_ocr_result(
    raw: dict[str, Any],
    *,
    repo: Path,
    task_id: str,
    workflow_id: str,
    engine_version: str,
    expected_version: str,
    context: dict[str, Any],
    context_path: Path,
    background_path: Path,
    raw_path: Path,
    attempts: list[dict[str, Any]],
    required_inputs: list[str],
    fallback_required: bool = False,
    source_unchanged: bool = True,
) -> dict[str, Any]:
    manifest = raw.get("manifest") if isinstance(raw.get("manifest"), dict) else {}
    terminal_state = str(manifest.get("terminal_state") or raw.get("status") or "failed").lower()
    if terminal_state not in TERMINAL_STATES:
        terminal_state = "failed"
    comments = raw.get("comments", [])
    findings = [_finding(item) for item in comments if isinstance(item, dict)] if isinstance(comments, list) else []
    return {
        "schema_version": REVIEW_EVIDENCE_SCHEMA,
        "task_id": task_id,
        "workflow_id": workflow_id,
        "engine": {
            "id": "open-code-review",
            "version": engine_version,
            "expected_version": expected_version,
        },
        "repository": {
            "root": str(repo),
            "source": context["source"],
        },
        "context": {
            "clean_context": True,
            "separate_process": True,
            "developer_history_inherited": False,
            "developer_reasoning_inherited": False,
            "input_count": len(context.get("inputs", [])),
            "input_kinds": sorted(existing_input_kinds(context)),
        },
        "execution": {
            "terminal_state": terminal_state,
            "process_exit_code": int(attempts[-1].get("exit_code", 1)) if attempts else 1,
            "session_id": raw.get("session_id", ""),
            "trace_id": raw.get("trace_id", ""),
            "attempts": attempts,
            "fallback_required": fallback_required,
        },
        "coverage": _coverage(manifest),
        "findings": findings,
        "warnings": raw.get("warnings", []),
        "budget": raw.get("summary", {}),
        "ocr_manifest": manifest,
        "policy": {"required_input_kinds": required_inputs},
        "artifacts": {
            "review_input": _artifact_from_path(repo, context_path, "review_input"),
            "review_background": _artifact_from_path(repo, background_path, "review_background"),
            "ocr_result": _artifact_from_path(repo, raw_path, "ocr_result"),
        },
        "audit": {
            "created_at": utc_now(),
            "model_thinking_persisted": False,
            "source_unchanged_during_review": source_unchanged,
        },
    }


def unavailable_evidence(
    *,
    repo: Path,
    task_id: str,
    workflow_id: str,
    expected_version: str,
    context: dict[str, Any],
    context_path: Path,
    reason: str,
    required_inputs: list[str],
    failure_status: str,
) -> dict[str, Any]:
    return {
        "schema_version": REVIEW_EVIDENCE_SCHEMA,
        "task_id": task_id,
        "workflow_id": workflow_id,
        "engine": {"id": "open-code-review", "version": "unavailable", "expected_version": expected_version},
        "repository": {"root": str(repo), "source": context["source"]},
        "context": {
            "clean_context": True,
            "separate_process": True,
            "developer_history_inherited": False,
            "developer_reasoning_inherited": False,
            "input_count": len(context.get("inputs", [])),
            "input_kinds": sorted(existing_input_kinds(context)),
        },
        "execution": {
            "terminal_state": "unavailable",
            "process_exit_code": 1,
            "attempts": [],
            "fallback_required": failure_status == "WARN",
            "failure_status": failure_status,
            "reason": reason,
        },
        "coverage": {f"{name}_count": 0 for name in ["selected", "completed", "reused", "failed", "waived"]},
        "findings": [],
        "warnings": [reason],
        "budget": {},
        "ocr_manifest": {},
        "policy": {"required_input_kinds": required_inputs},
        "artifacts": {"review_input": _artifact_from_path(repo, context_path, "review_input")},
        "audit": {
            "created_at": utc_now(),
            "model_thinking_persisted": False,
            "source_unchanged_during_review": True,
        },
    }


def record_review_run(
    *,
    repo: Path,
    task_id: str,
    document: dict[str, Any],
    evidence_path: Path,
) -> None:
    """Append a review summary to TaskState when feature memory exists."""
    from .state import feature_state_path
    state_path = feature_state_path(repo / ".harness" / "features" / task_id)
    if not state_path.is_file():
        return

    from .state import load_state, save_state
    from .trace import append_event

    state = load_state(state_path)
    execution = document.get("execution", {})
    engine = document.get("engine", {})
    record = {
        "engine": str(engine.get("id", "open-code-review")),
        "version": str(engine.get("version", "unknown")),
        "status": str(execution.get("terminal_state", "failed")),
        "session_id": str(execution.get("session_id", "")),
        "evidence": evidence_path.relative_to(repo).as_posix(),
        "attempts": len(execution.get("attempts", [])),
    }
    state.setdefault("review_runs", []).append(record)
    state.setdefault("evidence", {})["review-engine"] = {
        "path": record["evidence"],
        "sha256": sha256_file(evidence_path),
        "status": assess_review_evidence(document)[0],
    }
    save_state(state_path, state)
    timeline = (state_path.parent / state.get("audit", {}).get("trace", "timeline.ndjson")).resolve()
    try:
        timeline.relative_to(state_path.parent.resolve())
    except ValueError:
        timeline = state_path.parent / "timeline.ndjson"
    append_event(
        timeline,
        {
            "type": "review_engine",
            "task_id": task_id,
            "engine": record["engine"],
            "version": record["version"],
            "status": record["status"],
            "evidence": record["evidence"],
        },
    )


def build_ocr_command(
    executable: Path,
    repo: Path,
    output: Path,
    settings: dict[str, Any],
    *,
    from_ref: str | None = None,
    to_ref: str | None = None,
    commit: str | None = None,
    spec: Path | None = None,
    resume: str | None = None,
) -> list[str]:
    command = [
        str(executable),
        "review",
        "--audience", str(settings.get("audience", "agent")),
        "--format", "json",
        "--output", str(output),
        "--repo", str(repo),
        "--effort", str(settings.get("effort", "medium")),
        "--concurrency", str(settings.get("concurrency", 8)),
        "--timeout", str(settings.get("timeout_minutes", 15)),
        "--max-tools", str(settings.get("max_tools", 100)),
    ]
    for flag, key in [("--max-tokens", "max_tokens"), ("--max-tokens-budget", "max_tokens_budget")]:
        value = int(settings.get(key, 0))
        if value > 0:
            command.extend([flag, str(value)])
    if commit:
        command.extend(["--commit", commit])
    elif from_ref and to_ref:
        command.extend(["--from", from_ref, "--to", to_ref])
    if spec:
        command.extend(["--background-file", str(spec)])
    rule_file = str(settings.get("rule_file", "")).strip()
    if rule_file:
        command.extend(["--rule", str(_inside_repo(repo, rule_file))])
    if resume:
        command.extend(["--resume", resume])
    excludes = settings.get("exclude_patterns", [])
    if excludes:
        command.extend(["--exclude", ",".join(str(value) for value in excludes)])
    return command


def _artifact_path(repo: Path, record: dict[str, Any]) -> Path:
    path = Path(str(record.get("path", "")))
    return (repo / path).resolve() if not path.is_absolute() else path.resolve()


def assess_review_evidence(document: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []

    def check(name: str, passed: bool, failure: str, *, fail_status: str = "BLOCK") -> None:
        checks.append({
            "name": name,
            "status": "PASS" if passed else fail_status,
            "message": "verified" if passed else failure,
        })

    check("review_schema", document.get("schema_version") == REVIEW_EVIDENCE_SCHEMA, "unknown review evidence schema")
    context = document.get("context", {})
    clean = bool(
        context.get("clean_context")
        and context.get("separate_process")
        and not context.get("developer_history_inherited")
        and not context.get("developer_reasoning_inherited")
    )
    check("clean_context", clean, "review context is not isolated")
    actual_input_kinds = set(context.get("input_kinds", []))
    required_inputs = set(document.get("policy", {}).get("required_input_kinds", []))
    check(
        "required_context_evidence",
        required_inputs.issubset(actual_input_kinds),
        f"missing context evidence: {', '.join(sorted(required_inputs - actual_input_kinds))}",
        fail_status="FAIL",
    )

    execution = document.get("execution", {})
    terminal = str(execution.get("terminal_state", "failed"))
    fallback = bool(execution.get("fallback_required"))
    workflow = str(document.get("workflow_id", "normal"))
    terminal_ok = terminal in {"complete", "skipped"}
    configured_failure_status = str(execution.get("failure_status", "")).upper()
    terminal_status = configured_failure_status if configured_failure_status in STATUS_EXIT_CODES else (
        "WARN" if fallback and workflow != "high-risk" else "BLOCK"
    )
    check("review_complete", terminal_ok, f"review terminal state is {terminal}", fail_status=terminal_status)
    process_ok = int(execution.get("process_exit_code", 1)) == 0
    check("review_process", process_ok, "OpenCodeReview process did not exit cleanly", fail_status=terminal_status)

    coverage = document.get("coverage", {})
    selected = int(coverage.get("selected_count", 0))
    completed = int(coverage.get("completed_count", 0))
    reused = int(coverage.get("reused_count", 0))
    failed = int(coverage.get("failed_count", 0))
    waived = int(coverage.get("waived_count", 0))
    coverage_ok = terminal == "skipped" and selected == 0
    coverage_ok = coverage_ok or (
        terminal == "complete"
        and failed == 0
        and waived == 0
        and selected == completed + reused
    )
    check("coverage_complete", coverage_ok, "selected items are not completely reviewed", fail_status=terminal_status)

    manifest = document.get("ocr_manifest", {})
    manifest_ok = terminal in {"skipped", "unavailable"} or manifest.get("schema_version") == OCR_MANIFEST_SCHEMA
    check("ocr_manifest_schema", manifest_ok, "OCR run manifest is missing or unsupported", fail_status=terminal_status)

    source = document.get("repository", {}).get("source", {})
    manifest_input = manifest.get("input", {}) if isinstance(manifest, dict) else {}
    identity_keys = ["mode", "resolved_base", "resolved_head"]
    input_bound = terminal in {"skipped", "unavailable"} or all(
        not source.get(key) or source.get(key) == manifest_input.get(key)
        for key in identity_keys
    )
    input_bound = bool(input_bound and (
        terminal in {"skipped", "unavailable"} or manifest_input.get("source_artifact_sha256")
    ))
    check("review_input_binding", input_bound, "OCR manifest does not match the frozen review input")
    repository_bound = terminal in {"skipped", "unavailable"} or bool(
        manifest.get("repository", {}).get("identity_sha256")
    )
    check("review_repository_binding", repository_bound, "OCR manifest has no repository identity")
    source_unchanged = bool(document.get("audit", {}).get("source_unchanged_during_review"))
    check("review_source_unchanged", source_unchanged, "review source changed during OpenCodeReview execution")

    engine = document.get("engine", {})
    version_matches = engine.get("version") == engine.get("expected_version")
    checks.append({
        "name": "review_engine_version",
        "status": "PASS" if version_matches else "WARN",
        "message": "verified" if version_matches else "installed OCR version differs from the configured pin",
    })

    if terminal == "complete":
        selected_ids = {str(item.get("item_id")) for item in coverage.get("selected", []) if isinstance(item, dict)}
        outcome_ids = {
            str(item.get("item_id"))
            for name in ["completed", "reused", "failed", "waived"]
            for item in coverage.get(name, [])
            if isinstance(item, dict)
        }
        check("coverage_identity", selected_ids == outcome_ids, "coverage item identities do not reconcile")

    repo = Path(str(document.get("repository", {}).get("root", "."))).resolve()
    artifacts = document.get("artifacts", {})
    required_artifacts = (
        {"review_input"}
        if terminal == "unavailable"
        else {"review_input", "review_background", "ocr_result"}
    )
    check("required_artifacts", required_artifacts.issubset(artifacts), "required review artifacts are missing")
    for name, record in artifacts.items():
        if not isinstance(record, dict):
            check(f"artifact_{name}", False, "artifact record is invalid")
            continue
        path = _artifact_path(repo, record)
        try:
            path.relative_to(repo)
            inside = True
        except ValueError:
            inside = False
        valid = inside and path.is_file() and record.get("sha256") == sha256_file(path)
        check(f"artifact_{name}", valid, "artifact missing, outside repository, or hash mismatch")

    severities = [
        str(item.get("severity", "unknown")).lower()
        for item in document.get("findings", [])
        if isinstance(item, dict) and item.get("status", "open") == "open"
    ]
    if any(value in {"critical", "high", "unknown"} for value in severities):
        finding_status = "FAIL"
    elif "medium" in severities:
        finding_status = "WARN"
    else:
        finding_status = "PASS"
    checks.append({
        "name": "blocking_findings",
        "status": finding_status,
        "message": f"open severities: {', '.join(sorted(set(severities))) or 'none'}",
    })
    return worst_status([item["status"] for item in checks]), checks


def run_open_code_review(
    *,
    repo: str | Path,
    task_id: str,
    workflow_id: str,
    from_ref: str | None = None,
    to_ref: str | None = None,
    commit: str | None = None,
    spec: str | Path | None = None,
    evidence: Iterable[tuple[str, str | Path]] = (),
    output_dir: str | Path | None = None,
    config_path: str | Path | None = None,
    security_review_requested: bool = False,
) -> tuple[dict[str, Any], str]:
    repository = Path(repo).resolve()
    config = load_review_config(config_path)
    if not engine_required(config, workflow_id, security_review_requested=security_review_requested):
        raise ValueError("external review is not selected for this task's review scope")
    settings = config.get("open_code_review", {})
    destination = Path(output_dir).resolve() if output_dir else repository / ".harness" / "features" / task_id / "evidence" / "review"
    try:
        destination_relative_path = destination.relative_to(repository)
    except ValueError as exc:
        raise ValueError("review output directory must stay inside repository") from exc
    if not destination_relative_path.parts or destination_relative_path.parts[0] != ".harness":
        raise ValueError("review output directory must be under the repository .harness directory")
    destination_relative = destination_relative_path.as_posix()
    workspace_excludes = list(settings.get("source_exclude_paths", [".harness", ".white-harness"]))
    workspace_excludes.append(destination_relative)
    destination.mkdir(parents=True, exist_ok=True)
    context_path = destination / "review-input.json"
    background_path = destination / "review-background.md"
    evidence_path = destination / "review-evidence.json"
    context = build_review_context(
        repository,
        task_id,
        workflow_id,
        from_ref=from_ref,
        to_ref=to_ref,
        commit=commit,
        spec=spec,
        evidence=evidence,
        workspace_excludes=workspace_excludes,
    )
    context["security_review_requested"] = security_review_requested
    write_json(context_path, context)
    expected_version = str(settings.get("expected_version", ""))
    required_inputs = required_input_kinds(config, workflow_id, security_review_requested=security_review_requested)
    missing_inputs = sorted(set(required_inputs) - existing_input_kinds(context))
    if missing_inputs:
        document = unavailable_evidence(
            repo=repository,
            task_id=task_id,
            workflow_id=workflow_id,
            expected_version=expected_version,
            context=context,
            context_path=context_path,
            reason=f"required review evidence is missing: {', '.join(missing_inputs)}",
            required_inputs=required_inputs,
            failure_status="FAIL",
        )
        write_json(evidence_path, document)
        record_review_run(
            repo=repository,
            task_id=task_id,
            document=document,
            evidence_path=evidence_path,
        )
        return document, "FAIL"

    if not external_transmission_approved(config):
        document = unavailable_evidence(
            repo=repository,
            task_id=task_id,
            workflow_id=workflow_id,
            expected_version=expected_version,
            context=context,
            context_path=context_path,
            reason="external code transmission has no approved provider scope",
            required_inputs=required_inputs,
            failure_status="BLOCK",
        )
        write_json(evidence_path, document)
        record_review_run(
            repo=repository,
            task_id=task_id,
            document=document,
            evidence_path=evidence_path,
        )
        return document, "BLOCK"

    write_review_background(
        repository,
        context,
        background_path,
        max_bytes=int(settings.get("max_context_bytes", 1048576)),
    )
    context["review_background"] = artifact_record(repository, background_path, "review_background")
    write_json(context_path, context)
    executable = resolve_ocr_executable(str(settings.get("command", "auto")))
    if not executable:
        failure_status = fallback_status(config, workflow_id)
        document = unavailable_evidence(
            repo=repository,
            task_id=task_id,
            workflow_id=workflow_id,
            expected_version=expected_version,
            context=context,
            context_path=context_path,
            reason="OpenCodeReview executable is not available",
            required_inputs=required_inputs,
            failure_status=failure_status,
        )
        write_json(evidence_path, document)
        record_review_run(
            repo=repository,
            task_id=task_id,
            document=document,
            evidence_path=evidence_path,
        )
        return document, failure_status

    engine_version = detect_ocr_version(executable)
    max_resume = int(settings.get("max_resume_attempts", 2))
    run_settings = dict(settings)
    run_settings["exclude_patterns"] = list(settings.get("exclude_patterns", [])) + [f"{destination_relative}/**"]
    attempts: list[dict[str, Any]] = []
    final_raw: dict[str, Any] | None = None
    resume: str | None = None
    process_timeout = int(settings.get("process_timeout_minutes", 60)) * 60

    for attempt_number in range(1, max_resume + 2):
        attempt_path = destination / f"ocr-result.attempt-{attempt_number}.json"
        command = build_ocr_command(
            executable,
            repository,
            attempt_path,
            run_settings,
            from_ref=from_ref,
            to_ref=to_ref,
            commit=commit,
            spec=background_path,
            resume=resume,
        )
        env = os.environ.copy()
        env["OCR_NO_UPDATE"] = "1"
        try:
            result = subprocess.run(
                command,
                cwd=repository,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=process_timeout,
            )
            exit_code = result.returncode
            stderr = sanitize_diagnostic(result.stderr.strip())
        except subprocess.TimeoutExpired:
            exit_code = 124
            stderr = f"OpenCodeReview exceeded {process_timeout} seconds"
        except OSError as exc:
            exit_code = 1
            stderr = sanitize_diagnostic(str(exc))

        raw: dict[str, Any] = {}
        max_output_bytes = int(settings.get("max_output_bytes", 10485760))
        if attempt_path.is_file() and attempt_path.stat().st_size <= max_output_bytes:
            try:
                raw = json.loads(attempt_path.read_text(encoding="utf-8-sig"))
            except json.JSONDecodeError:
                stderr = (stderr + "; malformed OCR JSON").strip("; ")
        elif attempt_path.is_file():
            stderr = (stderr + f"; OCR JSON exceeds {max_output_bytes} bytes").strip("; ")
        raw = sanitize_ocr_output(raw)
        write_json(attempt_path, raw)
        attempts.append({
            "number": attempt_number,
            "exit_code": exit_code,
            "session_id": raw.get("session_id", ""),
            "terminal_state": raw.get("manifest", {}).get("terminal_state", raw.get("status", "failed")),
            "diagnostic": stderr,
            "artifact": attempt_path.relative_to(repository).as_posix(),
        })
        final_raw = raw
        terminal = str(raw.get("manifest", {}).get("terminal_state", raw.get("status", "failed"))).lower()
        session_id = str(raw.get("session_id", ""))
        can_resume = terminal == "partial" and session_id and context["source"]["mode"] in {"range", "commit"}
        if can_resume and attempt_number <= max_resume:
            resume = session_id
            continue
        break

    raw_path = destination / "ocr-result.json"
    write_json(raw_path, final_raw or {})
    terminal = str((final_raw or {}).get("manifest", {}).get("terminal_state", (final_raw or {}).get("status", "failed"))).lower()
    process_ok = bool(attempts and int(attempts[-1].get("exit_code", 1)) == 0)
    review_completed = terminal in {"complete", "skipped"} and process_ok
    fallback_required = not review_completed and workflow_id != "high-risk"
    try:
        source_unchanged = context["source"] == source_identity(
            repository,
            from_ref=from_ref,
            to_ref=to_ref,
            commit=commit,
            workspace_excludes=workspace_excludes,
        )
    except (OSError, ValueError):
        source_unchanged = False
    document = normalize_ocr_result(
        final_raw or {},
        repo=repository,
        task_id=task_id,
        workflow_id=workflow_id,
        engine_version=engine_version,
        expected_version=expected_version,
        context=context,
        context_path=context_path,
        background_path=background_path,
        raw_path=raw_path,
        attempts=attempts,
        required_inputs=required_inputs,
        fallback_required=fallback_required,
        source_unchanged=source_unchanged,
    )
    if engine_version != expected_version:
        document.setdefault("warnings", []).append(
            f"OCR version {engine_version} differs from pinned version {expected_version}"
        )
    write_json(evidence_path, document)
    record_review_run(
        repo=repository,
        task_id=task_id,
        document=document,
        evidence_path=evidence_path,
    )
    execution_status, _ = assess_review_evidence(document)
    return document, execution_status


def status_exit_code(status: str) -> int:
    return STATUS_EXIT_CODES[status]
