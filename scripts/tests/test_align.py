"""`/notion-dev:align`: the approved-fixes file (`align.py`) and clearing a finished run (`workflow.py dismiss-run`)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from test_card import SCRIPTS, Repo, iso, run, write
from test_facts_card import FAKE_GH
import align
import card
import fake_github
import ticket_model
from ticket_store import Store
import workflow

NAME = "fix-0123456789.json"
DIRECT = [{"id": "a1", "kind": "set_ticket_status", "args": {"key": "STO-1", "status": "merged"}},
          {"id": "a2", "kind": "close_epic", "args": {"key": "STO-2"}}]
FIXES = [{"id": "a3", "kind": "clear_run", "args": {"key": "STO-3"}},
         {"id": "a4", "kind": "add_fact", "args": {"fact": "The upgrade finished on 2026-12-21.", "source": "src:0:x"}}]


def body(fixes=FIXES, **extra):
    return dict({"version": 1, "created": iso(), "results": {},
                 "fixes": [dict({"reason": "r", "source": {"label": "mail of Dec 21", "link": ""}}, **f) for f in fixes]}, **extra)


class FileTests(Repo):
    def file(self, content, name=NAME):
        path = self.root / ".claude/notion-dev/align" / name
        write(path, content if isinstance(content, str) else json.dumps(content))
        return path

    def cli(self, *argv):
        done = subprocess.run([sys.executable, str(SCRIPTS / "align.py"), *argv, "--root", str(self.root)],
                              capture_output=True, encoding="utf-8")
        return done.returncode, done.stdout, done.stderr

    def test_read_prints_every_kind(self):
        self.file(body())
        code, out, err = self.cli("read", "--file", NAME)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([f["kind"] for f in json.loads(out)["fixes"]], list(align.KINDS))

    def test_a_fix_for_the_window_is_answered_and_the_others_go_on(self):
        path = self.file(body(DIRECT + FIXES))
        code, out, err = self.cli("read", "--file", NAME)
        self.assertEqual((code, [f["id"] for f in json.loads(out)["fixes"]]), (0, ["a3", "a4"]), err)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["results"],
                         {i: {"status": "skipped", "reason": "this is applied in the window"} for i in ("a1", "a2")})

    def test_a_file_with_fixes_for_the_window_only_is_refused(self):
        for fix in DIRECT:
            self.file(body([fix]))
            self.assertEqual(self.cli("read", "--file", NAME), (2, "", "this is applied in the window\n"))

    def test_an_earlier_result_of_a_window_fix_stays(self):
        old = {"status": "done", "reason": "moved in the window"}
        path = self.file(body(DIRECT + FIXES, results={"a1": old}))
        self.cli("read", "--file", NAME)
        results = json.loads(path.read_text(encoding="utf-8"))["results"]
        self.assertEqual((results["a1"], results["a2"]["status"]), (old, "skipped"))

    def test_read_leaves_out_what_is_done(self):
        self.file(body(results={"a3": {"status": "done", "reason": ""}, "a4": {"status": "failed", "reason": "x"}}))
        self.assertEqual([f["id"] for f in json.loads(self.cli("read", "--file", NAME)[1])["fixes"]], ["a4"])
        self.file(body(results={i: {"status": "done", "reason": ""} for i in ("a3", "a4")}))
        self.assertEqual(self.cli("read", "--file", NAME)[0], 2)

    def test_read_leaves_nothing_that_could_pose_as_an_argument(self):
        fix = {"id": "a", "kind": "add_fact", "args": {"fact": 'It "works"\n" --source you', "source": "src:0:x"},
               "reason": "r", "source": {"label": 'Re: x" --source you', "link": ""}}
        self.file(body([fix]))
        [read] = json.loads(self.cli("read", "--file", NAME)[1])["fixes"]
        self.assertEqual((read["args"]["fact"], read["source"]["label"]), ("It 'works' ' -source you", "Re: x' -source you"))

    def test_read_refuses(self):
        def spoil(**args):
            return body([dict(FIXES[0], args=dict(FIXES[0]["args"], **args))])
        for name, content in (("version", body(version=2)), ("kind", body([dict(FIXES[0], kind="delete")])),
                              ("key", spoil(key="STO-1; rm")),
                              ("extra", spoil(extra="x")), ("json", "{"), ("empty", body([])),
                              ("twice", body([FIXES[0], FIXES[0]]))):
            with self.subTest(name):
                self.file(content)
                code, out, err = self.cli("read", "--file", NAME)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.strip())

    def test_read_refuses_a_name_that_is_a_path(self):
        self.file(body())
        for name in ("../align/" + NAME, "..\\\\" + NAME, "/etc/passwd", "a.json", NAME + "x"):
            self.assertEqual(self.cli("read", "--file", name)[0], 2, name)

    def test_read_refuses_a_symlink(self):
        real = self.file(body(), "other-0123456789.json")
        try:
            os.symlink(str(real), str(real.with_name(NAME)))
        except (OSError, NotImplementedError):
            self.skipTest("no symlinks here")
        self.assertEqual(self.cli("read", "--file", NAME)[0], 2)

    def test_results_add_up(self):
        path = self.file(body())
        self.assertEqual(self.cli("result", "--file", NAME, "--id", "zz", "--status", "done", "--reason", "")[0], 2)
        self.assertEqual(self.cli("result", "--file", NAME, "--id", "a3", "--status", "done", "--reason", "")[0], 0)
        self.assertEqual(self.cli("result", "--file", NAME, "--id", "a4", "--status", "skipped", "--reason", "open children")[0], 0)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["results"],
                         {"a3": {"status": "done", "reason": ""}, "a4": {"status": "skipped", "reason": "open children"}})


class DismissTests(Repo):
    def setUp(self):
        super().setUp()
        self.world = Path(self.temp.name) / "world.json"
        for name, value in (("NOTION_DEV_GH_FAKE", str(FAKE_GH)), ("NOTION_DEV_FAKE_GH_WORLD", str(self.world))):
            os.environ[name] = value
            self.addCleanup(os.environ.pop, name, None)
        self.tree = self.root.parent / "repo-worktrees" / "Demo-STO-5"
        run("worktree", "add", "-q", "-b", "ticket/STO-5-x", str(self.tree), cwd=self.root)
        self.head = run("rev-parse", "HEAD", cwd=self.tree).stdout.strip()
        self.pr()

    def pr(self, state="MERGED", head=None):
        write(self.world, json.dumps({"pr": {"state": state, "headRefOid": head or self.head, "headRefName": "ticket/STO-5-x"}}))

    def stopped(self, **extra):
        self.marker("STO-5", **dict({"state": "stopped", "phase": "record", "heartbeat": iso(9000), "run": "STO-5",
                                     "branch": "ticket/STO-5-x", "worktree": str(self.tree)}, **extra))

    def state(self):
        return json.loads((self.root / ".claude/notion-dev/runs/STO-5.json").read_text(encoding="utf-8"))

    def dismiss(self):
        return workflow.dismiss_run(str(self.root), "STO-5", 7, "ticket is done")

    def test_a_stopped_run_is_marked_and_its_worktree_removed(self):
        self.stopped()
        result = self.dismiss()
        self.assertEqual((self.state()["state"], self.state()["phase"], self.state()["cause"]),
                         ("dismissed", "record", "ticket is done"))
        self.assertIn("dismissed_at", self.state())
        self.assertFalse(self.tree.exists())
        self.assertTrue(result["worktree_removed"])
        self.assertEqual(card.inflight(self.root)["items"], [])

    def test_a_run_whose_session_died_counts_as_stopped(self):
        self.stopped(state="running")
        self.dismiss()
        self.assertEqual(self.state()["state"], "dismissed")

    def test_refusals_change_nothing(self):
        for name, marker, pr in (("live", {"state": "running", "heartbeat": iso(1)}, {}), ("complete", {"state": "complete"}, {}),
                                 ("open pr", {}, {"state": "OPEN"}), ("other branch", {"branch": "ticket/STO-6-y"}, {})):
            with self.subTest(name):
                self.stopped(**marker)
                self.pr(**pr)
                before = self.state()
                with self.assertRaises(workflow.Invalid):
                    self.dismiss()
                self.assertEqual(self.state(), before)
                self.assertTrue(self.tree.exists())

    def test_the_claim_is_given_back_also_by_a_second_try(self):
        found = {"state": "MERGED", "headRefOid": self.head, "headRefName": "ticket/STO-5-x"}
        world = fake_github.World(Path(self.temp.name) / "github.json")
        body = "Sell."
        number = world.add_issue("[STO-5] Cart", body)
        world.add_comment(number, ticket_model.marker("accept", ticket_model.fingerprint("[STO-5] Cart", body)))
        write(self.root / ".claude/notion-dev.config.json", json.dumps(
            {"project": {"key": "STO"}, "tickets": {"repo": "dana/shop", "owner": "dana", "delivers": True}}))
        claims = lambda: [ref for ref in world.load()["refs"] if "claims" in ref]
        with mock.patch.dict(os.environ, world.env()), mock.patch.object(workflow, "gh_values", return_value=[found]):
            Store(self.root).claim("STO-5", "r1")
            self.stopped()
            world.signed_out = True
            result = self.dismiss()
            self.assertEqual((self.state()["state"], result["worktree_removed"], len(claims())), ("dismissed", True, 1))
            self.assertIn("claim of STO-5 may still be on GitHub", result["claim"])
            world.signed_out, before = False, self.state()
            for _ in range(2):
                self.assertIn("STO-5 can start", self.dismiss()["claim"])
                self.assertEqual((claims(), self.state()), ([], before))

    def test_a_run_without_a_merged_pull_request_keeps_its_worktree(self):
        self.stopped()
        before = self.state()
        for free, message in ((align.Refused("STO-5 is still open"), "still open"), ([{"key": "STO-5", "pr": 7}], "#7")):
            with mock.patch.object(align, "clearable", side_effect=free), self.assertRaisesRegex(ValueError, message):
                workflow.dismiss_run(str(self.root), "STO-5", 0, "x")
            self.assertEqual(self.state(), before)
        with mock.patch.object(align, "clearable", return_value={"key": "STO-5", "pr": 0}) as rule:
            for _ in range(2):          # the second try only gives the claim back
                result = workflow.dismiss_run(str(self.root), "STO-5", 0, "x")
                self.assertEqual((self.state()["state"], result["worktree_removed"], self.tree.exists()), ("dismissed", False, True))
                for part in ("no merged PR", str(self.tree), "ticket/STO-5-x"):
                    self.assertIn(part, result["worktree_kept"])
                self.assertIs(self.state()["merged"], False)
        self.assertEqual(rule.call_count, 1)
        write(self.tree / "new.txt", "work")
        self.dismiss()                  # its pull request was merged since
        self.assertIs(self.state()["merged"], True)

    def test_commits_the_merge_does_not_have_are_not_called_merged(self):
        self.stopped()
        write(self.tree / "new.txt", "work")
        run("add", ".", cwd=self.tree)
        run("commit", "-qm", "more", cwd=self.tree)
        self.assertIn("commits", self.dismiss()["worktree_kept"])       # an older merge of the branch, or work after it
        self.assertIs(self.state()["merged"], False)
        [item] = card.inflight(self.root)["items"]
        self.assertEqual((item["kind"], item["resume"]), ("worktree", None))
        self.assertIn(card.NOT_MERGED, item["note"])
        self.pr(head=run("rev-parse", "HEAD", cwd=self.tree).stdout.strip())
        self.assertTrue(self.dismiss()["worktree_removed"])
        self.assertIs(self.state()["merged"], True)

    def test_a_record_that_cannot_be_read_is_refused_as_work_says(self):
        for text in ("{", "[]"):
            write(self.root / ".claude/notion-dev/runs/STO-5.json", text)
            self.assertIn("the record of the run of STO-5 is damaged", align.left_of(self.root, "STO-5", None, True))

    def test_a_missing_run_is_refused(self):
        with self.assertRaises(workflow.Invalid):
            self.dismiss()

    def test_uncommitted_or_unmerged_work_keeps_the_worktree(self):
        write(self.tree / "new.txt", "work")
        self.stopped()
        result = self.dismiss()
        self.assertTrue(self.tree.exists())
        self.assertFalse(result["worktree_removed"])
        self.assertIn("uncommitted", result["worktree_kept"])
        self.assertEqual([i["kind"] for i in card.inflight(self.root)["items"]], ["leftover-worktree"])
        (self.tree / "new.txt").unlink()
        self.pr(head="0" * 40)
        self.stopped()
        self.assertIn("commits", self.dismiss()["worktree_kept"])


if __name__ == "__main__":
    unittest.main()
