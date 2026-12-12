"""Exercise task-local Git comparisons in disposable repositories only."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from runtime.change_delta import (
    baseline, change_counts, change_marks, changed_controls, changed_counts, changed_marks, git_root,
)


@unittest.skipUnless(shutil.which("git"), "requires Git")
class ChangeDeltaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"HOME": tmp.name, "GIT_CONFIG_NOSYSTEM": "1",
                                      "GIT_CONFIG_GLOBAL": os.devnull,
                                      "GIT_CEILING_DIRECTORIES": str(self.root.parent)})
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def write(self, name, text):
        file = self.root / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(text, encoding="utf-8")
        return file

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def test_mixed_changes_from_subdirectory(self):
        self.write("src/旧 文件.py", "require_auth()\n")
        self.write("src/ordinary.py", "x = 1\n")
        self.commit()
        cwd = self.root / "src"
        self.assertEqual(self.root, git_root(cwd))
        snap = baseline(cwd)
        (cwd / "旧 文件.py").unlink()
        self.write("src/ordinary.py", "x = 2\n")
        self.commit()
        self.write("src/data.py", "allowed_hosts = []\n")
        self.git("add", "src/data.py")
        self.write("src/config.yaml", "allowed_origins: []\n")
        self.write(".harness/features/task/backup.py", "require_auth()\n")
        self.write("tests/demo.py", "require_auth()\n")
        self.assertEqual({"src/旧 文件.py": {"auth"}, "src/data.py": {"network"},
                          "src/config.yaml": {"origin"}}, changed_controls(cwd, snap))

    def test_dirty_commit_and_reversal(self):
        old = 'allowed_hosts = ["original"]'
        local = 'allowed_hosts = ["preexisting"]'
        self.write("a.py", old)
        self.commit()
        self.write("a.py", local)
        self.git("add", "a.py")
        self.write("b.py", "require_auth()\n")
        raw = json.dumps(baseline(self.root))
        for word in ("original", "preexisting", "require_auth", "allowed_hosts"):
            self.assertNotIn(word, raw)
        snap = json.loads(raw)
        self.write("a.py", local + "\nx = 1\n")
        self.commit()
        self.assertEqual({}, changed_controls(self.root, snap))
        self.write("a.py", old + "\nx = 1\n")
        self.assertEqual({"a.py": change_marks("a.py", [local], [old])}, changed_marks(self.root, snap))

    def test_repeated_changes_preserve_counts_across_dirty_baseline(self):
        line = "require_auth()"
        self.write("app.py", line + "\n")
        self.commit()
        self.write("app.py", (line + "\n") * 2)
        snap = json.loads(json.dumps(baseline(self.root)))
        for copies, removed, added in [(4, [], [line, line]), (0, [line, line], [])]:
            self.write("app.py", (line + "\n") * copies)
            actual = changed_counts(self.root, snap)["app.py"]
            self.assertEqual([2], list(actual.values()))
            self.assertEqual(change_counts("app.py", removed, added), actual)
            approved = change_counts("app.py", removed[:1], added[:1])
            self.assertEqual(approved, actual - approved)
            self.assertEqual(set(approved), changed_marks(self.root, snap)["app.py"])

    def test_unborn_head_and_untracked_deletion(self):
        file = self.write("app.py", "require_auth()\n")
        snap = baseline(self.root)
        self.assertIsNone(snap["head"])
        file.unlink()
        self.write("files.py", "require_signed_urls = True\n")
        self.commit()
        self.assertEqual({"app.py": {"auth"}, "files.py": {"files"}}, changed_controls(self.root, snap))

    def test_staged_change_undone_and_binary(self):
        self.write("app.py", "x = 1\n")
        self.commit()
        snap = baseline(self.root)
        self.write("app.py", "require_auth()\n")
        self.git("add", "app.py")
        self.write("app.py", "x = 1\n")
        self.write("data.bin", "abc\0\nrequire_auth()\n")
        self.assertEqual({}, changed_controls(self.root, snap))

    def test_same_file_new_control_and_external_diff_disabled(self):
        self.write("app.py", "x = 1")
        self.write(".harness/proof.py", "require_auth()")
        self.commit()
        self.git("config", "diff.external", "nonexistent-diff-should-never-run")
        self.write("app.py", "require_auth()")
        snap = baseline(self.root)
        self.write("app.py", "require_auth()\nallowed_hosts = []")
        self.write(".harness/proof.py", "x = 1")
        self.assertEqual({"app.py": change_marks("app.py", [], ["allowed_hosts = []"])},
                         changed_marks(self.root, snap))
        self.assertEqual({"app.py": {"network"}}, changed_controls(self.root, snap))

    def test_no_repository_or_missing_git(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertIsNone(baseline(Path(other)))
        with patch("runtime.change_delta.subprocess.run", side_effect=FileNotFoundError):
            self.assertIsNone(baseline(self.root))
            with self.assertRaises(ValueError):
                changed_controls(self.root, {"head": None, "dirty": {}})
