from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from runtime.advance import advance
from runtime.codex import ROOT, policy
from runtime.state import load_state, new_task_state, save_state
from runtime.trace import replay


class AdvanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state.json"
        self.model = policy()[0]
        self.state = new_task_state("test", "demo", "feature")
        self.state["current_node"] = "implement"
        save_state(self.path, self.state)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(ROOT / "scripts/harness_runtime.py"), *args],
                              cwd=self.path.parent, capture_output=True, text=True, timeout=20)

    def test_wrong_model_and_legacy_skip_leave_state_intact(self):
        before = self.path.read_bytes()
        for model in (None, "other"):
            with self.assertRaises(ValueError):
                advance(self.path, "implement", "PASS", model=model)
        self.assertEqual(3, self.cli("set-node", self.path, "--node", "deliver", "--status", "DONE").returncode)
        self.assertEqual(before, self.path.read_bytes())

    def test_concurrent_gate_processes(self):
        work = advance(self.path, "implement", "PASS", model=self.model)
        token = work["fan_out"]["batch_id"]
        folder = self.path.parent / token
        folder.mkdir()
        inputs = {
            "unit_gate": ("check-test-coverage", "PASS", "coverage_pass.json"),
            "style_gate": ("check-code-style", "PASS", None),
            "security_gate": ("check-security", "WARN", None),
        }
        code = folder / "sample.py"
        code.write_text("answer = 42\n")
        requests = []
        for key, (gate, status, sample) in inputs.items():
            target = ROOT / "tests/fixtures" / sample if sample else code
            output = folder / (key + ".json")
            script = ROOT / "scripts" / gate / (gate.replace("-", "_") + ".py")
            proc = subprocess.run([sys.executable, "-B", str(script),
                                   str(target), "--json", "--output", str(output)],
                                  cwd=folder, capture_output=True, text=True, timeout=20)
            self.assertEqual(status, json.loads(proc.stdout)["status"], proc.stderr)
            requests.append(["advance", self.path, "--node", key, "--batch-id", token, "--status", status,
                             "--result", output])
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda args: self.cli(*args), requests))
        for result in results:
            self.assertEqual(0, result.returncode, result.stderr)
        state = load_state(self.path)
        self.assertEqual("verify_merge", state["current_node"])
        self.assertEqual(set(inputs), set(state["evidence"]))
        self.assertEqual(3, self.cli(*requests[0]).returncode)
        self.assertEqual(4, replay(self.path.parent / "timeline.ndjson")["event_count"])
        self.assertEqual("review_engine", advance(self.path, "verify_merge", "PASS")["current_node"])

    def test_gate_requires_matching_receipt_with_evidence(self):
        token = advance(self.path, "implement", "PASS", model=self.model)["fan_out"]["batch_id"]
        result = self.path.parent / token / "style.json"
        result.parent.mkdir()
        for gate in ("check-risk", "check-code-style"):
            result.write_text(json.dumps({"gate": gate, "status": "PASS", "exit_code": 0, "evidence": []}))
            with self.assertRaises(ValueError):
                advance(self.path, "style_gate", "PASS", batch_id=token, result=result)
        self.assertEqual({}, load_state(self.path)["fan_out"]["results"])

    def test_changed_or_missing_review_report_cannot_advance(self):
        self.state.update(current_node="review", workflow_id="normal")
        save_state(self.path, self.state)
        review = self.path.parent / "report.md"
        review.write_bytes((ROOT / "tests/fixtures/review_pass.md").read_bytes())
        record = review.with_suffix(".json")
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts/check-review-pass/check_review_pass.py"),
                        str(review), "--json", "--output", str(record)], check=True, capture_output=True)
        review.write_text("changed")
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "missing or changed"):
                advance(self.path, "review", "PASS", model=self.model, result=record)
            review.unlink(missing_ok=True)
        self.assertEqual("review", load_state(self.path)["current_node"])

    def test_human_decision_is_scoped_and_single_use(self):
        self.state.update(current_node="human_approval", status="BLOCKED", rollback_count=4)
        approvals = [{"effect": "git_push", "status": "APPROVED"}]
        self.state["human_approvals"] = approvals
        save_state(self.path, self.state)
        with self.assertRaises(ValueError):
            advance(self.path, "human_approval", "PASS")
        approvals.append({"effect": "human_approval", "status": "APPROVED"})
        save_state(self.path, self.state)
        self.assertEqual("implement", advance(self.path, "human_approval", "PASS")["current_node"])
        state = load_state(self.path)
        self.assertEqual(0, state["rollback_count"])
        state["current_node"] = "human_approval"
        save_state(self.path, state)
        with self.assertRaises(ValueError):
            advance(self.path, "human_approval", "PASS")
