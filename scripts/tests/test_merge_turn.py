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

    def run_marker(self, ticket, session):
        runs = self.project / ".claude/notion-dev/runs"
        runs.mkdir(parents=True, exist_ok=True)
        (runs / (ticket + ".json")).write_text(json.dumps({"run": ticket, "claude_session": session}), encoding="utf-8")

    def test_a_later_session_of_the_same_ticket_adopts_the_turn(self):
        merge_turn.take(self.project, "s-1", "STO-1")
        self.run_marker("STO-1", "s-9")                                 # the run now belongs to s-9
        adopted = merge_turn.take(self.project, "s-9", "STO-1")
        self.assertTrue(adopted["held"])
        self.assertEqual((adopted["owner"]["session"], adopted["adopted"]["session"]), ("s-9", "s-1"))
        self.assertEqual(sorted(p.name for p in self.lock().iterdir()), ["owner.json"])
        with self.assertRaisesRegex(Invalid, "s-9"):
            merge_turn.release(self.project, "s-1")
        self.assertTrue(merge_turn.release(self.project, "s-9")["released"])

    def test_adoption_needs_the_run_marker(self):
        merge_turn.take(self.project, "s-1", "STO-1")
        self.assertFalse(merge_turn.take(self.project, "s-9", "STO-1")["held"])   # no marker
        self.run_marker("STO-1", "s-1")                                 # the live holder still owns the run
        self.assertFalse(merge_turn.take(self.project, "s-9", "STO-1")["held"])
        self.run_marker("STO-2", "s-9")                                 # a marker for another ticket proves nothing
        self.assertFalse(merge_turn.take(self.project, "s-9", "STO-1")["held"])
        self.assertEqual(merge_turn.status(self.project)["owner"]["session"], "s-1")

    def test_two_concurrent_adopters_one_wins(self):
        def race(target, args):
            barrier, results = threading.Barrier(len(args)), {}

            def run(session, *rest):
                barrier.wait()
                results[session] = target(session, *rest)
            threads = [threading.Thread(target=run, args=a) for a in args]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            return results
        for _ in range(15):
            merge_turn.take(self.project, "s-1", "STO-1")
            seen = merge_turn.read_owner(self.lock())                   # both adopters read this owner
            won = race(lambda session: merge_turn.rewrite(self.lock(), seen, session, "STO-1", claim=True),
                       [("s-8",), ("s-9",)])
            self.assertEqual(len([v for v in won.values() if v]), 1, won)
            holder = merge_turn.status(self.project)["owner"]["session"]
            self.assertEqual([k for k, v in won.items() if v], [holder])
            self.assertEqual(sorted(p.name for p in self.lock().iterdir()), ["owner.json"])
            merge_turn.release(self.project, holder)
        merge_turn.take(self.project, "s-1", "STO-1")
        seen = merge_turn.read_owner(self.lock())
        self.assertEqual(merge_turn.rewrite(self.lock(), seen, "s-8", "STO-1", claim=True)["session"], "s-8")
        self.assertIsNone(merge_turn.rewrite(self.lock(), seen, "s-9", "STO-1", claim=True))   # one turn, one adopter
        merge_turn.release(self.project, "s-8")
        merge_turn.take(self.project, "s-1", "STO-1")
        self.run_marker("STO-1", "s-9")
        held = race(lambda session: merge_turn.take(self.project, session, "STO-1")["held"], [("s-8",), ("s-9",)])
        self.assertEqual(held, {"s-8": False, "s-9": True})

    def test_a_take_by_the_holder_renews_it(self):
        self.write_owner(30)
        renewed = merge_turn.take(self.project, "s-1", "STO-1")
        self.assertTrue(renewed["held"])
        self.assertLess(merge_turn.age_seconds(renewed["owner"], self.lock()), 60)
        self.assertEqual(sorted(p.name for p in self.lock().parent.iterdir()), ["merge-turn"])

    def test_an_own_stale_turn_is_taken_again_never_rewritten_in_place(self):
        self.write_owner(61)
        (self.lock() / "sentinel").write_text("", encoding="utf-8")
        taken = merge_turn.take(self.project, "s-1", "STO-1")
        self.assertTrue(taken["held"])
        self.assertIsNone(taken["broke"])                                # its own turn, not someone's
        self.assertFalse((self.lock() / "sentinel").exists())            # broken and re-made with mkdir

    def test_a_holder_whose_turn_changed_mid_renewal_does_not_hold(self):
        merge_turn.take(self.project, "s-1", "STO-1")

        def lost(directory, expect, session, ticket, claim=False):        # a breaker and a successor got there first
            successor = {"session": "s-2", "ticket": "STO-2", "since": expect["since"]}
            (directory / "owner.json").write_text(json.dumps(successor), encoding="utf-8")
            return None
        with patch.object(merge_turn, "rewrite", side_effect=lost):
            self.assertFalse(merge_turn.take(self.project, "s-1", "STO-1")["held"])

    def stale(self):
        owner = merge_turn.read_owner(self.lock())
        owner["since"] = (datetime.now(timezone.utc) - timedelta(minutes=61)).strftime("%Y-%m-%dT%H:%M:%SZ")
        (self.lock() / "owner.json").write_text(json.dumps(owner), encoding="utf-8")

    def test_confirm_after_a_break_and_release_does_not_hold(self):
        # A takes and holds past 60 min; B breaks it, rebases, merges and releases. A's pre-merge
        # check must not come back held: a fresh turn would let A merge onto a moved base.
        merge_turn.take(self.project, "s-1", "STO-1")
        self.stale()
        self.assertTrue(merge_turn.take(self.project, "s-2", "STO-2")["held"])
        merge_turn.release(self.project, "s-2")
        confirmed = merge_turn.confirm(self.project, "s-1")
        self.assertEqual((confirmed["held"], confirmed["owner"], confirmed["stale"]), (False, None, False))
        self.assertFalse(self.lock().exists())                          # confirm never creates a turn
        merge_turn.take(self.project, "s-2", "STO-2")
        self.assertEqual(merge_turn.confirm(self.project, "s-1")["owner"]["session"], "s-2")

    def test_confirm_renews_only_the_existing_owner(self):
        merge_turn.take(self.project, "s-1", "STO-1")
        owner = merge_turn.read_owner(self.lock())
        owner["since"] = (datetime.now(timezone.utc) - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        (self.lock() / "owner.json").write_text(json.dumps(owner), encoding="utf-8")
        confirmed = merge_turn.confirm(self.project, "s-1")
        self.assertTrue(confirmed["held"])
        self.assertLess(merge_turn.age_seconds(confirmed["owner"], self.lock()), 60)
        self.stale()                                                     # past 60 min: breakable, so not held
        own = merge_turn.confirm(self.project, "s-1")
        self.assertEqual((own["held"], own["stale"], own["owner"]["session"]), (False, True, "s-1"))
        self.assertEqual(merge_turn.read_owner(self.lock())["session"], "s-1")   # and left alone

    def test_a_broken_holder_does_not_hold_before_its_merge(self):
        merge_turn.take(self.project, "s-1", "STO-1")
        owner = merge_turn.read_owner(self.lock())
        owner["since"] = (datetime.now(timezone.utc) - timedelta(minutes=61)).strftime("%Y-%m-%dT%H:%M:%SZ")
        (self.lock() / "owner.json").write_text(json.dumps(owner), encoding="utf-8")
        self.assertTrue(merge_turn.take(self.project, "s-2", "STO-2")["held"])     # B breaks the stale turn
        again = merge_turn.take(self.project, "s-1", "STO-1")                       # A's pre-merge re-check
        self.assertFalse(again["held"])
        self.assertEqual(again["owner"]["session"], "s-2")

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
        self.assertEqual(run("confirm", "--project", ".").returncode, 0)
        self.assertEqual(run("confirm", "--project", ".", NOTION_DEV_SESSION_ID="s-2").returncode, 1)
        for _ in range(2):
            done = run("release", "--project", ".")
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(run("take", "--project", ".", "--ticket", "STO-1", "--seconds", "541").returncode, 2)
        free = run("confirm", "--project", ".")                          # no turn: confirm never makes one
        self.assertEqual((free.returncode, json.loads(free.stdout)["held"]), (1, False))
        self.assertFalse(self.lock().exists())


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

    def test_the_seen_snapshot_re_arms_the_wait(self):
        since = iso(120)
        self.world({"issue_comments": [{"id": 5, "created_at": iso(60), "body": "unrelated: rebase please"}],
                    "reviews": [{"id": 1, "submitted_at": iso(3600)}]})
        self.assertTrue(workflow.await_review(self.project, 41, since, seconds=0)["changed"])   # by time alone
        seen = self.dir / "seen.json"
        self.assertEqual(workflow.review_seen(self.project, 41, seen)["issue_comments"], 1)
        self.assertEqual(json.loads(seen.read_text(encoding="utf-8"))["issue_comments"], [5])
        began = time.monotonic()
        waited = workflow.await_review(self.project, 41, since, seconds=0.3, seen_file=seen)
        self.assertGreaterEqual(time.monotonic() - began, 0.3)              # it waited: nothing new
        self.assertEqual(waited, {"changed": False, "reviews": 0, "comments": 0})
        world = self.world()
        world["review_comments"] = [{"id": 5, "created_at": iso(0)}]     # same number, another kind: new
        self.world(world)
        self.assertEqual(workflow.await_review(self.project, 41, None, seconds=0, seen_file=seen),
                         {"changed": True, "reviews": 0, "comments": 1})
        with self.assertRaises(Invalid):
            workflow.await_review(self.project, 41, None, seconds=0)
        (self.dir / "bad.json").write_text("[1, 2]", encoding="utf-8")
        with self.assertRaises(Invalid):
            workflow.await_review(self.project, 41, None, seconds=0, seen_file=self.dir / "bad.json")
        # No shell variable survives between Bash calls: both calls name the same fixed path.
        fixed = self.project / ".claude/notion-dev/review-seen-41.json"
        self.assertEqual(workflow.review_seen(self.project, 41)["seen"], str(fixed))
        self.assertTrue(fixed.is_file())
        self.assertEqual(workflow.await_review(self.project, 41, None, seconds=0),
                         {"changed": False, "reviews": 0, "comments": 0})

    RUNNING = ('<!-- codex-pull-request-review-summary -->\n<!-- codex-review-state:v1 {"code_review":{"status":"running"},'
               '"security_review":{"status":null}} -->\n<summary><strong>Codex Review Summary</strong>: \U0001f504 Running</summary>')
    DONE = RUNNING.replace('"running"', '"completed"').replace("\U0001f504 Running", "\u2705 Completed")

    def comment(self, body, edited, number=7):
        self.world({"issue_comments": [{"id": number, "created_at": iso(50), "updated_at": edited, "body": body}]})

    def test_the_answer_can_be_an_edit_of_a_comment_that_was_seen(self):
        for first in (self.RUNNING, self.DONE, "a comment of a person"):
            self.comment(first, iso(40))
            workflow.review_seen(self.project, 41)
            self.assertFalse(workflow.await_review(self.project, 41, None, seconds=0)["changed"])
            self.comment(self.DONE, iso(10))
            for since in (None, iso(30)):                   # made before `since`, edited after it
                self.assertEqual(workflow.await_review(self.project, 41, since, seconds=0),
                                 {"changed": True, "reviews": 0, "comments": 1})

    def test_the_started_comment_alone_is_no_answer(self):
        workflow.review_seen(self.project, 41)
        self.comment(self.RUNNING, iso(40))
        self.assertEqual(workflow.await_review(self.project, 41, None, seconds=0),
                         {"changed": False, "reviews": 0, "comments": 0, "running": True})
        self.comment(self.DONE, iso(10))
        self.assertTrue(workflow.await_review(self.project, 41, None, seconds=0)["changed"])
        self.world({"issue_comments": [{"id": 7, "created_at": iso(50), "updated_at": iso(40), "body": self.RUNNING}],
                    "reviews": [{"id": 1, "submitted_at": iso(5)}]})            # its review is an answer, whatever the cell says
        self.assertTrue(workflow.await_review(self.project, 41, None, seconds=0)["changed"])

    def test_only_the_code_review_says_whether_it_runs(self):
        workflow.review_seen(self.project, 41)
        security = self.RUNNING.replace('"status":"running"', '"status":"completed"').replace('"status":null', '"status":"running"')
        self.assertIn("Running</summary>", security)
        self.comment(security, iso(10))
        self.assertTrue(workflow.await_review(self.project, 41, None, seconds=0)["changed"])
        row = "| \U0001f4dd **%s** | \U0001f504 **%s** since now | `daa75d4` |\n"
        for code, other, answer in (("Running", "Completed", False), ("Completed", "Running", True)):
            self.comment(row % ("Code Review", code) + row % ("Security Review", other), iso(10))       # without the hidden state
            self.assertEqual(workflow.await_review(self.project, 41, None, seconds=0)["changed"], answer)

    def test_a_snapshot_without_times_still_works(self):
        self.comment("a comment of a person", iso(40))
        seen = self.dir / "old.json"
        seen.write_text(json.dumps({"reviews": [], "issue_comments": [7], "review_comments": []}), encoding="utf-8")
        self.assertFalse(workflow.await_review(self.project, 41, None, seconds=0, seen_file=seen)["changed"])

    def test_a_slow_gh_never_outlives_the_budget(self):
        self.world({"delay": 5})
        with patch.object(workflow, "AWAIT_MARGIN_SECONDS", 1):
            began = time.monotonic()
            with self.assertRaisesRegex(Invalid, "gh"):
                workflow.await_review(self.project, 41, iso(60), seconds=0.5)
            self.assertLess(time.monotonic() - began, 3.5)
            began = time.monotonic()
            with self.assertRaisesRegex(Invalid, "gh"):
                workflow.await_ci(self.project, "a" * 40, seconds=0.5)
            self.assertLess(time.monotonic() - began, 3.5)

    def ci_run(self, name, status="completed", conclusion="success", sha="a" * 40):
        return {"databaseId": len(name), "name": name, "status": status, "conclusion": conclusion, "headSha": sha}

    def test_await_ci_waits_for_the_runs_to_settle(self):
        self.world({"runs": [self.ci_run("verify", "in_progress", None), self.ci_run("lint")]})
        self.assertEqual(workflow.await_ci(self.project, "a" * 40, seconds=0),
                         {"state": "pending", "runs": 2, "failed": [], "pending": ["verify"]})
        self.world({"runs": [self.ci_run("verify"), self.ci_run("lint", conclusion="skipped")]})
        self.assertEqual(workflow.await_ci(self.project, "a" * 40, seconds=5)["state"], "success")
        self.world({"runs": [self.ci_run("verify", "in_progress", None), self.ci_run("lint", conclusion="failure")]})
        result = workflow.await_ci(self.project, "a" * 40, seconds=5)
        self.assertEqual((result["state"], result["failed"]), ("failure", ["lint"]))
        call = self.world()["calls"][0]
        self.assertEqual(call[:4], ["run", "list", "--commit", "a" * 40])

    def test_await_ci_cancelled_only_is_superseded_never_failure(self):
        # cancel-in-progress: the record phase's own push cancels the merge commit's run.
        self.world({"runs": [self.ci_run("verify", conclusion="cancelled"), self.ci_run("lint")]})
        result = workflow.await_ci(self.project, "a" * 40, seconds=0)
        self.assertEqual((result["state"], result["failed"]), ("superseded", ["verify"]))
        self.world({"runs": [self.ci_run("verify", conclusion="cancelled"), self.ci_run("lint", "in_progress", None)]})
        self.assertEqual(workflow.await_ci(self.project, "a" * 40, seconds=0)["state"], "pending")
        self.world({"runs": [self.ci_run("verify", conclusion="cancelled"), self.ci_run("lint", conclusion="failure")]})
        result = workflow.await_ci(self.project, "a" * 40, seconds=0)
        self.assertEqual((result["state"], result["failed"]), ("failure", ["verify", "lint"]))

    def test_await_ci_polls_until_green(self):
        self.world({"runs": [self.ci_run("verify", "queued", None)],
                    "then": {"runs": [self.ci_run("verify")]}, "stage_after": 1})
        self.assertEqual(workflow.await_ci(self.project, "a" * 40, seconds=10)["state"], "success")
        self.assertGreater(len(self.world()["calls"]), 1)

    def workflow_file(self, name, text):
        directory = self.project / ".github/workflows"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_text(text, encoding="utf-8")

    def test_await_ci_branch_reads_its_newest_head(self):
        # `gh run list --branch` is history: the branch's head comes from origin, its runs by that sha.
        origin = self.dir / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True, capture_output=True)
        self.workflow_file("verify.yml", "name: verify\non: [push]\njobs: {}\n")
        head = self.commit("push workflow")
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "origin", "HEAD:refs/heads/main")
        older = "b" * 40
        self.world({"runs": [self.ci_run("verify", sha=older)]})            # green, but not the head's
        self.assertEqual(workflow.await_ci(self.project, "main", seconds=0)["state"], "pending")
        self.assertEqual(self.world()["calls"][0][2:4], ["--commit", head])
        self.world({"runs": [self.ci_run("verify", sha=head), self.ci_run("verify", conclusion="failure", sha=older)]})
        self.assertEqual(workflow.await_ci(self.project, "main", seconds=0)["state"], "success")
        self.git("remote", "remove", "origin")                               # an unreadable head is never green
        with self.assertRaises(Invalid):
            workflow.await_ci(self.project, "main", seconds=0)

    def commit(self, message="ci"):
        self.git("add", "-A")
        self.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", message)
        return subprocess.run(["git", "-C", str(self.project), "rev-parse", "HEAD"], check=True, capture_output=True,
                              encoding="utf-8").stdout.strip()

    def test_no_runs_is_none_only_without_a_push_workflow(self):
        self.world({"runs": []})
        bare = self.commit("no workflows")
        self.assertEqual(workflow.await_ci(self.project, bare, seconds=0)["state"], "none")
        self.workflow_file("pr.yml", "name: pr\non:\n  pull_request:\n    branches: [main]\njobs: {}\n")
        pr_only = self.commit("pull_request only")
        self.assertEqual(workflow.await_ci(self.project, pr_only, seconds=0)["state"], "none")
        self.workflow_file("verify.yml", "name: verify\non: [push, pull_request]\njobs: {}\n")
        pushes = self.commit("push workflow")
        self.assertEqual(workflow.await_ci(self.project, pushes, seconds=0)["state"], "pending")      # not listed yet
        began = time.monotonic()
        self.assertEqual(workflow.await_ci(self.project, pushes, seconds=0.3)["state"], "pending")    # time alone never none
        self.assertGreaterEqual(time.monotonic() - began, 0.3)
        self.assertEqual(workflow.await_ci(self.project, "f" * 40, seconds=0)["state"], "pending")    # not available here

    def test_the_workflows_come_from_the_awaited_ref_not_the_working_tree(self):
        self.world({"runs": []})
        self.workflow_file("verify.yml", "on:\n  push:\n")
        adds = self.commit("the ticket adds the first push workflow")
        self.git("rm", "-q", "-r", ".github")
        bare = self.commit("the primary's tree has none")
        self.assertFalse((self.project / ".github").exists())
        self.assertEqual(workflow.await_ci(self.project, adds, seconds=0)["state"], "pending")
        self.assertTrue(workflow.push_ci_configured(self.project, adds))
        self.assertFalse(workflow.push_ci_configured(self.project, bare))
        self.workflow_file("verify.yml", "on:\n  push:\n")                # the working tree alone proves nothing
        self.assertFalse(workflow.push_ci_configured(self.project, bare))
        real = workflow.git_within

        def failing(project, args, budget_end, cap=30):                   # a git read that fails is not "no CI"
            if args[0] in ("ls-tree", "show"):
                return subprocess.CompletedProcess(args, 128, b"", b"fatal")
            return real(project, args, budget_end, cap)
        with patch.object(workflow, "git_within", side_effect=failing):
            self.assertTrue(workflow.push_ci_configured(self.project, bare))
            self.assertTrue(workflow.push_ci_configured(self.project, adds))

    def test_push_triggers_are_read_conservatively(self):
        cases = {"on: push\n": True, "'on':\n  push:\n    branches: [main]\n": True,
                 "on:\n  - pull_request\n  - push\n": True, "on:\n  workflow_dispatch:\n  pull_request:\n": False,
                 "on: [pull_request]\n": False, "true:\n  push:\n": True, "name: x\njobs: {}\n": True,
                 "on: ${{ weird }}\n": True, "on:\n": True, "on: pull_request # not push\n": False,
                 "on:\n  pull_request:\n# ci also on push\n  push:\n": True,
                 "on:\n  pull_request:\n    # indented comment\n  push:\n": True,
                 "# on: push\non:\n  pull_request:\n": False}
        for text, pushes in cases.items():
            self.assertEqual(workflow.triggers_on_push(text), pushes, text)
        bare = self.commit("none")
        self.assertFalse(workflow.push_ci_configured(self.project, bare))
        self.workflow_file("notes.txt", "on: push\n")                    # not a workflow file
        self.assertFalse(workflow.push_ci_configured(self.project, self.commit("notes")))
        self.workflow_file("ci.yaml", "on:\n  push:\n")
        self.assertTrue(workflow.push_ci_configured(self.project, self.commit("ci")))

    def changed(self, *paths, message="change"):
        for path in paths:
            target = self.project / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(message, encoding="utf-8")
        return self.commit(message)

    def merge_strategy(self, value=None):
        directory = self.project / ".claude"
        directory.mkdir(exist_ok=True)
        config = {"git": {"mergeStrategy": value}} if value else {}
        (directory / "notion-dev.config.json").write_text(json.dumps(config), encoding="utf-8")

    def test_path_filters_need_a_strategy_that_pushes_one_commit_per_merge(self):
        self.world({"runs": []})
        self.workflow_file("v.yml", "on:\n  push:\n    paths: ['src/**']\njobs: {}\n")
        self.commit("filtered workflow")
        self.changed("src/app.py", message="the first rebased commit")
        head = self.changed("README.md", message="the second rebased commit")
        state = lambda: workflow.await_ci(self.project, head, seconds=0)["state"]
        self.assertEqual(state(), "pending")                       # no config: nothing is filtered
        self.merge_strategy("rebase")
        self.assertEqual(state(), "pending")
        for value in (None, "squash", "merge"):                    # None: the key is absent, squash
            self.merge_strategy(value)
            self.assertEqual(state(), "none", value)

    def test_push_path_filter_that_excludes_the_commit_means_no_ci(self):
        self.world({"runs": []})
        self.merge_strategy("squash")
        state = lambda ref: workflow.await_ci(self.project, ref, seconds=0)["state"]
        self.workflow_file("v.yml", "on:\n  push:\n    branches: [main]\n    paths:\n      - 'src/**'\n"
                                    "      - \"*.py\"\njobs: {}\n")
        self.commit("filtered workflow")
        self.assertEqual(state(self.changed("docs/a.md", "docs/b.py", message="docs")), "none")
        self.assertEqual(state(self.changed("src/deep/a.c", message="src")), "pending")
        self.assertEqual(state(self.changed("top.py", message="top")), "pending")
        self.workflow_file("v.yml", "on:\n  push:\n    paths-ignore: ['docs/**', README.md]\njobs: {}\n")
        self.commit("ignoring workflow")
        ignored = self.changed("docs/c.md", "README.md", message="ignored")
        self.assertEqual(state(ignored), "none")
        self.assertEqual(state(self.changed("docs/d.md", "lib/x", message="mixed")), "pending")
        # a branch head may be a multi-commit push: its one commit cannot decide the filter
        origin = self.dir / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True, capture_output=True)
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "origin", ignored + ":refs/heads/side")
        self.assertEqual(state("side"), "pending")
        self.assertTrue(workflow.push_ci_configured(self.project, ignored))
        self.assertFalse(workflow.push_ci_configured(self.project, ignored, merge_commit=True))

    def test_unreadable_path_filters_count_as_configured(self):
        self.commit("base2")
        docs = self.changed("docs/a.md", message="docs")
        cannot = ["paths: ['src/**', '!src/x']", "paths: ['src/?.py']", "paths: ['src/[ab]']", "paths: *anchor",
                  "paths: ['${{ x }}']", "paths: []", "paths:", "paths: ['src/**']\n    paths-ignore: [docs]"]
        for block in cannot:
            text = "on:\n  push:\n    " + block + "\n"
            self.assertTrue(workflow.triggers_on_push(text, ["docs/a.md"]), block)
        flow = "on:\n  push: {paths: ['src/**']}\n"
        self.assertTrue(workflow.triggers_on_push(flow, ["docs/a.md"]))
        readable = "on:\n  pull_request:\n    paths: [docs]\n  push:\n    paths:\n    - src/**\n"
        self.assertFalse(workflow.triggers_on_push(readable, ["docs/a.md"]))
        self.assertTrue(workflow.triggers_on_push(readable, None))
        self.assertTrue(workflow.triggers_on_push(readable, ["docs/a.md"] * 300 + ["src/a"]))
        self.assertIsNone(workflow.pushed_files(self.project, "f" * 40, time.monotonic() + 30))
        self.assertEqual(workflow.pushed_files(self.project, docs, time.monotonic() + 30), ["docs/a.md"])

    def test_await_ci_reads_the_workflows_at_the_head_whose_runs_it_queried(self):
        origin = self.dir / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True, capture_output=True)
        self.workflow_file("verify.yml", "on:\n  push:\n")
        self.commit("push workflow")
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "origin", "HEAD:refs/heads/main")
        self.world({"runs": []})
        real = workflow.branch_head

        def then_the_branch_moves(project, branch, budget_end):
            head = real(project, branch, budget_end)
            self.git("rm", "-q", "-r", ".github")
            self.commit("the next push drops the workflow")
            self.git("push", "-q", "origin", "HEAD:refs/heads/main")
            return head
        with patch.object(workflow, "branch_head", side_effect=then_the_branch_moves):
            self.assertEqual(workflow.await_ci(self.project, "main", seconds=0)["state"], "pending")

    def test_await_ci_failed_read_is_never_green(self):
        self.world({"fail_next": 100, "runs": [self.ci_run("verify")]})
        with self.assertRaisesRegex(Invalid, "never 'no change' or green"):
            workflow.await_ci(self.project, "a" * 40, seconds=0)
        self.world({"fail_next": 1, "runs": [self.ci_run("verify")]})
        self.assertEqual(workflow.await_ci(self.project, "a" * 40, seconds=0)["state"], "success")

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
        self.world({"runs": [{"name": "verify", "status": "in_progress", "conclusion": None, "headSha": "a" * 40}]})
        ci = subprocess.run([sys.executable, str(WORKFLOW), "await-ci", "--project", ".", "--ref", "a" * 40, "--seconds", "0"],
                            capture_output=True, encoding="utf-8", cwd=str(self.project))
        self.assertEqual(ci.returncode, 1, ci.stderr)                    # pending: run it again
        self.assertEqual(ci.stdout.count("\n"), 1)
        self.assertEqual(json.loads(ci.stdout)["state"], "pending")


if __name__ == "__main__":
    unittest.main()
