import subprocess
import sys
import unittest
from unittest import mock

from cs_tool import opener, store
from tests.base import HomeCase


def rec(**fields):
    r = store.new_record(fields.pop("id", "abc-1"), fields.pop("kind", "session"))
    r.update(fields)
    return r


class CommandTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.odd = self.tmp / "it's a & b"
        self.odd.mkdir()

    def command(self, where, **f):
        with mock.patch("cs_tool.opener.platform", return_value=where):
            return opener.manual_command(rec(**f))

    def test_manual_command_windows_runs_with_odd_folder(self):
        cmd = self.command("windows", cwd=str(self.odd))
        self.assertTrue(cmd.endswith("; claude --resume abc-1"))
        if sys.platform == "win32":
            out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", cmd.split("; claude")[0] + "; (Get-Location).Path"],
                                 capture_output=True, text=True, timeout=60).stdout
            self.assertEqual(out.strip(), str(self.odd))

    @unittest.skipIf(sys.platform == "win32", "POSIX shell")
    def test_manual_command_posix_runs_with_odd_folder(self):
        cmd = self.command("linux", cwd=str(self.odd))
        self.assertTrue(cmd.endswith(" && claude --resume abc-1"))
        out = subprocess.run(["sh", "-c", cmd.split(" && claude")[0] + " && pwd"], capture_output=True, text=True).stdout
        self.assertEqual(out.strip(), str(self.odd))

    def test_folder_falls_back(self):
        self.assertEqual(opener.folder(rec(cwd=str(self.odd))), str(self.odd))
        self.assertEqual(opener.folder(rec(cwd="/gone/x", repo_root=str(self.tmp))), str(self.tmp))

    def test_note_has_no_command(self):
        self.assertEqual(self.command("linux", kind="note"), "")
