import json
from pathlib import Path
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
        self.assertEqual(13, len(plan))
        self.assertNotIn(self.project / ".codex/config.toml", setup.changes(self.home, []))
        with patch("builtins.print"):
            backup = setup.install(self.home, plan)
        self.assertEqual({}, setup.changes(self.home, [self.project]))
        for path in plan:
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
