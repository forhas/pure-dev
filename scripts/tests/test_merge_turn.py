"""The merge turn and the review wait: review-and-merge's script waits (spec §5.5, waiting; parallel).

One merge at a time per primary checkout (`merge_turn.py`, a mkdir lock with the stale rule of
`knowledge.py lock`), and `workflow.py await-review`, which polls `gh` inside the script and
prints one line. `gh` is scripts/tests/fake_gh.py through $NOTION_DEV_GH_FAKE.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import merge_turn
from runtime import Invalid
import workflow

WORKFLOW = ROOT / "plugins/notion-dev/scripts/workflow.py"
FAKE_GH = Path(__file__).resolve().parent / "fake_gh.py"


def iso(seconds_ago=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


class RepoBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-merge-turn-")
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name).resolve()
        self.project = self.dir / "project"
        self.project.mkdir()
        git = lambda *a: subprocess.run(["git", "-C", str(self.project), *a], check=True, capture_output=True)
        git("init", "-q")
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base")
        self.git = git

    def lock(self):
        return self.project / ".claude/notion-dev/locks/merge-turn"


class MergeTurnTests(RepoBase):
    def test_turn_exclusive(self):
        first = merge_turn.take(self.project, "s-1", "STO-1")
        self.assertTrue(first["held"])
        self.assertEqual((first["owner"]["session"], first["owner"]["ticket"]), ("s-1", "STO-1"))
        owner = json.loads((self.lock() / "owner.json").read_text(encoding="utf-8"))
        self.assertEqual(owner["session"], "s-1")
        other = merge_turn.take(self.project, "s-2", "STO-2")
        self.assertFalse(other["held"])
        self.assertEqual(other["owner"]["session"], "s-1")
        self.assertTrue(merge_turn.take(self.project, "s-1", "STO-1")["held"])      # re-entrant
        self.assertTrue(merge_turn.release(self.project, "s-1")["released"])
        self.assertTrue(merge_turn.take(self.project, "s-2", "STO-2")["held"])

    def test_a_later_session_of_the_same_ticket_adopts_the_turn(self):
        merge_turn.take(self.project, "s-1", "STO-1")
        adopted = merge_turn.take(self.project, "s-9", "STO-1")
        self.assertTrue(adopted["held"])
        self.assertEqual((adopted["owner"]["session"], adopted["adopted"]["session"]), ("s-9", "s-1"))
        self.assertEqual(sorted(p.name for p in self.lock().iterdir()), ["owner.json"])
        with self.assertRaisesRegex(Invalid, "s-9"):
            merge_turn.release(self.project, "s-1")
        self.assertTrue(merge_turn.release(self.project, "s-9")["released"])

    def test_take_from_a_worktree_shares_the_primary_turn(self):
        tree = self.dir / "tree"
        self.git("worktree", "add", "-q", "-b", "ticket/STO-2-x", str(tree))
        self.assertTrue(merge_turn.take(self.project, "s-1", "STO-1")["held"])
        self.assertFalse(merge_turn.take(tree, "s-2", "STO-2")["held"])
        self.assertFalse((tree / ".claude/notion-dev/locks/merge-turn").exists())

    def test_take_waits_inside_the_script(self):
        merge_turn.take(self.project, "s-1", "STO-1")
        timer = threading.Timer(0.3, merge_turn.release, (self.project, "s-1"))
        timer.start()
        self.addCleanup(timer.join)
        began = time.monotonic()
        taken = merge_turn.take(self.project, "s-2", "STO-2", seconds=10, poll=0.05)
        self.assertTrue(taken["held"])
        self.assertLess(time.monotonic() - began, 5)
        began = time.monotonic()
        self.assertFalse(merge_turn.take(self.project, "s-3", "STO-3", seconds=0.2, poll=0.05)["held"])
        self.assertLess(time.monotonic() - began, 5)

    def write_owner(self, minutes_ago, session="s-1"):
        self.lock().mkdir(parents=True)
        since = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        (self.lock() / "owner.json").write_text(json.dumps({"session": session, "ticket": "STO-1", "since": since}),
                                                encoding="utf-8")

    def test_stale_turn_broken(self):
        self.write_owner(59)
        self.assertFalse(merge_turn.take(self.project, "s-2", "STO-2")["held"])
        for leftover in self.lock().parent.iterdir():
            self.assertEqual(leftover.name, "merge-turn")
        (self.lock() / "owner.json").unlink(); self.lock().rmdir()
        self.write_owner(61)
        taken = merge_turn.take(self.project, "s-2", "STO-2")
        self.assertTrue(taken["held"])
        self.assertEqual(taken["broke"]["session"], "s-1")
        self.assertEqual([p.name for p in self.lock().parent.iterdir()], ["merge-turn"])
        # A stale holder that comes back finds a successor: its release is refused, never a deletion.
        with self.assertRaisesRegex(Invalid, "s-2"):
            merge_turn.release(self.project, "s-1")
        self.assertEqual(merge_turn.status(self.project)["owner"]["session"], "s-2")

    def test_an_unreadable_owner_ages_by_the_directory(self):
        self.lock().mkdir(parents=True)
        self.assertFalse(merge_turn.take(self.project, "s-2", "STO-2")["held"])   # fresh: still being written
        old = time.time() - 61 * 60
        os.utime(self.lock(), (old, old))
        self.assertTrue(merge_turn.take(self.project, "s-2", "STO-2")["held"])

    def test_release_foreign_refused(self):
        merge_turn.take(self.project, "s-1", "STO-1")
        with self.assertRaisesRegex(Invalid, "s-1"):
            merge_turn.release(self.project, "s-2")
        self.assertEqual(merge_turn.status(self.project)["owner"]["session"], "s-1")
        self.assertTrue(merge_turn.release(self.project, "s-1")["released"])
        again = merge_turn.release(self.project, "s-1")                 # idempotent for the owner
        self.assertFalse(again["released"])
        self.assertIsNone(merge_turn.status(self.project)["owner"])

    def test_cli_take_and_release(self):
        env = {**os.environ, "NOTION_DEV_SESSION_ID": "s-1"}
        run = lambda *a, **kw: subprocess.run([sys.executable, str(WORKFLOW), "merge-turn", *a], capture_output=True,
                                              encoding="utf-8", cwd=str(self.project), env={**env, **kw})
        taken = run("take", "--project", ".", "--ticket", "STO-1", "--seconds", "0")
        self.assertEqual(taken.returncode, 0, taken.stderr)
        self.assertEqual(len(taken.stdout.splitlines()), 1)
        self.assertTrue(json.loads(taken.stdout)["held"])
        busy = run("take", "--project", ".", "--ticket", "STO-2", "--seconds", "0", NOTION_DEV_SESSION_ID="s-2")
        self.assertEqual(busy.returncode, 1, busy.stderr)
        self.assertFalse(json.loads(busy.stdout)["held"])
        refused = run("release", "--project", ".", NOTION_DEV_SESSION_ID="s-2")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("error", json.loads(refused.stderr))
        for _ in range(2):
            done = run("release", "--project", ".")
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(run("take", "--project", ".", "--ticket", "STO-1", "--seconds", "541").returncode, 2)


class AwaitReviewTests(RepoBase):
    def setUp(self):
        super().setUp()
        self.world_path = self.dir / "gh-world.json"
        self.world({})
        env = patch.dict(os.environ, {"NOTION_DEV_GH_FAKE": str(FAKE_GH), "NOTION_DEV_FAKE_GH_WORLD": str(self.world_path)})
        env.start()
        self.addCleanup(env.stop)
        fast = patch.multiple(workflow, AWAIT_POLL_SECONDS=0.05, AWAIT_RETRY_SECONDS=0)
        fast.start()
        self.addCleanup(fast.stop)

    def world(self, value=None):
        if value is not None:
            self.world_path.write_text(json.dumps(value), encoding="utf-8")
        return json.loads(self.world_path.read_text(encoding="utf-8"))

    def test_await_review_returns_on_new_review(self):
        since = iso(60)
        self.world({"reviews": [{"id": 1, "submitted_at": iso(3600)}, {"id": 2, "submitted_at": None}],
                    "issue_comments": [{"id": 5, "created_at": iso(30), "body": "@codex review"}],
                    "staged": {"reviews": [{"id": 3, "submitted_at": iso(0)}],
                               "review_comments": [{"id": 9, "created_at": iso(0)}]},
                    "stage_after": 6})
        began = time.monotonic()
        result = workflow.await_review(self.project, 41, since, seconds=20)
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(result, {"changed": True, "reviews": 1, "comments": 1})
        calls = self.world()["calls"]
        self.assertGreater(len(calls), 6)                       # it polled again inside the script
        self.assertTrue(all(c[:2] == ["api", "--paginate"] for c in calls))
        self.assertIn("repos/{owner}/{repo}/pulls/41/reviews?per_page=100", calls[0])

    def test_every_page_counts(self):
        self.world({"reviews": [{"id": n, "submitted_at": iso(0)} for n in range(3)] + [{"id": 9, "submitted_at": iso(3600)}],
                    "review_comments": [{"id": n, "created_at": iso(0)} for n in range(3)]})
        self.assertEqual(workflow.await_review(self.project, 41, iso(60), seconds=0),
                         {"changed": True, "reviews": 3, "comments": 3})

    def test_no_change_within_the_slice(self):
        self.world({"issue_comments": [{"id": 5, "created_at": iso(0), "body": " @codex review\n"}]})
        result = workflow.await_review(self.project, 41, iso(60), seconds=0.2)
        self.assertEqual(result, {"changed": False, "reviews": 0, "comments": 0})

    def test_a_failed_read_is_retried_never_no_change(self):
        self.world({"fail_next": 1, "reviews": [{"id": 3, "submitted_at": iso(0)}]})
        self.assertEqual(workflow.await_review(self.project, 41, iso(60), seconds=0)["changed"], True)
        self.world({"fail_next": 100})
        with self.assertRaisesRegex(Invalid, "gh"):
            workflow.await_review(self.project, 41, iso(60), seconds=0)
        self.assertEqual(len(self.world()["calls"]), workflow.AWAIT_READ_ATTEMPTS)

    def test_cli_prints_one_line_and_caps_the_slice(self):
        self.world({"reviews": [{"id": 3, "submitted_at": iso(0)}]})
        run = lambda *a: subprocess.run([sys.executable, str(WORKFLOW), "await-review", "--project", ".", "--pr", "41",
                                         "--since", iso(60), *a], capture_output=True, encoding="utf-8",
                                        cwd=str(self.project))
        done = run("--seconds", "0")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.count("\n"), 1)
        self.assertEqual(json.loads(done.stdout), {"changed": True, "reviews": 1, "comments": 0})
        self.assertEqual(run("--seconds", "541").returncode, 2)
        self.assertEqual(run("--seconds", "0", "--since", "yesterday").returncode, 2)


if __name__ == "__main__":
    unittest.main()
