from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from runtime.io import write_json
from runtime.review_engine import (
    OCR_MANIFEST_SCHEMA,
    REVIEW_EVIDENCE_SCHEMA,
    artifact_record,
    assess_review_evidence,
    build_ocr_command,
    existing_input_kinds,
    load_review_config,
    normalize_ocr_result,
    record_review_run,
    sanitize_ocr_output,
)
from runtime.state import ensure_feature_memory, load_state


class ReviewEngineTests(unittest.TestCase):
    def make_evidence(
        self,
        root: Path,
        *,
        workflow: str = "feature",
        terminal: str = "complete",
        severity: str | None = None,
        fallback: bool = False,
        exit_code: int = 0,
    ) -> dict:
        context_path = root / ".harness" / "review-input.json"
        background_path = root / ".harness" / "review-background.md"
        raw_path = root / ".harness" / "ocr-result.json"
        write_json(context_path, {"clean_context": True})
        background_path.write_text("clean review context", encoding="utf-8")
        write_json(raw_path, {"status": terminal})
        selected = [{"item_id": "item-1", "path": "src/example.py"}] if terminal != "skipped" else []
        completed = list(selected) if terminal == "complete" else []
        findings = []
        if severity:
            findings.append({"finding_id": "F-1", "status": "open", "severity": severity})
        return {
            "schema_version": REVIEW_EVIDENCE_SCHEMA,
            "task_id": "TEST-1",
            "workflow_id": workflow,
            "engine": {
                "id": "open-code-review",
                "version": "1.11.5",
                "expected_version": "1.11.5",
            },
            "repository": {
                "root": str(root),
                "source": {"mode": "workspace", "resolved_head": "abc", "source_artifact_sha256": "source-hash"},
            },
            "context": {
                "clean_context": True,
                "separate_process": True,
                "developer_history_inherited": False,
                "developer_reasoning_inherited": False,
                "input_kinds": ["spec", "style", "security", "test"],
            },
            "execution": {
                "terminal_state": terminal,
                "process_exit_code": exit_code,
                "attempts": [],
                "fallback_required": fallback,
            },
            "coverage": {
                "selected": selected,
                "selected_count": len(selected),
                "completed": completed,
                "completed_count": len(completed),
                "reused": [],
                "reused_count": 0,
                "failed": selected if terminal == "partial" else [],
                "failed_count": len(selected) if terminal == "partial" else 0,
                "waived": [],
                "waived_count": 0,
            },
            "findings": findings,
            "artifacts": {
                "review_input": artifact_record(root, context_path, "review_input"),
                "review_background": artifact_record(root, background_path, "review_background"),
                "ocr_result": artifact_record(root, raw_path, "ocr_result"),
            },
            "ocr_manifest": {
                "schema_version": OCR_MANIFEST_SCHEMA,
                "terminal_state": terminal,
                "repository": {"identity_sha256": "repo-hash"},
                "input": {
                    "mode": "workspace",
                    "resolved_head": "abc",
                    "source_artifact_sha256": "source-hash",
                },
            },
            "policy": {"required_input_kinds": ["spec", "style", "security", "test"]},
            "audit": {"model_thinking_persisted": False, "source_unchanged_during_review": True},
        }

    def test_complete_review_without_findings_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            status, _ = assess_review_evidence(self.make_evidence(Path(temp)))
            self.assertEqual(status, "PASS")

    def test_high_finding_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            status, _ = assess_review_evidence(self.make_evidence(Path(temp), severity="high"))
            self.assertEqual(status, "FAIL")

    def test_partial_feature_review_requires_warn_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            document = self.make_evidence(Path(temp), terminal="partial", fallback=True)
            status, _ = assess_review_evidence(document)
            self.assertEqual(status, "WARN")

    def test_partial_high_risk_review_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            document = self.make_evidence(Path(temp), workflow="high-risk", terminal="partial")
            status, _ = assess_review_evidence(document)
            self.assertEqual(status, "BLOCK")

    def test_model_thinking_is_not_persisted(self) -> None:
        sanitized = sanitize_ocr_output({
            "thinking": "private",
            "comments": [{"content": "authorization: Bearer abc.def.ghi", "thinking": "private"}],
        })
        self.assertNotIn("thinking", sanitized)
        self.assertNotIn("thinking", sanitized["comments"][0])
        self.assertNotIn("abc.def.ghi", sanitized["comments"][0]["content"])

    def test_command_is_standalone_and_read_only(self) -> None:
        command = build_ocr_command(
            Path("ocr"),
            Path("repo"),
            Path("result.json"),
            {
                "audience": "agent",
                "effort": "medium",
                "concurrency": 2,
                "timeout_minutes": 5,
                "max_tools": 50,
                "exclude_patterns": [".harness/**"],
            },
        )
        self.assertIn("review", command)
        self.assertNotIn("delegate", command)
        self.assertNotIn("fix", command)
        self.assertIn("--exclude", command)

    def test_review_run_is_recorded_in_task_state(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            ensure_feature_memory("TEST-1", "Review change", "feature", root=repo / ".harness")
            document = self.make_evidence(repo)
            evidence_path = repo / ".harness" / "features" / "TEST-1" / "evidence" / "review" / "review-evidence.json"
            write_json(evidence_path, document)

            record_review_run(repo=repo, task_id="TEST-1", document=document, evidence_path=evidence_path)

            state = load_state(repo / ".harness" / "features" / "TEST-1" / "state.json")
            self.assertEqual("complete", state["review_runs"][0]["status"])
            self.assertEqual("PASS", state["evidence"]["review-engine"]["status"])

    def test_project_config_is_merged_with_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            override = Path(temp) / "review.json"
            write_json(override, {"automatic": False})
            config = load_review_config(override)
            self.assertFalse(config["automatic"])
            self.assertEqual("1.11.5", config["open_code_review"]["expected_version"])

    def test_missing_input_does_not_count_as_evidence(self) -> None:
        context = {
            "inputs": [
                {"kind": "spec", "exists": True, "sha256": "abc"},
                {"kind": "test", "exists": False},
            ]
        }
        self.assertEqual({"spec"}, existing_input_kinds(context))

    def test_upstream_manifest_is_normalized_and_assessed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            context_path = repo / ".harness" / "review-input.json"
            background_path = repo / ".harness" / "review-background.md"
            raw_path = repo / ".harness" / "ocr-result.json"
            context = {
                "source": {
                    "mode": "workspace",
                    "resolved_head": "abc",
                    "source_artifact_sha256": "white-harness-hash",
                },
                "inputs": [
                    {"kind": kind, "exists": True, "sha256": kind}
                    for kind in ["spec", "style", "security", "test"]
                ],
            }
            write_json(context_path, context)
            background_path.write_text("clean", encoding="utf-8")
            raw = {
                "status": "complete",
                "session_id": "session-1",
                "comments": [],
                "summary": {"total_tokens": 12},
                "manifest": {
                    "schema_version": OCR_MANIFEST_SCHEMA,
                    "run_id": "session-1",
                    "operation": "review",
                    "terminal_state": "complete",
                    "repository": {"identity_sha256": "repo-hash"},
                    "input": {
                        "mode": "workspace",
                        "resolved_head": "abc",
                        "source_artifact_sha256": "ocr-hash",
                    },
                    "coverage": {
                        "selected": [{"item_id": "one", "path": "src/a.py"}],
                        "completed": [{"item_id": "one", "path": "src/a.py"}],
                        "reused": [],
                        "failed": [],
                        "waived": [],
                    },
                },
            }
            write_json(raw_path, raw)
            document = normalize_ocr_result(
                raw,
                repo=repo,
                task_id="TEST-1",
                workflow_id="feature",
                engine_version="1.11.5",
                expected_version="1.11.5",
                context=context,
                context_path=context_path,
                background_path=background_path,
                raw_path=raw_path,
                attempts=[{"exit_code": 0}],
                required_inputs=["spec", "style", "security", "test"],
                source_unchanged=True,
            )
            status, _ = assess_review_evidence(document)
            self.assertEqual("PASS", status)


if __name__ == "__main__":
    unittest.main()
