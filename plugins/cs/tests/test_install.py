import contextlib
import io
import json
import os
import subprocess
import unittest
from unittest import mock

from cs_tool import cli, install, store
from tests.base import HomeCase

OTHER = {"hooks": [{"type": "command", "command": "other"}]}
OLD = {"hooks": [{"type": "command", "command": '"py" "/old/clone/cs.py" hook', "timeout": 10}]}


class InstallTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.config, self.bin = self.tmp / "claude", self.tmp / "bin"
        self.config.mkdir()
        self.settings = self.config / "settings.json"
        self.done = self.config / "commands" / "done.md"

    def quiet(self, fn):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return fn(self.config, self.bin)

    def test_the_install_command_points_at_setup_and_changes_nothing(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.config)), \
                mock.patch.object(install, "bin_dir_default", lambda: self.bin), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["install"])
        self.assertEqual(code, 2)
        self.assertIn("cs is a plugin now: run /cs:setup inside Claude Code", out.getvalue() + err.getvalue())
        self.assertEqual(list(self.config.iterdir()), [])
        self.assertFalse(self.bin.exists())

    def test_usage_does_not_offer_install(self):
        self.assertNotIn("cs install", cli.USAGE)
        self.assertIn("cs uninstall", cli.USAGE)

    def test_uninstall_removes_an_old_install(self):
        self.settings.write_text(json.dumps({"model": "x", "hooks": {"UserPromptSubmit": [OLD],
                                                                     "Stop": [OTHER, OLD]}}), encoding="utf-8")
        self.done.parent.mkdir()
        self.done.write_text(install.DONE_MD, encoding="utf-8")
        install.write_wrappers(self.bin)
        self.quiet(install.uninstall)
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")),
                         {"model": "x", "hooks": {"Stop": [OTHER]}})
        self.assertFalse(self.done.exists())
        self.assertFalse((self.bin / "cs").exists())

    def test_uninstall_leaves_invalid_settings_untouched(self):
        self.settings.write_text("{oops", encoding="utf-8")
        self.assertEqual(self.quiet(install.uninstall), 1)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{oops")

    def test_uninstall_keeps_a_foreign_done_command(self):
        self.done.parent.mkdir()
        self.done.write_text("mine", encoding="utf-8")
        self.quiet(install.uninstall)
        self.assertEqual(self.done.read_text(encoding="utf-8"), "mine")

    def test_uninstall_keeps_a_foreign_wrapper_that_names_cs_py(self):
        self.bin.mkdir(parents=True, exist_ok=True)
        mine = self.bin / "cs"
        mine.write_text("#!/bin/sh\n# my own launcher for cs.py\necho mine\n", encoding="utf-8")
        self.quiet(install.uninstall)
        self.assertTrue(mine.exists())

    @unittest.skipUnless(os.name == "nt", "Windows wrappers")
    def test_powershell_wrapper_keeps_special_characters(self):
        install.write_wrappers(self.bin)
        text = "R&D a|b <x>"
        p = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                            "& '%s' add '%s'" % (self.bin / "cs.ps1", text)], capture_output=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(store.all_records()[0][0]["first_prompt"], text)
