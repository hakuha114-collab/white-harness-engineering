"""Recording an observation must never change the approval or dispatch path."""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from runtime.advance import advance
from runtime.approval import parse_answer, status_report
from runtime.codex import policy
from runtime.findings import record, relative_file
from runtime.security_changes import EFFECT, digest, prepare, require_authorization
from runtime.state import load_state, new_task_state, save_state
from scripts.harness_runtime import build_parser


class FindingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / ".harness/features/example/state.json"
        self.state = new_task_state("example", "export", "normal")
        self.state["current_node"] = "implement"
        prepare(self.state, self.root, [])
        self.state["security_changes"]["owner"] = digest("owner")
        save_state(self.path, self.state)

    def cli(self, *args, session="owner", cwd=None):
        command = build_parser().parse_args(args)
        output = StringIO()
        with patch.dict(os.environ, CODEX_THREAD_ID=session), redirect_stdout(output), \
                patch.object(Path, "cwd", return_value=cwd or self.root):
            command.func(command)
        return json.loads(output.getvalue())

    def test_record_status_and_advance_without_prompt(self):
        self.assertEqual({}, self.cli("approval-status", str(self.path))["findings"])
        args = ("record-finding", str(self.path), "--file", "src/export.py",
                "--reason", "Potential IP restriction", "--impact", "May reject internal calls")
        item = self.cli(*args)
        self.assertEqual(item, self.cli(*args, "--file", "./src/export.py"))
        self.assertEqual(["src/export.py"], item["files"])
        self.assertIsNone(parse_answer("同意安全变更 " + item["id"]))
        report = self.cli("approval-status", str(self.path))
        self.assertEqual({item["id"]: item}, report["findings"])
        self.assertEqual({}, report["security"])
        self.assertIsNone(report["workflow_request"])
        events = (self.path.parent / "timeline.ndjson").read_text(encoding="utf-8").splitlines()
        self.assertEqual(["finding_recorded"], [json.loads(event)["type"] for event in events])
        state = load_state(self.path)
        self.assertEqual([], state["side_effects"])
        self.assertEqual([], state["human_approvals"])
        self.assertNotIn("required", state["security_changes"])
        result = advance(self.path, "implement", "PASS", model=policy()[0])
        self.assertEqual("style_gate", result["current_node"])

    def test_preserves_independent_requirements(self):
        self.state["side_effects"] = [EFFECT]
        self.state.update(workflow_id="high-risk", current_node="human_approval", status="RUNNING")
        record(self.path, self.state, "owner", source="manual", files=[], reason="risk", impact="impact")
        state = load_state(self.path)
        self.assertEqual("NOT_APPROVED", status_report(state, "owner")["checkpoint_decision"])
        with self.assertRaisesRegex(ValueError, "explicit approval"):
            require_authorization(state)

    def test_reject_wrong_task_or_bad_input(self):
        before = self.path.read_bytes()
        args = ("record-finding", str(self.path), "--reason", "risk", "--impact", "impact")
        for session in ("", "different"):
            with self.assertRaises(ValueError):
                self.cli(*args, session=session)
        with self.assertRaises(ValueError):
            self.cli(*args, cwd=self.root.parent)
        for name in ("", ".", "../outside", str(self.path)):
            with self.assertRaises(ValueError):
                relative_file(self.root, name)
        for text in (" ", "two\nlines", "x" * 241):
            with self.assertRaises(ValueError):
                self.cli(*args, "--reason", text)
        self.assertEqual(before, self.path.read_bytes())
        self.state["status"] = "DONE"
        save_state(self.path, self.state)
        with self.assertRaises(ValueError):
            self.cli(*args)
