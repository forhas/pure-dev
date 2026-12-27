import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

from cs_tool import hook, install, setup, store
from tests.base import ROOT, HomeCase

OTHER = {"hooks": [{"type": "command", "command": "other"}]}
OLD = {"hooks": [{"type": "command", "command": '"py" "/old/clone/cs.py" hook', "timeout": 10}]}
# What the first released `cs install` wrote, before `disable-model-invocation` was added.
FIRST_DONE_MD = install.DONE_MD.replace("disable-model-invocation: true\n", "")


class SetupCase(HomeCase):
    def setUp(self):
        super().setUp()
        self.config, self.bin = self.tmp / "claude", self.tmp / "bin"
        self.config.mkdir()
        self.settings = self.config / "settings.json"
        self.done = self.config / "commands" / "done.md"
        self.root = self.plugin("1.0.0")

    def plugin(self, version):
        root = self.tmp / "cache" / "cs" / version
        root.mkdir(parents=True)
        (root / "cs.py").write_text("", encoding="utf-8")
        return root

    def run_setup(self, root=None, now=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = setup.setup(self.config, self.bin, root or self.root, now)
        return code, out.getvalue()

    def transcript(self):
        path = self.config / "projects" / "p" / "abc.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"type": "user", "cwd": ".", "message": {"content": "old work"}}) + "\n",
                        encoding="utf-8")

    def wrapper(self):
        return (self.bin / "cs").read_text(encoding="utf-8")

    def snapshot(self):
        return {str(p.relative_to(self.tmp)): p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}

    def backups(self):
        return sorted(self.config.glob("settings.json.bak-cs-*"))


class SetupTest(SetupCase):
    def test_wrapper_points_at_the_plugin_root(self):
        code, out = self.run_setup()
        self.assertEqual(code, 0, out)
        self.assertIn('"%s" "%s" "$@"' % (install._posix(sys.executable), install._posix(self.root / "cs.py")),
                      self.wrapper())
        self.assertTrue(os.access(self.bin / "cs", os.X_OK))
        self.assertIn(str(self.bin / "cs"), out)

    def test_a_foreign_cs_command_is_kept(self):
        self.bin.mkdir()
        (self.bin / "cs").write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        code, out = self.run_setup()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.wrapper(), "#!/bin/sh\necho mine\n")
        self.assertIn("warning", out)

    def test_old_install_is_removed_and_records_kept(self):
        self.settings.write_text(json.dumps({"model": "x", "cleanupPeriodDays": 90,
                                             "hooks": {"UserPromptSubmit": [OLD], "Stop": [OTHER, OLD]}}),
                                 encoding="utf-8")
        self.done.parent.mkdir()
        self.done.write_text(install.DONE_MD, encoding="utf-8")
        store.add_note("keep me")
        code, out = self.run_setup()
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")),
                         {"model": "x", "cleanupPeriodDays": 90, "hooks": {"Stop": [OTHER]}})
        self.assertFalse(self.done.exists())
        self.assertEqual([r["first_prompt"] for r in store.all_records()[0]], ["keep me"])
        self.assertEqual(len(self.backups()), 1)

    def test_a_shared_hook_entry_keeps_the_other_command(self):
        mixed = {"hooks": OTHER["hooks"] + OLD["hooks"]}
        self.settings.write_text(json.dumps({"hooks": {"Stop": [mixed]}}), encoding="utf-8")
        self.run_setup()
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["hooks"], {"Stop": [OTHER]})

    def test_the_first_releases_done_command_is_removed(self):
        self.done.parent.mkdir()
        self.done.write_text(FIRST_DONE_MD, encoding="utf-8")
        self.run_setup()
        self.assertFalse(self.done.exists())

    def test_a_done_command_the_owner_wrote_is_kept(self):
        self.done.parent.mkdir()
        for text in ("mine", install.DONE_MD + "Also do my own thing.\n"):
            self.done.write_text(text, encoding="utf-8")
            code, out = self.run_setup()
            self.assertEqual(code, 0, out)
            self.assertEqual(self.done.read_text(encoding="utf-8"), text)

    def test_retention_is_set_when_unset_after_a_backup(self):
        self.settings.write_text('{"model": "x"}', encoding="utf-8")
        now = time.mktime((2026, 1, 2, 3, 4, 5, 0, 0, -1))
        code, out = self.run_setup(now=now)
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")),
                         {"model": "x", "cleanupPeriodDays": 365})
        backup = self.config / "settings.json.bak-cs-20260102030405"
        self.assertEqual(backup.read_text(encoding="utf-8"), '{"model": "x"}')

    def test_existing_retention_leaves_settings_alone(self):
        self.settings.write_text('{"cleanupPeriodDays":90}', encoding="utf-8")
        self.run_setup()
        self.assertEqual(self.settings.read_text(encoding="utf-8"), '{"cleanupPeriodDays":90}')
        self.assertEqual(self.backups(), [])

    def test_invalid_settings_change_nothing(self):
        self.settings.write_text("{oops", encoding="utf-8")
        code, out = self.run_setup()
        self.assertEqual(code, 1, out)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{oops")
        self.assertFalse(self.bin.exists())

    def marker(self):
        return store.home() / "setup-imported"

    def test_import_runs_after_the_hook_has_recorded_prompts(self):
        self.transcript()
        hook.handle({"hook_event_name": "UserPromptSubmit", "session_id": "now1", "cwd": ".",
                     "prompt": "typed before setup"}, {})
        code, out = self.run_setup()
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(r["id"] for r in store.all_records()[0]), ["abc", "now1"])
        self.assertIn("imported 1 sessions", out)

    def test_import_runs_once_per_machine(self):
        self.run_setup()
        self.assertTrue(self.marker().exists())
        self.transcript()
        self.run_setup()
        self.assertIsNone(store.load("abc"))

    def test_a_pre_plugin_install_skips_the_import_and_writes_the_marker(self):
        traces = {"hooks": lambda: self.settings.write_text(json.dumps({"hooks": {"Stop": [OLD]}}), encoding="utf-8"),
                  "done.md": lambda: (self.done.parent.mkdir(exist_ok=True),
                                      self.done.write_text(install.DONE_MD, encoding="utf-8"))}
        self.transcript()
        for name, leave in traces.items():
            self.marker().unlink(missing_ok=True)
            leave()
            code, out = self.run_setup()
            self.assertEqual(code, 0, out)
            self.assertIsNone(store.load("abc"), name)
            self.assertTrue(self.marker().exists(), name)

    def test_second_run_changes_nothing(self):
        self.settings.write_text(json.dumps({"hooks": {"Stop": [OLD]}}), encoding="utf-8")
        self.done.parent.mkdir()
        self.done.write_text(install.DONE_MD, encoding="utf-8")
        self.transcript()
        self.run_setup()
        before = self.snapshot()
        code, out = self.run_setup()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.snapshot(), before)
        lines = [line for line in out.splitlines() if not line.startswith("warning:")]
        self.assertEqual(lines, ["nothing to change"])

    def test_uninstall_removes_what_setup_wrote(self):
        self.run_setup()
        with contextlib.redirect_stdout(io.StringIO()):
            install.uninstall(self.config, self.bin)
        self.assertFalse((self.bin / "cs").exists())


