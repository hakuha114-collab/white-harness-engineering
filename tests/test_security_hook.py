"""Run both Codex hook events in isolated projects, without using a real user profile."""

from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from runtime.codex import ROOT
from runtime.security_changes import describe, digest, prepare, request_change
from runtime.state import load_state, new_task_state, save_state
from scripts.security_hook import handle, main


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

    def register_change(self):
        state = load_state(self.path)
        proposal = describe(self.change, self.repo, self.repo, declared=True)
        item = request_change(state, proposal, "Restrict image downloads to public IPs", "a", required=True)
        save_state(self.path, state)
        return item["id"]

    def test_incidental_writes_are_recorded_once_without_approval(self):
        timeline = self.path.parent / "timeline.ndjson"
        events = (self.event(self.change), self.event("echo 'AUTH_REQUIRED=true' > .env", tool="Bash"))
        for count, event in enumerate(events, 1):
            with self.subTest(tool=event["tool_name"]):
                for _ in range(2):
                    reason = self.denied(self.process(event))
                    self.assertIn("已记录", reason)
                    self.assertIn("继续", reason)
                    self.assertNotIn("同意安全变更", reason)
                state = load_state(self.path)
                bucket = state["security_changes"]
                self.assertEqual(len(bucket["findings"]), count)
                self.assertEqual(bucket["requests"], {})
                self.assertFalse(bucket.get("required"))
                self.assertEqual(state["human_approvals"], [])
                self.assertEqual(state["side_effects"], [])
                self.assertEqual(state["current_node"], "implement")
                self.assertEqual(state["status"], self.state["status"])
                trace = timeline.read_text(encoding="utf-8")
                entries = [json.loads(line) for line in trace.splitlines()]
                self.assertCountEqual([entry["finding_id"] for entry in entries], bucket["findings"])
                self.assertTrue(all(entry["type"] == "finding_recorded" for entry in entries))
                self.assertEqual(handle(self.answer("同意安全变更 " + entries[-1]["finding_id"])), {})
                self.assertEqual(load_state(self.path)["human_approvals"], [])
                for literal in ("ipaddress", "AUTH_REQUIRED", "security_request"):
                    self.assertNotIn(literal, self.path.read_text(encoding="utf-8") + trace)
                self.assertEqual(self.process(self.event(edit("+logger.info(ip)"))), {})

    def test_mixed_patch_is_denied_but_ordinary_part_can_continue(self):
        ordinary = edit("+logger.info('done')", "worker.py")
        mixed = self.change.replace("*** End Patch\n", "") + ordinary.removeprefix("*** Begin Patch\n")
        self.denied(handle(self.event(mixed)))
        before = self.path.read_bytes()
        self.assertEqual(handle(self.event(ordinary)), {})
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.ocr.read_text(), "url = get_image()\n")

    def test_ambiguous_tasks_do_not_receive_each_others_findings(self):
        other = self.repo / ".harness/features/OTHER/state.json"
        state = new_task_state("OTHER", "other task", "normal")
        state["current_node"] = "implement"
        prepare(state, self.repo, [])
        save_state(other, state)
        before = (self.path.read_bytes(), other.read_bytes())
        self.denied(handle(self.event(self.change)))
        self.denied(handle(self.event("echo 'AUTH_REQUIRED=true' > .env", tool="Bash")))
        self.assertEqual(before, (self.path.read_bytes(), other.read_bytes()))
        self.assertEqual(handle(self.event(edit("+logger.info(ip)"))), {})

    def test_logging_failure_still_denies_write_without_claiming_success(self):
        with patch("scripts.security_hook.record", side_effect=OSError("disk full")), \
                patch("sys.stdin") as stdin, patch("sys.stdout", new_callable=StringIO) as stdout:
            stdin.buffer = BytesIO(json.dumps(self.event(self.change)).encode())
            self.assertEqual(0, main())
            reason = self.denied(json.loads(stdout.getvalue()))
        self.assertNotIn("已记录", reason)
        self.assertFalse(load_state(self.path)["security_changes"].get("findings"))
        self.assertEqual(handle(self.event(edit("+return download_file(image)"))), {})

    def test_ocr_exact_prompt_consent_and_no_source_on_disk(self):
        event = self.event(self.change)
        self.assertIn("ocr.py", self.denied(self.process(event)))
        code = self.register_change()
        self.assertIn("必需提案仍须核对原授权", self.denied(self.process(event)))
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
        code = self.register_change()
        self.denied(handle(event))
        handle(self.answer("拒绝安全变更 " + code))
        self.denied(handle(event))
        handle(self.answer("同意安全变更 " + code))
        self.ocr.write_text("url = other()\n")
        self.denied(handle(event))
        renewed = self.register_change()
        self.assertNotEqual(code, renewed)
        handle(self.answer("同意安全变更 " + renewed))
        self.assertEqual(handle(event), {})
        self.assertEqual(handle(self.event(edit("+log.info('image loaded')"))), {})

    def test_session_binding_and_independent_work(self):
        self.state["security_changes"]["owner"] = digest("a")
        save_state(self.path, self.state)
        self.denied(handle(self.event(self.change, session="b")))
        self.denied(handle(self.event("echo 'AUTH_REQUIRED=true' > .env", tool="Bash", session="b")))
        self.assertEqual({}, load_state(self.path)["security_changes"]["requests"])
        self.assertFalse(load_state(self.path)["security_changes"].get("findings"))
        self.assertEqual({}, handle(self.event(edit("+logger.info(ip)"), session="b")))
        code = self.register_change()
        self.denied(handle(self.event(self.change)))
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
