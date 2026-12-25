from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import call, patch

from scripts import setup_codex as setup


class SetupCodexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.source = self.home / "download with spaces"
        self.codex = self.home / "custom codex"
        self.primary = self.home / ".agents" / "skills" / setup.NAME
        self.secondary = self.codex / "skills" / setup.NAME
        for relative in setup.package_files():
            self.write(self.source / relative)

    def write(self, path, content="sample"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def install(self):
        return setup.install(self.source, self.home, self.codex)

    def test_fresh_install_uses_manifest_and_reuses_same_copy(self):
        for extra in (".git/config", ".agents/notes", ".harness/data", "runtime/private.py",
                      "scripts/__pycache__/code.pyc", "config/private.yaml", ".env"):
            self.write(self.source / extra)
        with patch.object(setup, "git", side_effect=AssertionError):
            self.assertEqual(self.install(), self.primary)
            self.assertEqual(self.install(), self.primary)
            self.assertEqual(setup.install(self.primary, self.home, self.codex), self.primary)
        result = {p.relative_to(self.primary) for p in self.primary.rglob("*") if p.is_file()}
        self.assertEqual(result, set(setup.package_files()))

    def test_existing_empty_codex_directory_and_conflicting_installs(self):
        self.secondary.mkdir(parents=True)
        self.assertEqual(self.install(), self.secondary)
        self.write(self.primary / "SKILL.md", "custom")
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual((self.primary / "SKILL.md").read_text(), "custom")

    def test_incomplete_download_and_custom_install_preserved(self):
        self.write(self.secondary / "SKILL.md", "custom")
        with self.assertRaisesRegex(ValueError, "备份"):
            self.install()
        self.assertFalse(self.primary.exists())
        self.assertEqual((self.secondary / "SKILL.md").read_text(), "custom")
        (self.source / "SKILL.md").unlink()
        with self.assertRaisesRegex(ValueError, "不完整"):
            self.install()

    def test_verified_zip_upgrade_and_backup(self):
        added = setup.PORTABLE_FILES + setup.FINDING_FILES + setup.APPROVAL_FILES + setup.SECURITY_FILES
        files = set(setup.package_files()) - set(map(Path, added))
        for path in files:
            self.write(self.primary / path, "old")
        trusted = setup.zip_digest(self.primary, files)
        self.assertIsNotNone(trusted)
        with patch.object(setup, "ZIP_240", trusted), patch("builtins.print"):
            old = self.primary / "SKILL.md"
            self.write(old, "custom")
            with self.assertRaisesRegex(ValueError, "备份"):
                self.install()
            self.assertEqual(old.read_text(), "custom")
            self.write(old, "old")
            extra = self.primary / ".private"
            self.write(extra, "user data")
            with self.assertRaisesRegex(ValueError, "备份"):
                self.install()
            self.assertEqual(extra.read_text(), "user data")
            extra.unlink()
            self.assertEqual(self.install(), self.primary)
            self.assertEqual(self.install(), self.primary)
        backups = list((self.codex / "white-harness-backups").glob("package-*/" + setup.NAME))
        self.assertEqual(len(backups), 1)
        self.assertEqual(setup.zip_digest(backups[0], files), trusted)
        self.assertEqual(old.read_text(), "sample")
        for name in added:
            self.assertTrue((self.primary / name).is_file())

    def test_zip_250_manifest_and_full_archive_upgrade(self):
        self.check_archive_upgrade("2.5.0", setup.FINDING_FILES + setup.APPROVAL_FILES, 144)

    def test_zip_251_manifest_and_full_archive_upgrade(self):
        self.check_archive_upgrade("2.5.1", setup.FINDING_FILES, 147)

    def test_archive_upgrade_252(self):
        self.check_archive_upgrade("2.5.2", (), 149)

    def check_archive_upgrade(self, version, added, count):
        release = set(setup.package_files())
        old = release - set(map(Path, added + setup.PORTABLE_FILES))
        extras = set(map(Path, setup.ARCHIVE_EXTRAS))
        self.assertEqual((len(old), len(old | extras)), (count, count + 4))
        key = "ZIP_" + version.replace(".", "")
        for variant, previous, kept in ((key, old, set()), (key + "_FULL", old | extras, extras)):
            with self.subTest(variant=variant):
                for path in previous:
                    self.write(self.primary / path, "old")
                trusted = setup.zip_digest(self.primary, previous)
                self.assertIsNotNone(trusted)
                with patch.object(setup, variant, trusted), patch("builtins.print"):
                    modified = self.primary / (".agents/skills/life-decision-guide/SKILL.md" if kept else "skill.json")
                    self.write(modified, "custom")
                    with self.assertRaisesRegex(ValueError, "备份"):
                        self.install()
                    self.assertEqual(modified.read_text(), "custom")
                    self.write(modified, "old")
                    extra = self.primary / "private"
                    extra.mkdir()
                    with self.assertRaisesRegex(ValueError, "备份"):
                        self.install()
                    extra.rmdir()
                    self.assertEqual(self.install(), self.primary)
                    self.assertEqual(self.install(), self.primary)
                self.assertTrue(all((self.primary / p).read_text() == "sample" for p in release))
                self.assertTrue(all((self.primary / p).read_text() == "old" for p in kept))
                backups = (self.codex / "white-harness-backups").glob(f"package-{version}-*/" + setup.NAME)
                self.assertIn(trusted, [setup.zip_digest(p, previous) for p in backups])
                self.primary.rename(self.home / variant)

    def test_changed_zip_during_upgrade_is_rolled_back(self):
        self.write(self.primary / "SKILL.md", "old")
        with patch.object(setup, "zip_digest", side_effect=[setup.ZIP_252, None]):
            with self.assertRaisesRegex(ValueError, "发生变化"):
                self.install()
        self.assertEqual((self.primary / "SKILL.md").read_text(), "old")
        self.assertFalse((self.primary / "scripts/security_hook.py").exists())

    def test_failed_archive_extra_copy_restores_full_backup(self):
        added = setup.PORTABLE_FILES + setup.FINDING_FILES + setup.APPROVAL_FILES
        files = set(setup.package_files()) - set(map(Path, added))
        files.update(map(Path, setup.ARCHIVE_EXTRAS))
        for path in files:
            self.write(self.primary / path, "old")
        trusted = setup.zip_digest(self.primary, files)
        self.assertIsNotNone(trusted)
        staged = self.home / "staged"
        with patch.object(shutil, "copy2", side_effect=OSError("copy interrupted")):
            with self.assertRaisesRegex(OSError, "copy interrupted"):
                setup.replace_zip(self.primary, staged, self.codex, ("2.5.0", files, trusted))
        self.assertEqual(setup.zip_digest(self.primary, files), trusted)

    def test_symlinked_install_refused(self):
        self.primary.parent.mkdir(parents=True)
        try:
            self.primary.symlink_to(self.source, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        with self.assertRaisesRegex(ValueError, "链接"):
            self.install()

    def test_only_official_clean_main_can_fast_forward(self):
        (self.primary / ".git").mkdir(parents=True)
        origin = "https://github.com/hakuha114-collab/white-harness-engineering.git"
        for result in (["", "https://example.org/fork"], ["", origin, "feature"],
                       ["", origin, "main", " M config/harness.yaml"]):
            with patch.object(setup, "git", side_effect=result), self.assertRaises(ValueError):
                self.install()
        with patch.object(setup, "git", side_effect=["", origin, "main", "", "", "", ""]) as git:
            setup.update(self.primary)
        self.assertEqual(git.call_args_list[-3:], [
            call(self.primary, "fetch", "--no-tags", "origin", "refs/heads/main"),
            call(self.primary, "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD"),
            call(self.primary, "merge", "--ff-only", "--no-overwrite-ignore", "FETCH_HEAD"),
        ])

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_clean_clone_upgrades_before_reading_config(self):
        origin = self.source.as_uri()
        env = dict(HOME=str(self.home), USERPROFILE=str(self.home), GIT_ALLOW_PROTOCOL="file",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                   GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        config = Path("config/harness.yaml")
        with patch.dict(os.environ, env), patch.object(setup, "ORIGINS", {origin}), \
                patch.object(setup, "package_files", return_value=[config]):
            setup.git(self.source, "init", "-q")
            setup.git(self.source, "symbolic-ref", "HEAD", "refs/heads/main")
            setup.git(self.source, "add", config.as_posix())
            setup.git(self.source, "commit", "-qm", "first")
            setup.git(self.home, "clone", "-q", origin, str(self.primary))
            self.assertEqual((self.install() / config).read_text(), "sample")
            self.write(self.source / config, "new policy")
            setup.git(self.source, "commit", "-qam", "upgrade")
            self.assertEqual((self.install() / config).read_text(), "new policy")
            self.write(self.primary / config, "user changes")
            with self.assertRaises(ValueError):
                self.install()
            self.assertEqual((self.primary / config).read_text(), "user changes")

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash") and sys.version_info >= (3, 11),
                         "requires Bash and Python 3.11+")
    def test_mac_launcher_accepts_spaces_and_returns_script_status(self):
        wrapper = self.source / "setup-macos.command"
        shutil.copy2(setup.ROOT / wrapper.name, wrapper)
        self.write(self.source / "scripts/setup_codex.py", "raise SystemExit(7)")
        # Supply the running Python even when the test runner is a virtual environment.
        (self.source / "python3").symlink_to(sys.executable)
        env = dict(os.environ, BASH_COMPAT="3.2", PATH=str(self.source) + os.pathsep + os.environ["PATH"])
        result = subprocess.run(["bash", str(wrapper)], stdin=subprocess.DEVNULL, cwd=self.home, env=env)
        self.assertEqual(result.returncode, 7)

    @unittest.skipIf(sys.version_info < (3, 11), "requires Python 3.11")
    def test_launch_uses_installed_script_and_propagates_status(self):
        self.secondary.mkdir(parents=True)
        with patch.object(setup, "ROOT", self.source), patch.object(Path, "home", return_value=self.home), \
                patch.dict(os.environ, CODEX_HOME=str(self.codex)), \
                patch.object(setup.subprocess, "call", return_value=7) as run:
            self.assertEqual(setup.main(), 7)
        run.assert_called_once_with([sys.executable, "-B", str(self.secondary / "scripts/configure_codex.py"),
                                     "--apply", "--managed-only", "--catalog"])
