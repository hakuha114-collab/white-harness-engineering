"""Exercise the installed CLI and hook protocol in disposable, synthetic projects."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

from runtime.codex import ROOT, policy


class ApprovalFlowTests(unittest.TestCase):
    """Use real gate outputs. Never construct an approval ledger or modify an existing task."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="approval-flow-")
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve()
        self.session = str(uuid4())
        self.other = str(uuid4())
        self.env = {k: v for k, v in os.environ.items()
                    if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC", "LANG"}}
        self.env.update(HOME=temp.name, USERPROFILE=temp.name, CODEX_HOME=str(self.project / ".codex"),
                        GIT_CEILING_DIRECTORIES=str(self.project.parent), GIT_CONFIG_NOSYSTEM="1",
                        GIT_CONFIG_GLOBAL=os.devnull, TMP=temp.name, TEMP=temp.name, TMPDIR=temp.name)
        self.source = self.project / "export.py"
        self.source.write_text("limit = 50\n", encoding="utf-8")
        self.patch = ("*** Begin Patch\n*** Update File: export.py\n@@\n limit = 50\n"
                      "+ALLOWED_HOSTS = ['orders.example']\n*** End Patch\n")
        result = self.cli("init", "--task-id", "EXPORT", "--goal", "Test export scope",
                          "--side-effect", "modify_security_code")
        self.state = self.project / result["state"]
        self.assertTrue(self.state.resolve().is_relative_to(self.project))
        self.assertEqual("high-risk", self.read_state()["workflow_id"])
        proposal = self.state.parent / "export.patch"
        proposal.write_text(self.patch, encoding="utf-8")
        item = self.cli("security-request", self.state, "--patch", proposal,
                        "--summary", "Allow the order export host only")
        self.code = item["request_id"]
        self.assertRegex(self.code, r"^[a-f0-9]{12}$")

        model = policy()[0]
        self.advance("start", "--model", model)
        for node, gate in (("requirement", "spec"), ("design", "design"), ("risk", "risk")):
            output = self.state.parent / f"{gate}.json"
            fixture = ROOT / "tests/fixtures" / f"{gate.upper()}_PASS.md"
            result = self.script(f"check-{gate}/check_{gate}.py", fixture, "--workflow", "high-risk",
                                 "--json", "--output", output)
            self.assertEqual("PASS", result["status"])
            self.advance(node, "--model", model, "--result", output)
        self.assertEqual("human_approval", self.read_state()["current_node"])

    def read_state(self):
        return json.loads(self.state.read_bytes())

    def script(self, script, *args, session=None, event=None, expected=0):
        env = dict(self.env, CODEX_THREAD_ID=session or self.session)
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", ROOT / "scripts" / script, *args],
            cwd=self.project, env=env, input=json.dumps(event, ensure_ascii=False) if event else "",
            capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(expected, result.returncode, (script, args, result.stderr, result.stdout))
        return json.loads(result.stdout or result.stderr)

    def cli(self, *args, **kwargs):
        return self.script("harness_runtime.py", *args, **kwargs)

    def advance(self, node="human_approval", *args, **kwargs):
        return self.cli("advance", self.state, "--node", node, "--status", "PASS", *args, **kwargs)

    def hook(self, name, session=None, turn=None, **payload):
        event = dict(hook_event_name=name, session_id=session or self.session,
                     turn_id=turn or str(uuid4()), cwd=str(self.project), **payload)
        return self.script("security_hook.py", session=session, event=event)

    def prompt(self, text, session=None, turn=None):
        return self.hook("UserPromptSubmit", session, turn, prompt=text)

    def pre_tool(self, patch, session=None):
        return self.hook("PreToolUse", session, tool_name="apply_patch", tool_input={"command": patch})

    def assert_blocked(self):
        self.assertEqual("BLOCK", self.advance(expected=3)["status"])
        self.assertEqual("human_approval", self.read_state()["current_node"])
        self.assertEqual("deny", self.pre_tool(self.patch)["hookSpecificOutput"]["permissionDecision"])

    def test_one_plain_decision_allows_only_the_exact_change_in_the_same_session(self):
        self.assert_blocked()
        answer, turn = f"同意安全变更 {self.code}\n", str(uuid4())
        self.prompt(answer, turn=turn)
        self.assertEqual(1, len(self.read_state()["human_approvals"]))
        self.assertEqual("BLOCK", self.advance(session=self.other, expected=3)["status"])
        self.assertEqual("implement", self.advance()["current_node"])
        self.assertEqual(1, len(self.read_state()["human_approvals"]))
        self.assertEqual({}, self.pre_tool(self.patch))
        for patch, session in ((self.patch, self.other), (self.patch.replace("orders.", "other."), self.session)):
            with self.subTest(session=session):
                self.assertEqual("deny", self.pre_tool(patch, session)["hookSpecificOutput"]["permissionDecision"])
        self.prompt(f"撤销安全变更 {self.code}")
        self.prompt(answer, turn=turn)  # A late retransmission must not restore the grant.
        self.assertEqual(2, len(self.read_state()["human_approvals"]))
        self.assertEqual("deny", self.pre_tool(self.patch)["hookSpecificOutput"]["permissionDecision"])

    def test_only_a_complete_decision_is_accepted_including_whole_line_bold(self):
        answer = f"同意安全变更 {self.code}"
        self.prompt("同意")
        self.prompt(f"请解释 **{answer}**")
        self.assert_blocked()
        self.prompt(answer, self.other)
        self.assert_blocked()
        self.assertEqual([], self.read_state()["human_approvals"])
        self.prompt(f"**{answer}**\n")
        self.assertEqual("implement", self.advance()["current_node"])
        self.assertEqual(1, len(self.read_state()["human_approvals"]))
        self.assertEqual({}, self.pre_tool(self.patch))

    def test_rejection_does_not_approve_development(self):
        self.prompt(f"拒绝安全变更 {self.code}")
        self.assert_blocked()

    def test_revocation_before_dispatch_invalidates_the_decision(self):
        self.prompt(f"同意安全变更 {self.code}")
        self.prompt(f"撤销安全变更 {self.code}")
        self.assert_blocked()

    def test_source_drift_before_dispatch_invalidates_the_decision(self):
        self.prompt(f"同意安全变更 {self.code}")
        self.source.write_text("limit = 100\n", encoding="utf-8")
        self.assert_blocked()
