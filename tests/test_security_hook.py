"""Run both Codex hook events in isolated projects, without using a real user profile."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from runtime.codex import ROOT
from runtime.security_changes import digest, prepare
from runtime.state import load_state, new_task_state, save_state
from scripts.security_hook import handle


def edit(line, file="ocr.py"):
    return f"*** Begin Patch\n*** Update File: {file}\n@@\n{line}\n*** End Patch\n"


class HookTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.path = self.repo / ".harness/features/OCR/state.json"
        self.ocr = self.repo / "ocr.py"
        self.ocr.write_text("url = get_image()\n")
        self.change = edit("+if not ipaddress.ip_address(host).is_global:\n+    reject()")
        self.state = new_task_state("OCR", "read image", "normal")
        self.state["current_node"] = "implement"
        prepare(self.state, self.repo, [])
        save_state(self.path, self.state)
        env = patch.dict(os.environ, WHITE_HARNESS_STATE="")
        env.start()
        self.addCleanup(env.stop)

    def event(self, command, *, session="a", tool="apply_patch"):
        return dict(hook_event_name="PreToolUse", session_id=session, turn_id="turn",
                    cwd=str(self.repo), tool_name=tool, tool_input={"command": command})

    def answer(self, prompt, session="a"):
        return dict(hook_event_name="UserPromptSubmit", session_id=session, turn_id="turn2",
                    cwd=str(self.repo), prompt=prompt)

    def process(self, event):
        run = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "scripts/security_hook.py")],
                             cwd=self.repo, input=json.dumps(event).encode(), capture_output=True, check=True)
        return json.loads(run.stdout)

    def denied(self, reply):
        self.assertEqual(reply["hookSpecificOutput"]["permissionDecision"], "deny")
        return reply["hookSpecificOutput"]["permissionDecisionReason"]

    def test_ocr_exact_prompt_consent_and_no_source_on_disk(self):
        event = self.event(self.change)
        reason = self.denied(self.process(event))
        code = re.search(r"同意安全变更 ([a-f0-9]{12})", reason)[1]
        self.assertIn("ocr.py", reason)
        self.assertNotIn("ipaddress", self.path.read_text(encoding="utf-8"))
        self.assertNotIn("ipaddress", (self.path.parent / "timeline.ndjson").read_text(encoding="utf-8"))
        for vague in ("同意", "同意上线", "同意安全审查", "请解释 同意安全变更 " + code):
            self.assertEqual(self.process(self.answer(vague)), {})
        self.process(self.answer("同意安全变更 " + code, "unrelated"))
        self.assertEqual(load_state(self.path)["human_approvals"], [])
        self.denied(self.process(event))
        self.process(self.answer("同意安全变更 " + code))
        self.assertEqual(self.process(event), {})
        self.denied(self.process(self.event(self.change, session="other")))
        self.denied(self.process(self.event(self.change.replace("is_global", "is_private"))))
        self.process(self.answer("撤销安全变更 " + code))
        self.denied(self.process(event))

    def test_original_changes_and_rejection(self):
        event = self.event(self.change)
        code = re.search(r"同意安全变更 ([a-f0-9]{12})", self.denied(handle(event)))[1]
        handle(self.answer("拒绝安全变更 " + code))
        self.denied(handle(event))
        handle(self.answer("同意安全变更 " + code))
        self.ocr.write_text("url = other()\n")
        renewed = re.search(r"同意安全变更 ([a-f0-9]{12})", self.denied(handle(event)))[1]
        self.assertNotEqual(code, renewed)
        handle(self.answer("同意安全变更 " + renewed))
        self.assertEqual(handle(event), {})
        self.assertEqual(handle(self.event(edit("+log.info('image loaded')"))), {})

    def test_session_binding_and_independent_work(self):
        self.state["security_changes"]["owner"] = digest("a")
        save_state(self.path, self.state)
        self.denied(handle(self.event(self.change, session="b")))
        self.assertEqual({}, load_state(self.path)["security_changes"]["requests"])
        self.assertEqual({}, handle(self.event(edit("+logger.info(ip)"), session="b")))
        reason = self.denied(handle(self.event(self.change)))
        code = re.search(r"同意安全变更 ([a-f0-9]{12})", reason)[1]
        self.process(self.answer("同意安全变更 " + code, "b"))
        self.assertEqual([], load_state(self.path)["human_approvals"])
        self.process(self.answer("同意安全变更 " + code))
        self.assertEqual({}, handle(self.event(self.change)))

    def test_other_categories_and_delete(self):
        for line in ("+require_same_origin(request)", "-@login_required", "+if not can_download(user):"):
            with self.subTest(line=line):
                self.denied(handle(self.event(edit(line))))
        self.ocr.write_text("ALLOWED_HOSTS = ['local']\n")
        self.denied(handle(self.event("*** Begin Patch\n*** Delete File: ocr.py\n*** End Patch")))

    def test_ordinary_activity_does_not_prompt(self):
        before = self.path.read_bytes()
        for command in (edit("+logger.info(ip)"), edit("+return download_file(image)"),
                        edit("+ALLOWED_HOSTS = []", "docs/example.md"),
                        edit("+@login_required", "tests/test_ocr.py")):
            self.assertEqual(handle(self.event(command)), {})
        self.assertEqual(handle(self.event("cat auth.py", tool="Bash")), {})
        self.assertEqual(before, self.path.read_bytes())
        self.denied(handle(self.event("echo 'AUTH_REQUIRED=true' > .env", tool="Bash")))

    def test_only_active_harness_tasks_are_in_scope(self):
        event = self.event(self.change)
        self.state["workflow_id"] = "security-review"
        save_state(self.path, self.state)
        self.denied(handle(event))
        self.state["status"] = "DONE"
        save_state(self.path, self.state)
        self.assertEqual(handle(event), {})
        self.path.unlink()
        self.assertEqual(handle(event), {})
