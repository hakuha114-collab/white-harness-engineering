from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from runtime.gates import build_parser, check_review_pass, check_security
from runtime.graph import load_graph, next_targets, transition_state
from runtime.router import route_task


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
REQUEST = "--security-review-requested"


class SecurityScopeTests(unittest.TestCase):
    def review(self, *args):
        parser = build_parser("check-review-pass")
        return check_review_pass(parser.parse_args([
            str(FIXTURES / "review_pass.md"),
            "--review-config", str(FIXTURES / "review_engine_disabled.json"), *args,
        ]))

    def test_default_security_gate_never_opens_target(self):
        args = build_parser("check-security").parse_args(["missing"])
        with patch("runtime.gates.iter_files", side_effect=AssertionError("unexpected scan")):
            result = check_security(args)
        self.assertEqual("WARN", result["status"])
        self.assertEqual("not_requested", result["metadata"]["review_scope"])
        self.assertIs(False, result["metadata"]["review_performed"])
        self.assertEqual(0, result["metadata"]["files_checked"])
        self.assertEqual([], result["evidence"])

    def test_ordinary_review_requires_no_security_material(self):
        with patch("runtime.gates.load_review_config", side_effect=AssertionError("unexpected engine config")):
            result = self.review("--engine-evidence", "irrelevant-old-evidence.json")
        self.assertEqual("PASS", result["status"])
        self.assertIs(False, result["metadata"]["security_review_requested"])
        self.assertEqual(["clean_context_review_report"], [item["kind"] for item in result["evidence"]])

    def test_authorized_review_requires_an_executed_scan(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "fixture.py"
            source.write_text("answer = 42", encoding="utf-8")
            report = Path(temp) / "gate.json"
            parser = build_parser("check-security")
            args = [str(source), "--output", str(report)]
            self.assertEqual("BLOCK", self.review(REQUEST)["status"])
            check_security(parser.parse_args(args))
            self.assertEqual("BLOCK", self.review(REQUEST, "--evidence", str(report))["status"])
            result = check_security(parser.parse_args([*args, REQUEST]))
            self.assertEqual("PASS", result["status"])
            self.assertIs(True, result["metadata"]["review_performed"])
            self.assertEqual("PASS", self.review(REQUEST, "--evidence", str(report))["status"])
            result["metadata"] = {"files_checked": 1}
            report.write_text(json.dumps(result), encoding="utf-8")
            self.assertEqual("PASS", self.review(REQUEST, "--evidence", str(report))["status"])

    def test_authorized_findings_are_reported_and_blocks_remain_blocks(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "fixture.py"
            report = Path(temp) / "gate.json"
            args = build_parser("check-security").parse_args([str(source), REQUEST, "--output", str(report)])
            for content, gate_status, review_status in [
                ("e" + "val('42')", "FAIL", "WARN"),
                ("api_" + "key = '" + "x" * 18 + "'", "BLOCK", "BLOCK"),
            ]:
                with self.subTest(gate_status=gate_status):
                    source.write_text(content, encoding="utf-8")
                    self.assertEqual(gate_status, check_security(args)["status"])
                    self.assertEqual(review_status, self.review(REQUEST, "--evidence", str(report))["status"])
                    self.assertEqual(content, source.read_text(encoding="utf-8"))

    def test_graphs_resume_from_existing_security_gate(self):
        for workflow, onward in [("normal", "test"), ("feature", "verify_merge"), ("high-risk", "verify_merge")]:
            with self.subTest(workflow=workflow):
                graph = load_graph(workflow, ROOT / "runtime" / "graphs")
                self.assertEqual([onward], next_targets(graph, "security_gate", "WARN"))
                self.assertEqual(["security_findings"], next_targets(graph, "security_gate", "FAIL"))
                self.assertEqual("report_only", graph["nodes"]["security_findings"]["action"])
                self.assertEqual(["security_hold"], next_targets(graph, "security_gate", "BLOCK"))
                self.assertEqual(["security_hold"], next_targets(graph, "review_approval", "FAIL"))
                self.assertEqual(["implement"], next_targets(graph, "review", "FAIL"))
                state = {"current_node": "security_gate"}
                transition_state(state, graph, "BLOCK")
                self.assertEqual(("security_hold", "BLOCKED"), (state["current_node"], state["status"]))
                transition_state(state, graph, "PASS")
                self.assertEqual(("security_hold", "BLOCKED"), (state["current_node"], state["status"]))
                for node in ("review", "review_engine", "review_approval"):
                    state = {"current_node": node, "budget": {"max_rollbacks": 0}}
                    self.assertEqual("security_hold", transition_state(state, graph, "BLOCK")["current_node"])

    def test_scope_of_review_failure_controls_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            review = root / "review.md"
            review.write_text("Reviewer: unit test\nMUST OPEN\n", encoding="utf-8")
            report = root / "scan.json"
            check_security(build_parser("check-security").parse_args([str(review), REQUEST, "--output", str(report)]))
            parser = build_parser("check-review-pass")
            args = [str(review), "--review-config", str(FIXTURES / "review_engine_disabled.json")]
            self.assertEqual("FAIL", check_review_pass(parser.parse_args(args))["status"])
            self.assertEqual("BLOCK", check_review_pass(parser.parse_args([*args, REQUEST, "--evidence", str(report)]))["status"])

    def test_explicit_standalone_cli_route_to_review_report(self):
        def cli(*args):
            result = subprocess.run([sys.executable, "-B", "scripts/harness_runtime.py", *args],
                                    cwd=ROOT, check=True, text=True, capture_output=True)
            return json.loads(result.stdout)

        workflow = cli("route", "--task-type", "security-review", "--risk-level", "high")["workflow"]
        self.assertEqual("security-review", workflow)
        self.assertEqual("normal", route_task({"task_type": "bug"}))
        with tempfile.TemporaryDirectory() as temp:
            initialized = cli("init", "--root", temp, "--task-id", "review-1", "--goal", "read-only review",
                              "--workflow", workflow)
            state_path = Path(initialized["state"])
            state = json.loads(state_path.read_text(encoding="utf-8"))
            schema = json.loads((ROOT / "runtime/schema/task_state.schema.json").read_text(encoding="utf-8-sig"))
            self.assertIn(state["workflow_id"], schema["properties"]["workflow_id"]["enum"])
            self.assertTrue(cli("validate-state", str(state_path))["valid"])
            source = Path(temp) / "fixture.py"
            source.write_text("e" + "val('42')", encoding="utf-8")
            scan = subprocess.run([sys.executable, "-B", "scripts/check-security/check_security.py",
                                   str(source), REQUEST, "--json"], cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(1, scan.returncode)
            result = json.loads(scan.stdout)
            self.assertEqual("FAIL", result["status"])
            graph = load_graph(workflow, ROOT / "runtime/graphs")
            self.assertNotIn("implement", graph["nodes"])
            self.assertEqual("security_gate", transition_state(state, graph, "PASS")["current_node"])
            self.assertEqual("review_report", transition_state(state, graph, result["status"])["current_node"])
            self.assertEqual("done", transition_state(state, graph, "PASS")["current_node"])
            self.assertEqual("DONE", transition_state(state, graph, "PASS")["status"])
            self.assertEqual("e" + "val('42')", source.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
