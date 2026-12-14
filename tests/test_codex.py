import json
from pathlib import Path
import shlex
from subprocess import CompletedProcess
import sys
import tempfile
import unittest
from unittest.mock import patch

from runtime.codex import ROOT, dispatch_plan, native_roles, policy
from runtime.graph import load_graph
from scripts import configure_codex as setup

MODEL = "gpt-6.3-astra"


class PolicyTests(unittest.TestCase):
    def test_roles_cover_every_graph(self):
        model, registry = policy()
        self.assertEqual(MODEL, model)
        self.assertEqual(8, len(registry))
        seen = set()
        for path in (ROOT / "runtime/graphs").glob("*.yaml"):
            graph = load_graph(path.stem, path.parent)
            plan = dispatch_plan(graph)
            self.assertFalse(plan["runtime_verified"])
            self.assertEqual(MODEL, plan["default_subagent_model"])
            self.assertEqual(MODEL, plan["review_model"])
            self.assertEqual(set(plan["nodes"]), {k for k, v in graph["nodes"].items() if "agent" in v})
            for name, item in plan["nodes"].items():
                seen.add(item["agent"])
                self.assertEqual(MODEL, item["model"])
                if item["agent"] == "code-reviewer":
                    self.assertTrue(item["clean_context"])
        self.assertEqual(seen, set(registry))

    def test_role_conflicts_fail(self):
        for invalid in ({"agent": "unknown"}, {"agent": "code-developer", "model": "other"}):
            with self.assertRaises(ValueError):
                dispatch_plan({"id": "demo", "nodes": {"start": invalid}})

    @patch("scripts.configure_codex.shutil.which", return_value="codex")
    def test_catalog_is_not_runtime_evidence(self, _):
        for slug, outcome in ((MODEL, "LISTED"), ("other", "NOT_LISTED")):
            payload = json.dumps({"models": [{"slug": slug}]})
            with patch("scripts.configure_codex.subprocess.run", return_value=CompletedProcess([], 0, payload)):
                self.assertEqual(setup.catalog(MODEL, ROOT), outcome)
        with patch("scripts.configure_codex.subprocess.run", side_effect=OSError):
            self.assertEqual(setup.catalog(MODEL, ROOT), "UNKNOWN")


