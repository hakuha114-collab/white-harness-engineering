"""Regression cases for native clients and small-scope installs."""

from __future__ import annotations

import codecs
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from runtime.antigravity import client_plan, native_agents, valid_host_model
from runtime.codex import ROOT, dispatch_plan, native_roles, policy, reasoning_effort
from runtime.codex_toml import rewrite_models
from runtime.graph import load_graph
from runtime.state import new_task_state, validate_task_state
from scripts import configure_codex as setup
from scripts import setup_codex as installer
from scripts.security_hook import candidates


class ClientTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()

    def cli(self, *args, success=True):
        step = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/harness_runtime.py"), *args],
                              cwd=self.home, capture_output=True, encoding="utf-8", timeout=15)
        if not success:
            self.assertNotEqual(0, step.returncode)
            return step.stderr
        self.assertEqual(0, step.returncode, step.stderr)
        return json.loads(step.stdout)

    def test_native_agents(self):
        agents = native_agents()
        self.assertEqual({"white-" + key for key in policy()[1]}, set(agents))
        for name, data in agents.items():
            header, body = data.decode().split("\n---\n")
            self.assertIn(f"name: {name}\n", header)
            self.assertIn("model: inherit", header)
            self.assertIn("subagent: true", header)
            self.assertIn("--client antigravity", body)
            self.assertNotIn("gpt-6.3-astra", body)
        graph = load_graph("feature", ROOT / "runtime/graphs")
        ag = client_plan(graph, "antigravity")
        self.assertFalse(ag["runtime_verified"])
        self.assertEqual("white-code-reviewer", ag["nodes"]["review"]["name"])
        self.assertTrue(ag["nodes"]["review"]["clean_context"])
        self.assertEqual(dispatch_plan(graph), client_plan(graph, "codex"))
        with self.assertRaises(ValueError):
            client_plan(graph, "unsupported")

    def test_host_binding_rejects_model_drift_and_client_change(self):
        client = ("--client", "antigravity")
        self.assertIn("antigravity", self.cli("route", "--task-type", "feature", *client))
        self.assertIn("antigravity_dispatch", self.cli("next", "--workflow", "trivial",
                                                      "--node", "start", "--status", "PASS", *client))
        init = ("init", "--task-id", "demo", "--workflow", "trivial", "--goal", "docs")
        task = self.cli(*init, *client)
        state = task["state"]
        self.assertEqual("inherit", task["antigravity"]["model"])
        for model in (None, "inherit", "unknown", "auto", "not a slug", "flash"):
            self.assertFalse(valid_host_model(model))
        start = ("advance", state, "--node", "start", "--status", "PASS")
        self.cli(*start, success=False)
        self.cli(*start, "--model", "inherit", success=False)
        slug = "gemini-sample-xhigh"
        step = self.cli(*start, "--model", slug)
        self.assertEqual(slug, step["antigravity_dispatch"]["implement"]["model"])
        self.assertEqual(slug, self.cli(*init, *client)["antigravity"]["model"])
        self.assertIn("different dispatch client", self.cli(*init, success=False))
        self.cli("advance", state, "--node", "implement", "--status", "PASS",
                 "--model", "gemini-different", success=False)
        self.assertEqual("implement", json.loads((self.home / state).read_text())["current_node"])

    @unittest.skipIf(sys.version_info < (3, 11), "requires tomllib")
    def test_custom_comment_and_inline_collision_block_before_install(self):
        name, data = next(iter(native_roles().items()))
        codex = self.home / ".codex"
        (codex / "agents").mkdir(parents=True)
        for relative, content in [(f"agents/{name}.toml", data + b"# keep this comment\n"),
                                  (f"agents/{name}.toml", data.replace(b'"ultra"', b'"high"')),
                                  (f"agents/{name}.toml", data.replace(b'"gpt-6.3-astra"', b'"manual"')),
                                  ("white-harness-backups", b"existing file"),
                                  ("config.toml", f"[agents.{name}]\n".encode())]:
            target = codex / relative
            target.write_bytes(content)
            with patch.object(Path, "home", return_value=self.home), \
                    patch.dict("os.environ", {"CODEX_HOME": str(codex)}), \
                    patch.object(installer, "install") as install, patch("builtins.print"):
                self.assertEqual(1, installer.main())
                install.assert_not_called()
            self.assertEqual(content, target.read_bytes())
            target.unlink()
        self.assertFalse((self.home / ".agents").exists())

    def test_host_specific_state_and_discovery(self):
        common = ("--workflow", "trivial", "--goal", "example")
        with patch.dict(os.environ, WHITE_HARNESS_STATE="", CODEX_THREAD_ID=""):
            ag = self.cli("init", "--task-id", "ag", "--client", "antigravity", *common)
            state = self.home / ag["state"]
            self.assertEqual("state.antigravity.json", state.name)
            self.assertEqual([], candidates(self.home, "example"))
            self.assertNotIn("owner", json.loads(state.read_bytes())["security_changes"])
            original = state.read_bytes()
            for command, options in (("approval-request", ()), ("security-request", ("--patch", "unused"))):
                error = self.cli(command, str(state), "--summary", "example", *options, success=False)
                self.assertIn("unavailable on this client", error)
                self.assertEqual(original, state.read_bytes())
            codex = self.cli("init", "--task-id", "cx", *common)
            self.assertEqual([self.home / codex["state"]], candidates(self.home, "example"))
            self.assertIn("different dispatch client", self.cli("init", "--task-id", "cx", "--client",
                                                               "antigravity", *common, success=False))

    def test_legacy_tasks_default_to_codex(self):
        state = new_task_state("old", "docs", "trivial")
        del state["dispatch_client"]
        self.assertFalse(validate_task_state(state))
        self.assertTrue(validate_task_state(dict(state, dispatch_client="other")))
        self.assertTrue(validate_task_state(dict(state, host_model="inherit")))
        self.assertIn("codex", self.cli("route", "--task-type", "feature"))

    def test_effort_is_explicit_and_validated(self):
        graph = load_graph("trivial", ROOT / "runtime/graphs")
        self.assertEqual("ultra", reasoning_effort())
        self.assertTrue(all(v["model_reasoning_effort"] == "ultra" for v in dispatch_plan(graph)["nodes"].values()))
        graph["nodes"]["start"]["model_reasoning_effort"] = "low"
        with self.assertRaises(ValueError):
            dispatch_plan(graph)
        with patch("runtime.codex.load_json_yaml", return_value={"harness": {"agents": {
                "codex_reasoning_effort": "unsupported"}}}):
            with self.assertRaises(ValueError):
                reasoning_effort()

    @unittest.skipIf(sys.version_info < (3, 11), "requires tomllib")
    def test_managed_install_preserves_hooks_mcp_and_third_party_config(self):
        import tomllib
        h = self.home
        (h / "agents").mkdir()
        (h / "agents/foreign.toml").write_bytes(b"name='foreign'\nmodel='local'\n")
        (h / "hooks.json").write_bytes(b'{"hooks":{}}')
        (h / "personal.config.toml").write_bytes(b"model='personal'")
        config = (codecs.BOM_UTF8 + b"model_reasoning_effort = 'low' # own\r\n"
                  b"[mcp_servers.local]\r\ncommand = 'tool'\r\n[profiles.other]\r\nmodel='other'\r\n")
        (h / "config.toml").write_bytes(config)
        names = native_roles()
        role = next(iter(names))
        old = names[role]
        (h / f"agents/{role}.toml").write_bytes(old)
        plan = setup.changes(h, [], managed_only=True)
        self.assertEqual(8, len(plan))
        with patch("builtins.print"):
            backup = setup.install(h, plan)
        self.assertEqual({}, setup.changes(h, [], managed_only=True))
        result = (h / "config.toml").read_bytes()
        self.assertTrue(result.startswith(codecs.BOM_UTF8))
        self.assertIn(b"'ultra' # own\r\n", result)
        self.assertIn(b"model='other'\r\n", result)
        self.assertIn(b"command = 'tool'\r\n", result)
        self.assertEqual((h / "agents/foreign.toml").read_bytes(), b"name='foreign'\nmodel='local'\n")
        self.assertEqual((h / "hooks.json").read_bytes(), b'{"hooks":{}}')
        self.assertEqual((h / "personal.config.toml").read_bytes(), b"model='personal'")
        for name in names:
            data = tomllib.loads((h / f"agents/{name}.toml").read_text(encoding="utf-8"))
            self.assertEqual("ultra", data["model_reasoning_effort"])
        setup.restore(h, backup)
        self.assertEqual(config, (h / "config.toml").read_bytes())
        self.assertEqual(old, (h / f"agents/{role}.toml").read_bytes())

    @unittest.skipIf(sys.version_info < (3, 11), "requires tomllib")
    def test_conflicting_roles_and_wrong_types(self):
        h = self.home
        (h / "agents").mkdir()
        name, data = next(iter(native_roles().items()))
        for path, content in (("config.toml", f"[agents.{name}]\n".encode()),
                              ("agents/other.toml", f'name = "{name}"'.encode()),
                              (f"agents/{name}.toml", data + b"custom=true\n")):
            target = h / path
            target.write_bytes(content)
            with self.assertRaises(ValueError):
                setup.changes(h, [], managed_only=True)
            self.assertEqual(content, target.read_bytes())
            target.unlink()
        with self.assertRaises(ValueError):
            setup.changes(h, [h], managed_only=True)
        with self.assertRaises(ValueError):
            rewrite_models(b"model_reasoning_effort=9", "model", effort="ultra")
        self.assertIn(b'model_reasoning_effort = "ultra"', rewrite_models(b"", "model", effort="ultra"))
