import base64
import contextlib
import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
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
            # by identity: TEMP may be an 8.3 short path, which PowerShell prints in full
            self.assertTrue(os.path.samefile(out.strip(), str(self.odd)), out)

    @unittest.skipIf(sys.platform == "win32", "POSIX shell")
    def test_manual_command_posix_runs_with_odd_folder(self):
        cmd = self.command("linux", cwd=str(self.odd))
        self.assertTrue(cmd.endswith(" && claude --resume abc-1"))
        out = subprocess.run(["sh", "-c", cmd.split(" && claude")[0] + " && pwd"], capture_output=True, text=True).stdout
        self.assertEqual(out.strip(), str(self.odd))

    @unittest.skipUnless(sys.platform == "win32", "PowerShell")
    def test_powershell_quoting_survives_curly_quotes(self):
        for text in ("it\u2019s x", "a\u2019; Write-Output INJECTED; \u2019", "\u2018a\u201ab\u201b", "it's"):
            script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; [Console]::Write(%s)" % opener.ps_quote(text)
            packed = base64.b64encode(script.encode("utf-16-le")).decode()
            out = subprocess.run(["powershell.exe", "-NoProfile", "-EncodedCommand", packed], capture_output=True, timeout=60)
            self.assertEqual(out.stdout.decode("utf-8").lstrip("\ufeff"), text)

    def test_folder_falls_back(self):
        self.assertEqual(opener.folder(rec(cwd=str(self.odd))), str(self.odd))
        self.assertEqual(opener.folder(rec(cwd="/gone/x", repo_root=str(self.tmp))), str(self.tmp))

    def test_note_has_no_command(self):
        self.assertEqual(self.command("linux", kind="note"), "")


class OpenTest(HomeCase):
    def run_open(self, record, states, where="windows", focus=True):
        with mock.patch("cs_tool.opener.platform", return_value=where), \
                mock.patch("cs_tool.opener.focus_session", return_value=focus) as f, \
                mock.patch("cs_tool.opener.new_terminal") as t:
            ok, message = opener.open_topic(record, states)
        return ok, message, f.call_count, t.call_count

    def test_running_session_is_focused_not_copied(self):
        live = {"abc-1": {"state": "open", "pid": 5, "name": "x"}}
        self.assertEqual(self.run_open(rec(), live)[0::2][0], True)
        self.assertEqual(self.run_open(rec(), live)[2:], (1, 0))

    def test_running_but_not_found_never_spawns(self):
        ok, message, _, spawned = self.run_open(rec(), {"abc-1": {"state": "open", "pid": 5, "name": "x"}}, focus=False)
        self.assertEqual((ok, spawned), (False, 0))
        self.assertIn("not found", message)

    def test_unknown_state_never_spawns(self):
        ok, message, _, spawned = self.run_open(rec(), None)
        self.assertEqual((ok, spawned), (False, 0))
        self.assertIn("manual", message)

    def test_stopped_session_opens_one_terminal(self):
        self.assertEqual(self.run_open(rec(), {})[0], True)
        self.assertEqual(self.run_open(rec(), {})[2:], (0, 1))

    def test_terminal_failure_is_reported(self):
        with mock.patch("cs_tool.opener.platform", return_value="windows"), \
                mock.patch("cs_tool.opener.new_terminal", side_effect=OSError("nope")):
            ok, message = opener.open_topic(rec(), {})
        self.assertFalse(ok)
        self.assertIn("nope", message)

    def test_note_and_plain_linux_refuse(self):
        self.assertFalse(self.run_open(rec(kind="note"), {})[0])
        ok, message, _, spawned = self.run_open(rec(), {}, where="linux")
        self.assertEqual((ok, spawned), (False, 0))
        self.assertIn("manual", message)

    def test_child_environment_drops_parent_session(self):
        with mock.patch.dict("os.environ", {"CLAUDE_CODE_SESSION_ID": "x", "CLAUDE_CONFIG_DIR": "y"}):
            env = opener.clean_env()
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", env)
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "y")

    def test_focus_problem_after_start_is_still_a_start(self):
        with mock.patch("cs_tool.opener.platform", return_value="windows"), \
                mock.patch("shutil.which", return_value="claude"), \
                mock.patch("cs_tool.opener.subprocess.CREATE_NEW_CONSOLE", 16, create=True), \
                mock.patch("cs_tool.opener.subprocess.Popen") as popen, \
                mock.patch("cs_tool.opener._focus_helper", side_effect=subprocess.TimeoutExpired("x", 1)):
            self.assertTrue(opener.open_topic(rec(), {})[0])
        self.assertEqual(popen.call_count, 1)


class AppWindowTest(HomeCase):
    """A browser that is installed but cannot start (WSL without interop) must not crash cs ui."""

    def run_window(self, where):
        err = io.StringIO()
        broken = OSError(8, "Exec format error", "/mnt/c/x/chrome.exe")
        with mock.patch("cs_tool.opener.platform", return_value=where), \
                mock.patch.dict("os.environ", {"ProgramFiles": "C:/Program Files"}), \
                mock.patch("cs_tool.opener.Path.exists", return_value=True), \
                mock.patch("cs_tool.opener.subprocess.Popen", side_effect=broken) as popen, \
                contextlib.redirect_stderr(err):
            started = opener.app_window("http://127.0.0.1:1/x")
        return started, err.getvalue(), popen.call_count

    def test_wsl_browser_that_cannot_start_points_to_the_page(self):
        started, err, tries = self.run_window("wsl")
        self.assertFalse(started)
        self.assertEqual(tries, 4)  # Chrome and Edge under both roots, each tried once
        self.assertEqual(len(err.splitlines()), 1)
        self.assertIn("Exec format error", err)
        self.assertIn("interop", err)
        self.assertIn('"%s" (docs/wsl-interop.md of cs)' % opener.WSL_INTEROP_HELP, err)

    def test_windows_browser_that_cannot_start_falls_back_quietly(self):
        started, err, _ = self.run_window("windows")
        self.assertFalse(started)
        self.assertEqual(err, "")

    def test_next_browser_is_tried_after_one_fails(self):
        with mock.patch("cs_tool.opener.platform", return_value="wsl"), \
                mock.patch("cs_tool.opener.Path.exists", return_value=True), \
                mock.patch("cs_tool.opener.subprocess.Popen", side_effect=[OSError("bad"), None]) as popen:
            self.assertTrue(opener.app_window("http://127.0.0.1:1/x"))
        self.assertEqual(popen.call_count, 2)

    def test_the_hint_leads_to_the_help(self):
        """The README names it once, as a link to the page with that title."""
        home = Path(opener.__file__).resolve().parent.parent
        readme = (home / "README.md").read_text(encoding="utf-8")
        self.assertEqual(readme.count("[%s](docs/wsl-interop.md)" % opener.WSL_INTEROP_HELP), 1)
        page = (home / "docs" / "wsl-interop.md").read_text(encoding="utf-8")
        self.assertEqual(page.splitlines()[0], "# " + opener.WSL_INTEROP_HELP)