@unittest.skipIf(sys.version_info < (3, 11), "migration requires tomllib")
class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "用户 Codex"
        self.project = self.home.parent / "repo"
        (self.home / "agents").mkdir(parents=True)
        (self.project / ".codex").mkdir(parents=True)

    def test_install_restore_and_repeat(self):
        import tomllib
        initial = {
            self.home / "config.toml": b"[agents.custom]\nconfig_file='custom.toml'\n",
            self.home / "custom.toml": b"model='older'\n",
            self.home / "dev.config.toml": b"review_model='older'\n",
            self.home / "agents/test.toml": b"name='test'\nmodel='older'\n",
            self.project / ".codex/config.toml": b"model='older'\r\n",
        }
        for path, data in initial.items():
            path.write_bytes(data)
        plan = setup.changes(self.home, [self.project])
        self.assertEqual(14, len(plan))
        self.assertNotIn(self.project / ".codex/config.toml", setup.changes(self.home, []))
        with patch("builtins.print"):
            backup = setup.install(self.home, plan)
        self.assertEqual({}, setup.changes(self.home, [self.project]))
        for path in plan:
            if path.name == "hooks.json":
                continue
            item = tomllib.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(MODEL, item["model"])
            if path.name in {"config.toml", "dev.config.toml"}:
                self.assertEqual(MODEL, item["agents"]["default_subagent_model"])
                self.assertEqual(MODEL, item["review_model"])
        for name, data in native_roles().items():
            parsed = tomllib.loads(data.decode())
            self.assertEqual(parsed["name"], name)
            self.assertTrue(parsed["description"] and parsed["developer_instructions"])
        setup.restore(self.home, backup)
        for path in plan:
            self.assertEqual(setup._read(path), initial.get(path))

    def test_preview_never_writes_and_apply_requests_manual_trust(self):
        scripts = self.project / "scripts"
        scripts.mkdir()
        (scripts / "security_hook.py").write_text("raise SystemExit(1)")
        argv = ["configure_codex.py", "--home", str(self.home)]
        with patch.object(setup, "ROOT", self.project), patch.object(sys, "argv", argv), \
                patch("builtins.print") as output, patch.object(setup.subprocess, "run") as run:
            self.assertEqual(setup.main(), 0)
            self.assertFalse((self.home / "hooks.json").exists())
            argv.append("--apply")
            self.assertEqual(setup.main(), 0)
            self.assertIn("/hooks", str(output.call_args_list))
            self.assertNotIn("trust", (self.home / "config.toml").read_text())
            self.assertTrue((self.home / "hooks.json").is_file())
            run.assert_not_called()

    def test_hook_paths(self):
        python = "/Users/Jane Doe's/Python"
        script = "/Users/Mary $USER/用户/security_hook.py"
        self.assertEqual(shlex.split(setup.hook_command(python, script, False)),
                         [python, "-I", "-B", script])
        self.assertEqual(setup.hook_command(r"C:\Program Files\python.exe", r"D:\a&b\security_hook.py", True),
                         r"& 'C:\Program Files\python.exe' -I -B 'D:\a&b\security_hook.py'")
        self.assertEqual(setup.hook_command("python.exe", "O'Neil/$env:USER.py", True),
                         "& 'python.exe' -I -B 'O''Neil/$env:USER.py'")
        with self.assertRaises(ValueError):
            setup.hook_command("python.exe", r"D:\%APPDATA%\security_hook.py", True)

    def test_merge_hooks_preserves_user_handlers_and_restores_exact_bytes(self):
        path = self.home / "hooks.json"
        prior = json.loads(setup.merge_hooks(None, "old command"))
        groups = prior["hooks"]["PreToolUse"]
        groups.append(groups[0])
        custom = {"matcher": "^(apply_patch|Bash)$", "hooks": [
            {"type": "command", "command": "other/security_hook.py", "timeout": 30}]}
        groups.insert(0, custom)
        prior["description"] = "用户钩子"
        prior["hooks"]["Stop"] = [{"hooks": [{"type": "command", "command": "echo ok"}]}]
        original = (json.dumps(prior, ensure_ascii=False) + "\r\n").encode()
        path.write_bytes(original)
        with patch("builtins.print"):
            backup = setup.install(self.home, setup.changes(self.home, []))
        self.assertEqual({}, setup.changes(self.home, []))
        merged = json.loads(path.read_bytes())
        self.assertEqual(merged["description"], prior["description"])
        hooks = merged["hooks"]
        self.assertEqual(hooks["Stop"], prior["hooks"]["Stop"])
        self.assertEqual(hooks["PreToolUse"][0], custom)
        self.assertEqual(len(hooks["PreToolUse"]), 2)
        self.assertEqual(hooks["PreToolUse"][1]["matcher"], "^(apply_patch|Bash)$")
        self.assertEqual(len(hooks["UserPromptSubmit"]), 1)
        self.assertNotIn("matcher", hooks["UserPromptSubmit"][0])
        handlers = hooks["UserPromptSubmit"][0]["hooks"]
        self.assertEqual(handlers, hooks["PreToolUse"][1]["hooks"])
        self.assertEqual(handlers[0]["type"], "command")
        self.assertFalse(handlers[0].get("async"))
        self.assertEqual(handlers[0]["command"], setup.hook_command(
            str(Path(sys.executable).absolute()), str(ROOT / "scripts/security_hook.py"), sys.platform == "win32"))
        setup.restore(self.home, backup)
        self.assertEqual(path.read_bytes(), original)

    def test_customized_groups_and_malformed_hooks(self):
        user = json.loads(setup.merge_hooks(None, "old"))
        group = user["hooks"]["PreToolUse"][0]
        group["hooks"][0]["command"] = "user-edited"
        hooks = json.loads(setup.merge_hooks(json.dumps(user).encode(), "new"))["hooks"]
        self.assertEqual(hooks["PreToolUse"][0], group)
        self.assertEqual(len(hooks["PreToolUse"]), 2)
        for raw in (b"[]", b"bad", b'{"hooks":[]}', b'{"hooks":{},"hooks":{}}',
                    b'{"hooks":{"UserPromptSubmit":[null]}}'):
            with self.assertRaises(ValueError):
                setup.merge_hooks(raw, "new")

    def test_rollback_on_concurrent_change_and_no_restore_over_new_work(self):
        plan = setup.changes(self.home, [])
        last = list(plan)[-1]
        last.write_bytes(b"# new")
        with self.assertRaises(ValueError), patch("builtins.print"):
            setup.install(self.home, plan)
        self.assertFalse((self.home / "config.toml").exists())
        self.assertEqual(last.read_bytes(), b"# new")
        with self.assertRaises(ValueError):
            setup.changes(self.home, [])
        last.unlink()
        with patch("builtins.print"):
            backup = setup.install(self.home, plan)
        last.write_bytes(b"# newer")
        with self.assertRaises(ValueError):
            setup.restore(self.home, backup)
        self.assertTrue((self.home / "config.toml").exists())
        self.assertEqual(last.read_bytes(), b"# newer")

    def test_external_reference_is_not_followed(self):
        (self.home / "config.toml").write_text("[agents.dev]\nconfig_file='../outside.toml'\n")
        (self.home.parent / "outside.toml").write_text("model='other'")
        with self.assertRaises(ValueError):
            setup.changes(self.home, [])
