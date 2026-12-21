import contextlib
import io
from unittest import mock

from cs_tool import cli, store
from tests.test_cli import CliCase


class ResumeTest(CliCase):
    def setUp(self):
        super().setUp()
        p = mock.patch("shutil.which", return_value="claude")
        p.start()
        self.addCleanup(p.stop)

    def call(self, **fields):
        calls = []
        rec = store.new_record("abc")
        rec.update(fields)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.resume(rec, run=lambda cmd, cwd: calls.append((cmd, cwd)) or 0)
        return code, calls

    def test_resume_uses_cwd(self):
        code, calls = self.call(cwd=str(self.tmp))
        self.assertEqual(code, 0)
        self.assertEqual(calls[0][0][1:], ["--resume", "abc"])
        self.assertEqual(calls[0][1], str(self.tmp))

    def test_resume_falls_back_to_repo_root(self):
        _, calls = self.call(cwd=str(self.tmp / "gone"), repo_root=str(self.tmp))
        self.assertEqual(calls[0][1], str(self.tmp))

    def test_resume_note_exits_1(self):
        code, calls = self.call(kind="note")
        self.assertEqual((code, calls), (1, []))

    def test_cs_number_resumes_that_topic_and_keeps_it_open(self):
        self.add("abc", 100, cwd=str(self.tmp))
        self.cs("--no-refresh")
        with mock.patch("cs_tool.cli.resume", return_value=1) as resume:
            self.assertEqual(self.cs("1")[0], 1)
        self.assertEqual(resume.call_args[0][0]["id"], "abc")
        self.assertEqual(store.load("abc")["state"], "open")
