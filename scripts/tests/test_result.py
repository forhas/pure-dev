"""The schema-1 JSON result: validation, atomic LF/no-BOM writes, tolerant reads, the CLI."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import result
from runtime import Invalid

WORKFLOW = ROOT / "plugins/notion-dev/scripts/workflow.py"
COORDINATOR = ROOT / "plugins/notion-dev/scripts/coordinator.py"


def sample(**change):
    base = {
        "schema": 1, "session": "abc-123", "command": "ticket", "phase": "all", "lane": "product",
        "ticket": "STO-7", "outcome": "resolved", "pr": 41, "merge_sha": "1a2b3c4", "ci": "green",
        "followups": [{"key": "STO-9", "title": "retry budget", "blocks_goal": False}],
        "facts": [{"text": "the list ships next release", "epic": "STO-184", "evidence": "gh pr view 132: MERGED"}],
        "questions": [{"to": "owner", "text": "which network?"}],
        "approvals_needed": [{"phrase": "merge STO-7", "reason": "protected base"}],
        "blocked": [{"cause": "no mainnet credential here"}],
        "closeout": {"found": 3, "resolved": 1, "tracked": 1, "blocked": 1},
        "notes": "done",
    }
    base.update(change)
    return base


class ResultBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-result-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name).resolve() / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def path(self, session="abc-123"):
        return self.repo / ".claude/notion-dev/results" / (session + ".json")


class ResultTests(ResultBase):
    def test_roundtrip(self):
        saved = result.write(self.repo, "abc-123", sample())
        self.assertEqual(saved, self.path().resolve())
        self.assertEqual(result.read(self.repo, "abc-123"), sample())
        self.assertEqual(result.view(self.repo, "abc-123")["problems"], [])

    def test_lands_in_primary_from_a_worktree(self):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                        "--allow-empty", "-m", "x"], check=True)
        tree = self.repo.parent / "tree"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", str(tree), "-b", "t"], check=True)
        saved = result.write(tree, "abc-123", sample())
        self.assertEqual(saved, self.path().resolve())

    def test_rejects_unknown_key(self):
        problems = result.validate(sample(extra=1))
        self.assertTrue(any("unknown key: extra" in p for p in problems), problems)
        nested = sample(followups=[{"key": "A", "title": "t", "blocks_goal": True, "more": 1}])
        self.assertTrue(any("unknown key more" in p for p in result.validate(nested)))
        with self.assertRaisesRegex(Invalid, "invalid result"):
            result.write(self.repo, "abc-123", sample(extra=1))
        self.assertFalse(self.path().exists())

    def test_rejects_missing_key_and_bad_enums(self):
        gone = sample(); del gone["ci"]
        self.assertIn("missing key: ci", result.validate(gone))
        for key, bad in (("command", "build"), ("phase", "x"), ("lane", "other"), ("outcome", "done"), ("ci", "ok")):
            self.assertTrue(any(p.startswith(key + ":") for p in result.validate(sample(**{key: bad}))), key)
        self.assertEqual(result.validate(sample(lane=None, ticket=None, pr=None, merge_sha=None)), [])
        self.assertTrue(result.validate(sample(pr=True)))
        self.assertTrue(result.validate(sample(schema=2)))
        self.assertTrue(result.validate(sample(questions=[{"to": "someone", "text": "x"}])))
        self.assertTrue(result.validate(sample(followups=[{"key": "A", "title": "t", "blocks_goal": "no"}])))
        self.assertTrue(result.validate(sample(closeout={"found": 1, "resolved": 1, "tracked": 0})))

    def test_rejects_notes_over_500(self):
        self.assertEqual(result.validate(sample(notes="x" * 500)), [])
        problems = result.validate(sample(notes="x" * 501))
        self.assertTrue(any(p.startswith("notes:") for p in problems), problems)

    def test_write_requires_matching_session(self):
        with self.assertRaisesRegex(Invalid, "NOTION_DEV_SESSION_ID"):
            result.write(self.repo, "", sample())
        with self.assertRaisesRegex(Invalid, "is not the session"):
            result.write(self.repo, "other", sample())

    def test_reader_strips_bom_and_crlf(self):
        self.path().parent.mkdir(parents=True)
        raw = b"\xef\xbb\xbf" + json.dumps(sample(), indent=2).replace("\n", "\r\n").encode("utf-8") + b"\r\n"
        self.path().write_bytes(raw)
        self.assertEqual(result.read(self.repo, "abc-123"), sample())
        self.assertEqual(result.view(self.repo, "abc-123")["problems"], [])

    def test_writer_emits_no_bom_no_cr(self):
        saved = result.write(self.repo, "abc-123", sample(notes="line\r\nbreak — dash"))
        raw = saved.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", raw)
        self.assertTrue(raw.endswith(b"}\n"))
        self.assertIn("—".encode("utf-8"), raw)

    def test_a_missing_or_garbled_result_is_invalid(self):
        with self.assertRaisesRegex(Invalid, "no result"):
            result.read(self.repo, "abc-123")
        self.path().parent.mkdir(parents=True)
        self.path().write_text("OUTCOME: resolved\n", encoding="utf-8")
        with self.assertRaisesRegex(Invalid, "not valid JSON"):
            result.read(self.repo, "abc-123")

    def test_view_flags_an_inconsistent_closeout(self):
        bad = sample(closeout={"found": 4, "resolved": 1, "tracked": 1, "blocked": 1})
        self.path().parent.mkdir(parents=True)
        self.path().write_text(json.dumps(bad), encoding="utf-8")
        problems = result.view(self.repo, "abc-123")["problems"]
        self.assertTrue(any("found 4" in p for p in problems), problems)
        self.path().write_text(json.dumps(sample(followups=[])), encoding="utf-8")
        problems = result.view(self.repo, "abc-123")["problems"]
        self.assertTrue(any("closeout.tracked: 1 but 0" in p for p in problems), problems)
        self.path().write_text(json.dumps(sample(followups=sample()["followups"] * 2)), encoding="utf-8")
        self.assertEqual(result.view(self.repo, "abc-123")["problems"], [])
        bad = sample(blocked=[])
        self.path().write_text(json.dumps(bad), encoding="utf-8")
        self.assertTrue(any("blocked item" in p for p in result.view(self.repo, "abc-123")["problems"]))


class CliTests(ResultBase):
    def run_cli(self, script, *args, stdin=None, code=0):
        env = {**os.environ, "NOTION_DEV_SESSION_ID": "abc-123"}
        done = subprocess.run([sys.executable, str(script), *args], input=stdin, capture_output=True,
                              encoding="utf-8", cwd=str(self.repo), env=env)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout or done.stderr)

    def test_result_write_then_result_view(self):
        written = self.run_cli(WORKFLOW, "result-write", "--project", str(self.repo), "--from", "-",
                               stdin=json.dumps(sample()))
        self.assertEqual(Path(written["result"]), self.path().resolve())
        file = self.repo / "in.json"
        file.write_text(json.dumps(sample(notes="from file")), encoding="utf-8")
        self.run_cli(WORKFLOW, "result-write", "--project", str(self.repo), "--session", "abc-123", "--from", str(file))
        view = self.run_cli(COORDINATOR, "result-view", "--project", str(self.repo), "--session", "abc-123")
        self.assertEqual(view["notes"], "from file")
        self.assertEqual(view["problems"], [])

    def test_result_write_refuses_invalid_and_save_report_is_gone(self):
        refused = self.run_cli(WORKFLOW, "result-write", "--project", str(self.repo), "--from", "-",
                               stdin=json.dumps(sample(extra=1)), code=2)
        self.assertIn("invalid result", refused["error"])
        self.assertFalse(self.path().exists())
        done = subprocess.run([sys.executable, str(WORKFLOW), "save-report", "--project", str(self.repo), "--from", "-"],
                              capture_output=True, encoding="utf-8")
        self.assertNotEqual(done.returncode, 0)


if __name__ == "__main__":
    unittest.main()
