"""State and command-boundary tests. All data and decisions are isolated fixtures."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from runtime.advance import advance
from runtime.approval import consume, parse_answer, request_workflow, status_report
from runtime.codex import ROOT
from runtime.security_changes import EFFECT, describe, digest, prepare, request_change
from runtime.state import load_state, new_task_state, save_state
from scripts.configure_codex import hook_command
from scripts.security_hook import handle


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="wh approval ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        env = patch.dict(os.environ, WHITE_HARNESS_STATE="", CODEX_THREAD_ID="fixture")
        env.start()
        self.addCleanup(env.stop)
        self.path = self.root / ".harness/features/TEST/state.json"
        self.state = new_task_state("TEST", "isolated sample", "high-risk")
        self.state.update(current_node="human_approval", status="RUNNING", evidence={"risk": {"status": "PASS"}})
        prepare(self.state, self.root, [EFFECT])
        self.state["security_changes"]["owner"] = digest("fixture")
        self.code = self.propose("main.py")
        save_state(self.path, self.state)

    def propose(self, name):
        text = f"*** Begin Patch\n*** Add File: {name}\n+require_auth()\n*** End Patch"
        return request_change(self.state, describe(text, self.root, self.root, declared=True),
                              "Protect test page", "fixture", required=True)["id"]

    def reply(self, command, turn="t", session="fixture"):
        return handle(dict(cwd=str(self.root), hook_event_name="UserPromptSubmit",
                           session_id=session, turn_id=turn, prompt=command))

    def test_strict_parser(self):
        text = f"同意安全变更 {self.code}"
        for t in (text, "**" + text + "**", " " + text + "\r\n"):
            self.assertEqual(("安全变更", self.code, "APPROVED"), parse_answer(t))
        for t in ("同意", "> " + text, text + "?", "说明\n" + text, text + "\n" + text,
                  "**" + text, text + "**", text + "0", text.replace(" ", "\n")):
            self.assertIsNone(parse_answer(t))

    def test_single_use_no_mutation_on_status_and_duplicate_delivery(self):
        answer = f"同意安全变更 {self.code}"
        self.reply(answer)
        before = self.path.read_bytes()
        self.reply(answer)
        self.assertEqual(before, self.path.read_bytes())
        data = load_state(self.path)
        self.assertEqual("APPROVED", status_report(data, "fixture")["checkpoint_decision"])
        self.assertEqual(load_state(self.path), data)
        self.assertEqual([self.code], consume(data, "human_approval", "PASS", "fixture"))
        with self.assertRaises(ValueError):
            consume(data, "human_approval", "PASS", "fixture")

    def test_one_proposal_cannot_authorize_a_second(self):
        second = self.propose("other.py")
        save_state(self.path, self.state)
        self.reply("同意安全变更 " + self.code)
        with self.assertRaises(ValueError):
            advance(self.path, "human_approval", "PASS", session="fixture")
        self.reply("同意安全变更 " + second, "t2")
        self.assertEqual("implement", advance(self.path, "human_approval", "PASS",
                                               session="fixture")["current_node"])

    def test_other_risks_and_recovery_are_independent(self):
        self.reply("同意安全变更 " + self.code)
        initial = load_state(self.path)
        for override in ({"status": "BLOCKED"}, {"workflow_id": "feature"}, {"rollback_resume": "implement"},
                         {"risk_level": "L0"}, {"risk_level": "high"}, {"risk_level": "critical"},
                         {"side_effects": [EFFECT, "prod_deploy"]}, {"task_id": "ELSEWHERE"},
                         {"evidence": {}}, {"evidence": {"risk": {"status": "WARN"}}},
                         {"evidence": {"risk": {"status": "BLOCK"}}}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                consume({**deepcopy(initial), **override}, "human_approval", "PASS", "fixture")
        with self.assertRaises(ValueError):
            consume(initial, "review_approval", "PASS", "fixture")
        with self.assertRaises(ValueError):
            consume(initial, "human_approval", "FAIL", "fixture")

    def test_independent_checkpoint_never_substitutes_for_patch_consent(self):
        self.state["evidence"]["risk"]["status"] = "BLOCK"
        item = request_workflow(self.state, "fixture", "Review risk")
        save_state(self.path, self.state)
        self.reply("同意流程审批 " + item["id"])
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "modify_security_code"):
            advance(self.path, "human_approval", "PASS", session="fixture")
        self.assertEqual(before, self.path.read_bytes())
        self.reply("同意安全变更 " + self.code, "t2")
        new_file = self.root / "main.py"
        new_file.write_text("changed\n")
        with self.assertRaisesRegex(ValueError, "original files changed"):
            advance(self.path, "human_approval", "PASS", session="fixture")
        new_file.unlink()
        self.assertEqual("implement", advance(self.path, "human_approval", "PASS",
                                               session="fixture")["current_node"])
        self.assertTrue(load_state(self.path)["human_approvals"][0]["used"])

    def test_rejected_independent_gate_stays_independent_after_retry(self):
        item = request_workflow(self.state, "fixture", "Independent risk")
        save_state(self.path, self.state)
        self.reply("同意安全变更 " + self.code)
        self.reply("拒绝流程审批 " + item["id"], "t2")
        self.assertEqual("risk", advance(self.path, "human_approval", "FAIL",
                                          session="fixture")["current_node"])
        from runtime.graph import load_graph, transition_state
        st = load_state(self.path)
        transition_state(st, load_graph("high-risk", ROOT / "runtime/graphs"), "PASS")
        self.assertEqual("human_approval", st["current_node"])
        with self.assertRaises(ValueError):
            consume(st, "human_approval", "PASS", "fixture")

    def test_workflow_request_requires_exact_task_and_checkpoint(self):
        self.state["current_node"] = "review_approval"
        save_state(self.path, self.state)
        cli = [sys.executable, "-B", str(ROOT / "scripts/harness_runtime.py")]
        def command(*args):
            return json.loads(subprocess.check_output(cli + list(args), cwd=self.root, timeout=10))
        item = command("approval-request", self.path, "--summary", "Review exception")
        self.assertEqual(item["request_id"], command("approval-status", self.path)["workflow_request"])
        with self.assertRaisesRegex(ValueError, "original Codex session"):
            self.reply("同意流程审批 " + item["request_id"], session="another")
        self.assertEqual([], load_state(self.path)["human_approvals"])
        self.reply("同意流程审批 " + item["request_id"])
        st = load_state(self.path)
        st["evidence"]["risk"]["status"] = "WARN"
        with self.assertRaises(ValueError):
            consume(st, "review_approval", "PASS", "fixture")
        self.reply("撤销流程审批 " + item["request_id"], "t2")
        with self.assertRaises(ValueError):
            advance(self.path, "review_approval", "PASS", session="fixture")
        self.reply("拒绝流程审批 " + item["request_id"], "t3")
        self.assertEqual("security_hold", advance(self.path, "review_approval", "FAIL",
                                                   session="fixture")["current_node"])

    @unittest.skipUnless(sys.platform == "win32", "Windows Codex command host")
    def test_windows_command_receives_real_utf8_stdin(self):
        # Exercise the generated shell command. Launching Python directly hid the v2.5.0 bug.
        script = self.root / "O'Neil & 中文 $dir" / "security_hook.py"
        script.parent.mkdir()
        script.write_text("import runpy\nrunpy.run_path(" + repr(str(ROOT / "scripts/security_hook.py"))
                          + ", run_name='__main__')\n", encoding="utf-8")
        cmd = hook_command(sys.executable, str(script), True)
        payload = dict(cwd=str(self.root), session_id="fixture", turn_id="shell",
                       hook_event_name="UserPromptSubmit", prompt="同意安全变更 " + self.code)
        shell = shutil.which("pwsh.exe") or shutil.which("powershell.exe")
        proc = subprocess.run([shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", cmd],
                              cwd=self.root, input=json.dumps(payload, ensure_ascii=False).encode(),
                              capture_output=True, timeout=20)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn("APPROVED", json.loads(proc.stdout)["systemMessage"])
        self.assertEqual(1, len(load_state(self.path)["human_approvals"]))
