from __future__ import annotations

import codecs
import sys
import unittest
from unittest.mock import patch

from runtime.codex_toml import rewrite_models


@unittest.skipIf(sys.version_info < (3, 11), "requires tomllib")
class CodexTomlTests(unittest.TestCase):
    def rewrite(self, source, *, role=False):
        output = rewrite_models(source, "new", role=role)
        self.assertEqual(rewrite_models(output, "new", role=role), output)
        return output

    def test_missing_keys_and_implicit_agents(self):
        import tomllib

        for source in (b"", b"# comment", b"[agents]", b"[agents] # example\n",
                       b"[agents.dev]\nconfig_file='dev.toml'", b"agents.max_threads=4"):
            with self.subTest(source=source):
                expected = tomllib.loads(source.decode())
                expected.update(model="new", review_model="new")
                expected.setdefault("agents", {})["default_subagent_model"] = "new"
                self.assertEqual(tomllib.loads(self.rewrite(source).decode()), expected)

    def test_only_existing_overrides(self):
        source = (
            '  "model" = "old"  # 备注\n'
            "review_model='old'\n"
            'profiles."old.profile".model = "old"\n'
            "[profiles.work]\nreview_model = 'old'\n"
            "[profiles.work.agents]\ndefault_subagent_model='old'\n"
            "[profiles.other]\nmodel_provider='local'\n"
            "[agents] # settings\nmax_threads=4\n"
            "[agents.dev]\nmodel='old'\n"
            "[agents.reader]\nconfig_file='read.toml'\n"
        ).replace("\n", "\r\n")
        expected = source.replace('"old"', '"new"').replace("'old'", "'new'")
        expected = expected.replace("max_threads", 'default_subagent_model = "new"\r\nmax_threads')
        self.assertEqual(self.rewrite(codecs.BOM_UTF8 + source.encode()),
                         codecs.BOM_UTF8 + expected.encode())

    def test_ignore_lookalikes(self):
        untouched = (
            '# model = "other"\n'
            'notes = """\n[agents]\nmodel = "other"\n"""\n'
            "literal = '''\n[profiles.x]\nreview_model='other'\n'''\n"
            'items = [ # ]\n {model="other"}, ["[", "#"]\n]\n'
            '[mcp_servers.foo.env]\nmodel = "other"\n'
            '[model_providers.local]\nmodel="other"\n'
            '[[example]]\nmodel = "other"\n'
        ).encode()
        source = b'model="old"\nreview_model="old"\n' + untouched
        source += b'[agents]\ndefault_subagent_model="old"'
        self.assertEqual(self.rewrite(source), source.replace(b'"old"', b'"new"'))

    def test_multiline_and_escaped_key(self):
        source = (
            b'notes="""' + b'x' * 100000 + b'\nmodel="other"\n"""\n'
            b'"mo\\u0064el" = """old""" # keep\n'
        )
        self.assertEqual(self.rewrite(source, role=True), source.replace(b"old", b"new"))

    def test_reject_unexpected_change_after_edit(self):
        with patch("runtime.codex_toml._edit", return_value='model="new"\nother=false'):
            with self.assertRaises(ValueError):
                rewrite_models(b'other=true', "new", role=True)

    def test_role(self):
        self.assertEqual(self.rewrite(b"", role=True), b'model = "new"\n')
        source = b"model='old'\nreview_model='old'\n[agents.dev]\nmodel='old'"
        self.assertEqual(self.rewrite(source, role=True), source.replace(b"old", b"new", 1))

    def test_reject_unsupported_edits_without_echoing_input(self):
        for source in (b"model=123", b"model='a'\nmodel='b'", b"agents={max_threads=1}",
                       b"profiles.work={model='old'}", b"\xff"):
            with self.assertRaises(ValueError) as error:
                self.rewrite(b"# private\n" + source)
            self.assertNotIn("private", str(error.exception))