class RefreshTest(SetupCase):
    def refresh(self, root):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            setup.refresh(self.bin, root)
        self.assertEqual(out.getvalue(), "")

    def test_rewrites_the_wrapper_when_the_root_moved(self):
        self.run_setup()
        new = self.plugin("1.1.0")
        self.refresh(new)
        self.assertIn('"%s" "$@"' % install._posix(new / "cs.py"), self.wrapper())
        self.assertTrue(os.access(self.bin / "cs", os.X_OK))

    def test_keeps_the_interpreter_setup_recorded(self):
        python = self.tmp / "python"
        python.write_text("", encoding="utf-8")
        install.write_wrappers(self.bin, self.root / "cs.py", python)
        self.refresh(self.plugin("1.1.0"))
        self.assertIn('exec "%s" ' % install._posix(python), self.wrapper())

    def test_replaces_an_interpreter_that_is_gone(self):
        install.write_wrappers(self.bin, self.root / "cs.py", self.tmp / "gone")
        self.refresh(self.plugin("1.1.0"))
        self.assertIn('exec "%s" ' % install._posix(sys.executable), self.wrapper())

    def test_leaves_the_wrapper_alone_when_the_root_is_the_same(self):
        python = self.tmp / "another-python"
        install.write_wrappers(self.bin, self.root / "cs.py", python)
        before = self.wrapper()
        self.refresh(self.root)
        self.assertEqual(self.wrapper(), before)

    def test_does_nothing_without_a_wrapper(self):
        self.refresh(self.root)
        self.assertFalse(self.bin.exists())

    def test_leaves_a_foreign_cs_command_alone(self):
        self.bin.mkdir()
        (self.bin / "cs").write_text("#!/bin/sh\necho cs.py\n", encoding="utf-8")
        self.refresh(self.root)
        self.assertEqual(self.wrapper(), "#!/bin/sh\necho cs.py\n")

    def test_rewrites_the_windows_wrappers(self):
        self.bin.mkdir()
        for name, content in install._wrappers(self.root / "cs.py", sys.executable, windows=True).items():
            (self.bin / name).write_bytes(content.encode("utf-8"))
        new = self.plugin("1.1.0")
        self.refresh(new)
        expected = install._wrappers(new / "cs.py", sys.executable, windows=True)
        for name in ("cs", "cs.cmd", "cs.ps1"):
            self.assertEqual((self.bin / name).read_bytes(), expected[name].encode("utf-8"), name)


class WindowsWrapperTest(unittest.TestCase):
    def test_content(self):
        files = install._wrappers(Path("/r o/cs.py"), "/p'y/python", windows=True)
        script, python = str(Path("/r o/cs.py")), "/p'y/python"
        self.assertEqual(files["cs.cmd"], '@"%s" "%s" %%*\r\n' % (python, script))
        self.assertEqual(files["cs.ps1"], "\ufeff& '/p''y/python' '%s' @args\r\nexit $LASTEXITCODE\r\n" % script)
        self.assertEqual(files["cs"], '#!/bin/sh\nexec "/p\'y/python" "/r o/cs.py" "$@"\n')

    def test_no_windows_files_elsewhere(self):
        self.assertEqual(list(install._wrappers(Path("/r/cs.py"), "py", windows=False)), ["cs"])


class CommandLineTest(HomeCase):
    def run_cs(self, root, *args):
        home = self.tmp / "home"
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), CLAUDE_CONFIG_DIR=str(self.tmp / "claude"),
                   PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, str(root / "cs.py"), *args], capture_output=True, env=env)

    def test_setup_then_a_moved_plugin_refreshes_the_wrapper(self):
        wrapper = self.tmp / "home" / ".local" / "bin" / "cs"
        first = self.run_cs(ROOT, "setup")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn(install._posix(ROOT / "cs.py"), wrapper.read_text(encoding="utf-8"))
        moved = self.tmp / "moved"
        shutil.copytree(ROOT / "cs_tool", moved / "cs_tool")
        shutil.copy(ROOT / "cs.py", moved / "cs.py")
        p = self.run_cs(moved, "refresh-wrapper")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, b"", b""))
        self.assertIn(install._posix(moved.resolve() / "cs.py"), wrapper.read_text(encoding="utf-8"))
