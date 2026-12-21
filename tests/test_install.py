import contextlib
import io
import json
import os
import subprocess
import unittest

from cs_tool import install, store
from tests.base import HomeCase


class InstallTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.config, self.bin = self.tmp / "claude", self.tmp / "bin"
        self.config.mkdir()
        self.settings = self.config / "settings.json"

    def quiet(self, fn):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return fn(self.config, self.bin)

    def read(self):
        return json.loads(self.settings.read_text(encoding="utf-8"))

    def test_install_keeps_existing_hooks_and_is_idempotent(self):
        other = {"hooks": [{"type": "command", "command": "other"}]}
        self.settings.write_text(json.dumps({"model": "x", "hooks": {"Stop": [other]}}), encoding="utf-8")
        self.quiet(install.install)
        first = self.read()
        self.quiet(install.install)
        self.assertEqual(self.read(), first)
        self.assertEqual(first["model"], "x")
        self.assertEqual(first["hooks"]["Stop"][0], other)
        self.assertEqual(len(first["hooks"]["Stop"]), 2)
        self.assertEqual(len(first["hooks"]["UserPromptSubmit"]), 1)
        self.assertEqual(first["cleanupPeriodDays"], 365)
        self.assertTrue((self.config / "commands" / "done.md").exists())
        self.assertTrue((self.bin / "cs").exists())

    def test_existing_retention_is_kept(self):
        self.settings.write_text('{"cleanupPeriodDays": 90}', encoding="utf-8")
        self.quiet(install.install)
        self.assertEqual(self.read()["cleanupPeriodDays"], 90)

    def test_uninstall_restores_settings(self):
        before = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]}}
        self.settings.write_text(json.dumps(before), encoding="utf-8")
        self.quiet(install.install)
        self.quiet(install.uninstall)
        after = self.read()
        after.pop("cleanupPeriodDays")  # kept on purpose: removing it would delete old sessions
        self.assertEqual(after, before)
        self.assertFalse((self.config / "commands" / "done.md").exists())
        self.assertFalse((self.bin / "cs").exists())

    def test_invalid_settings_untouched(self):
        self.settings.write_text("{oops", encoding="utf-8")
        self.assertEqual(self.quiet(install.install), 1)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{oops")
        self.assertFalse((self.bin / "cs").exists())

    def test_foreign_done_command_is_kept(self):
        done = self.config / "commands" / "done.md"
        done.parent.mkdir()
        done.write_text("mine", encoding="utf-8")
        self.quiet(install.install)
        self.quiet(install.uninstall)
        self.assertEqual(done.read_text(encoding="utf-8"), "mine")

    def test_done_command_is_hidden_from_the_model(self):
        self.quiet(install.install)
        head = (self.config / "commands" / "done.md").read_text(encoding="utf-8").split("---")[1]
        self.assertIn("disable-model-invocation: true", head)

    @unittest.skipUnless(os.name == "nt", "Windows wrappers")
    def test_powershell_wrapper_keeps_special_characters(self):
        self.quiet(install.install)
        text = "R&D a|b <x>"
        p = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                            "& '%s' add '%s'" % (self.bin / "cs.ps1", text)], capture_output=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(store.all_records()[0][0]["first_prompt"], text)
