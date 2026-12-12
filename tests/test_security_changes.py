"""Policy and state-machine integration, using only synthetic changes."""

import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from runtime.advance import advance
from runtime.codex import ROOT, policy
from runtime.router import route_task
from runtime.security_changes import (EFFECT, approved, decision, describe, prepare, request_change,
                                      require_authorization)
from runtime.state import load_state, new_task_state, save_state


class SecurityChangesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "server.py"
        self.file.write_text("service = app()\n")
        self.patch = "*** Begin Patch\n*** Update File: server.py\n@@\n+ALLOWED_HOSTS = ['inside']\n*** End Patch"
        self.path = self.root / ".harness/features/X/state.json"
        self.model = policy()[0]
        self.state = new_task_state("X", "image flow", "trivial")
        prepare(self.state, self.root, [EFFECT])
        save_state(self.path, self.state)

    def request(self):
        scope = describe(self.patch, self.root, self.root, declared=True)
        return request_change(self.state, scope, "Change host scope for server", "a", required=True)

    def test_declared_change_needs_own_approval_before_dispatch_and_completion(self):
        self.assertEqual("high-risk", route_task({"task_type": "config", "side_effects": [EFFECT]}))
        self.assertEqual("security-review", route_task({"task_type": "security-review", "side_effects": [EFFECT]}))
        with self.assertRaises(ValueError):
            advance(self.path, "start", "PASS", model=self.model)
        item = self.request()
        self.state["human_approvals"] = [
            {"effect": effect, "status": "APPROVED"}
            for effect in ("human_approval", "security_review", "git_push", EFFECT)]
        save_state(self.path, self.state)
        with self.assertRaises(ValueError):
            advance(self.path, "start", "PASS", model=self.model)
        self.assertEqual(load_state(self.path)["current_node"], "start")
        decision(self.state, item["id"], "APPROVED", "a", "t1")
        save_state(self.path, self.state)
        self.assertIn("implement", advance(self.path, "start", "PASS", model=self.model)["codex_dispatch"])
        state = load_state(self.path)
        decision(state, item["id"], "REVOKED", "a", "t2")
        save_state(self.path, state)
        with self.assertRaises(ValueError):
            advance(self.path, "implement", "PASS", model=self.model)
        self.assertEqual(load_state(self.path)["current_node"], "implement")

    def test_distinct_proposals_require_separate_decisions(self):
        first = self.request()
        self.assertEqual(self.request()["id"], first["id"])
        self.patch = self.patch.replace("server.py", "other.py")
        second = self.request()
        decision(self.state, second["id"], "APPROVED", "a", "t1")
        with self.assertRaises(ValueError):
            require_authorization(self.state)
        decision(self.state, first["id"], "REJECTED", "a", "t2")
        require_authorization(self.state)
        self.assertIn(EFFECT, self.state["side_effects"])
        self.assertEqual(self.state["security_changes"]["required"], [second["id"]])
        self.assertFalse(approved(self.state, first))
        self.assertTrue(approved(self.state, second))

    def test_rejection_drops_only_declined_work(self):
        item = self.request()
        self.state["side_effects"].append("git_push")
        decision(self.state, item["id"], "REJECTED", "a", "t2")
        self.assertFalse(approved(self.state, item))
        self.assertEqual(self.state["side_effects"], ["git_push"])
        save_state(self.path, self.state)
        self.assertIn("implement", advance(self.path, "start", "PASS", model=self.model)["codex_dispatch"])
        self.assertEqual(load_state(self.path)["human_approvals"][-1]["status"], "REJECTED")

    def test_widened_scope_wrong_task_and_stale_proof(self):
        item = self.request()
        decision(self.state, item["id"], "APPROVED", "a", "t1")
        self.assertTrue(approved(self.state, item))
        self.state["task_id"] = "Y"
        self.assertFalse(approved(self.state, item))
        self.state["task_id"] = "X"
        self.patch = self.patch.replace("inside", "outside")
        other = self.request()
        self.assertNotEqual(item["id"], other["id"])
        self.assertFalse(approved(self.state, other))
        item["scope"]["summary"] = "approve everything"
        self.assertFalse(approved(self.state, item))

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_unannounced_git_change_per_file_and_line(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.state = new_task_state("X", "ordinary", "normal")
        self.state["current_node"] = "implement"
        prepare(self.state, self.root, [])
        save_state(self.path, self.state)
        original = self.file.read_text()
        self.file.write_text(original + "ALLOWED_HOSTS = ['inside']\n")
        with self.assertRaisesRegex(ValueError, "unapproved"):
            advance(self.path, "implement", "PASS", model=self.model)
        self.file.write_text(original)
        item = self.request()
        decision(self.state, item["id"], "APPROVED", "a", "t1")
        self.file.write_text(original + "ALLOWED_HOSTS = ['inside']\n")
        require_authorization(self.state, verify_worktree=True)
        self.file.write_text(original + "ALLOWED_HOSTS = ['inside']\n" * 2)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            require_authorization(self.state, verify_worktree=True)
        self.file.write_text(original + "ALLOWED_HOSTS = ['outside']\n")
        with self.assertRaisesRegex(ValueError, "unapproved"):
            require_authorization(self.state, verify_worktree=True)

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_late_listener_change_stops_delivery_until_removed(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        state = new_task_state("X", "ordinary", "normal")
        state["current_node"] = "deliver"
        prepare(state, self.root, [])
        save_state(self.path, state)
        original = self.file.read_text()
        self.file.write_text(original + "app.run(host='127.0.0.1')\n")
        with self.assertRaisesRegex(ValueError, "unapproved"):
            advance(self.path, "deliver", "PASS", model=self.model)
        self.assertEqual(load_state(self.path)["current_node"], "deliver")
        self.file.write_text(original + "logger.info(ip)\n")
        self.assertEqual(advance(self.path, "deliver", "PASS", model=self.model)["status"], "DONE")

    def test_init_and_request_cli_persist_intent_without_grant(self):
        def cli(*args, session="cli"):
            with patch.dict(os.environ, CODEX_THREAD_ID=session):
                return subprocess.run([sys.executable, "-B", str(ROOT / "scripts/harness_runtime.py"), *args],
                                      cwd=self.root, capture_output=True, text=True, timeout=20)
        run = cli("init", "--task-id", "NEW", "--goal", "demo", "--side-effect", EFFECT)
        self.assertEqual(0, run.returncode, run.stderr)
        state = Path(json.loads(run.stdout)["state"])
        patch_file = self.root / "proposal.patch"
        patch_file.write_text(self.patch)
        result = cli("security-request", str(state), "--patch", str(patch_file), "--summary", "proposed restriction")
        self.assertEqual(0, result.returncode, result.stderr)
        state = load_state(self.root / state)
        self.assertIn(EFFECT, state["side_effects"])
        self.assertEqual("high-risk", state["workflow_id"])
        self.assertEqual([], state["human_approvals"])
        self.assertEqual([json.loads(result.stdout)["request_id"]], state["security_changes"]["required"])
        item_id = json.loads(result.stdout)["request_id"]
        decision(state, item_id, "APPROVED", "cli", "t1")
        save_state(self.root / json.loads(run.stdout)["state"], state)
        resume = cli("init", "--task-id", "NEW", "--goal", "demo", "--workflow", "high-risk", session="new")
        self.assertEqual(resume.returncode, 0, resume.stderr)
        renewed = load_state(self.root / json.loads(resume.stdout)["state"])
        self.assertIn(item_id, renewed["security_changes"]["requests"])
        self.assertEqual(renewed["human_approvals"], state["human_approvals"])
        with self.assertRaises(ValueError):
            require_authorization(renewed)
