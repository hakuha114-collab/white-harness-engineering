#!/usr/bin/env python3
"""Run the configured White Harness review engine and persist evidence."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


HARNESS_ROOT = Path(__file__).resolve().parents[2]
if str(HARNESS_ROOT) not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT))

from runtime.review_engine import (  # noqa: E402
    detect_ocr_version,
    engine_required,
    load_review_config,
    resolve_ocr_executable,
    run_open_code_review,
    status_exit_code,
)


def parse_evidence(values: list[str]) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for value in values:
        kind, separator, path = value.partition("=")
        if not separator or not kind.strip() or not path.strip():
            raise ValueError(f"invalid --evidence value {value!r}; expected KIND=PATH")
        result.append((kind.strip(), path.strip()))
    return result


def default_task_id() -> str:
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"REVIEW-{now}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the automatic White Harness code review engine")
    parser.add_argument("--repo", default=".", help="repository to review")
    parser.add_argument("--task-id", default=None)
    parser.add_argument("--workflow", choices=["trivial", "normal", "feature", "high-risk"], default="normal")
    parser.add_argument("--from", dest="from_ref")
    parser.add_argument("--to", dest="to_ref")
    parser.add_argument("--commit")
    parser.add_argument("--spec")
    parser.add_argument("--security-review-requested", action="store_true",
                        help="use only for an explicit user request for a read-only security review")
    parser.add_argument("--evidence", action="append", default=[], metavar="KIND=PATH")
    parser.add_argument("--output-dir")
    parser.add_argument("--config")
    parser.add_argument("--preflight", action="store_true")
    return parser


def preflight(config_path: str | None) -> int:
    try:
        config = load_review_config(config_path)
        settings = config.get("open_code_review", {})
        executable = resolve_ocr_executable(str(settings.get("command", "auto")))
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "BLOCK", "message": str(exc)}, ensure_ascii=False, indent=2))
        return status_exit_code("BLOCK")
    if not executable:
        payload = {"status": "BLOCK", "message": "OpenCodeReview executable not found"}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return status_exit_code("BLOCK")
    try:
        version = detect_ocr_version(executable)
    except (OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "BLOCK", "message": str(exc)}, ensure_ascii=False, indent=2))
        return status_exit_code("BLOCK")
    expected = str(settings.get("expected_version", ""))
    status = "PASS" if version == expected else "WARN"
    payload = {
        "status": status,
        "engine": "open-code-review",
        "version": version,
        "expected_version": expected,
        "executable": str(executable),
        "llm_connectivity": "NOT_TESTED",
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return status_exit_code(status)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.preflight:
        return preflight(args.config)

    if not args.security_review_requested:
        # This CLI dispatches the external tool. The graph's independent review node performs the review.
        payload = {
            "status": "PASS",
            "engine": "builtin",
            "external_review": "skipped",
            "next_action": "read_only_clean_context_review",
            "message": "Review the requested behavior, correctness, regressions and tests. "
                       "Mention incidental security concerns as advice only.",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return status_exit_code("PASS")

    repo = Path(args.repo).resolve()
    config_path = args.config
    project_override = repo / ".white-harness" / "review-engines.yaml"
    if not config_path and project_override.is_file():
        config_path = str(project_override)
    try:
        config = load_review_config(config_path)
    except (OSError, ValueError) as exc:
        payload = {"status": "BLOCK", "engine": "open-code-review", "message": str(exc)}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return status_exit_code("BLOCK")
    if not engine_required(config, args.workflow, security_review_requested=args.security_review_requested):
        payload = {
            "status": "WARN",
            "engine": "builtin",
            "message": f"OpenCodeReview is not selected for {args.workflow}; use the built-in clean-context reviewer",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return status_exit_code("WARN")

    try:
        evidence, status = run_open_code_review(
            repo=repo,
            task_id=args.task_id or default_task_id(),
            workflow_id=args.workflow,
            security_review_requested=args.security_review_requested,
            from_ref=args.from_ref,
            to_ref=args.to_ref,
            commit=args.commit,
            spec=args.spec,
            evidence=parse_evidence(args.evidence),
            output_dir=args.output_dir,
            config_path=config_path,
        )
    except (OSError, ValueError) as exc:
        payload = {"status": "BLOCK", "engine": "open-code-review", "message": str(exc)}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return status_exit_code("BLOCK")

    evidence_path = Path(evidence["repository"]["root"]) / ".harness" / "features" / evidence["task_id"] / "evidence" / "review" / "review-evidence.json"
    if args.output_dir:
        evidence_path = Path(args.output_dir).resolve() / "review-evidence.json"
    payload = {
        "status": status,
        "engine": "open-code-review",
        "terminal_state": evidence["execution"]["terminal_state"],
        "fallback_required": evidence["execution"]["fallback_required"],
        "evidence": str(evidence_path),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return status_exit_code(status)


if __name__ == "__main__":
    sys.exit(main())
