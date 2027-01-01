"""pr_gate.py: review-and-merge's pre-merge GitHub checks as one call (spec §5.10).

Runs in the merge turn after the rebase and `workflow.py verify`, before `merge-turn confirm`.
`gh` is scripts/tests/fake_gh.py through $NOTION_DEV_GH_FAKE; git is a real bare origin + clone.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import pr_gate

SCRIPT = ROOT / "plugins/notion-dev/scripts/pr_gate.py"
FAKE_GH = Path(__file__).resolve().parent / "fake_gh.py"


def run(*argv):
    return subprocess.run(list(argv), check=True, capture_output=True, encoding="utf-8").stdout.strip()


def thread(resolved, number=1):
    return {"id": "T" + str(number), "isResolved": resolved, "comments": {"nodes": [{"databaseId": number}]}}


class Gate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-pr-gate-")
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.origin, self.tree, self.other = base / "origin.git", base / "pr", base / "other"
        run("git", "init", "-q", "--bare", "-b", "main", str(self.origin))
        run("git", "clone", "-q", str(self.origin), str(self.other))
        self.commit(self.other, "base")
        self.git(self.other, "push", "-q", "origin", "HEAD:main")
        run("git", "clone", "-q", str(self.origin), str(self.tree))
        self.git(self.tree, "checkout", "-q", "-b", "feature")
        self.head = self.commit(self.tree, "change")
        self.world_path = base / "world.json"
        self.body = "## Summary\nchange\n"
        self.body_file = base / "pr-body.md"
        self.body_file.write_bytes(self.body.encode("utf-8"))
        self.world = {"pr": {"headRefOid": self.head, "baseRefName": "main", "state": "OPEN", "isDraft": False,
                             "body": self.body},
                      "checks_required": [{"name": "verify", "bucket": "pass", "state": "SUCCESS"}],
                      "checks_all": [{"name": "verify", "bucket": "pass", "state": "SUCCESS"},
                                     {"name": "lint", "bucket": "skipping", "state": "SKIPPED"}],
                      "thread_pages": [[thread(True, 1)]]}
        env = patch.dict(os.environ, {"NOTION_DEV_GH_FAKE": str(FAKE_GH), "NOTION_DEV_FAKE_GH_WORLD": str(self.world_path)})
        env.start()
        self.addCleanup(env.stop)

    def git(self, where, *args):
        return run("git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@t", *args)

    def commit(self, where, message):
        with (Path(where) / "f.txt").open("a", encoding="utf-8") as stream:
            stream.write(message + "\n")
        self.git(where, "add", "-A")
        self.git(where, "commit", "-q", "-m", message)
        return self.git(where, "rev-parse", "HEAD")

    def check(self, **kw):
        with self.world_path.open("w", encoding="utf-8") as stream:
            json.dump(self.world, stream)
        return pr_gate.check(self.tree, 7, **kw)

    def calls(self):
        return json.loads(self.world_path.read_text(encoding="utf-8"))["calls"]


class GateTests(Gate):
    def test_passes_when_everything_holds(self):
        result = self.check(head=self.head, base="main")
        self.assertEqual(result["reasons"], [])
        self.assertTrue(result["passed"])
        self.assertEqual((result["head"], result["threads"]), (self.head, {"total": 1, "unresolved": 0}))

    def test_pr_gate_paginates_threads(self):
        self.world["thread_pages"] = [[thread(True, 1), thread(True, 2)], [thread(True, 3)], [thread(False, 4)]]
        result = self.check()
        self.assertFalse(result["passed"])
        self.assertEqual(result["threads"], {"total": 4, "unresolved": 1})
        self.assertIn("1 unresolved review thread", " ".join(result["reasons"]))
        cursors = [next((a for a in call if a.startswith("cursor=")), None) for call in self.calls() if call[:2] == ["api", "graphql"]]
        self.assertEqual(cursors, [None, "cursor=c1", "cursor=c2"])

    def test_body_must_equal_the_frozen_body(self):
        self.assertTrue(self.check(body_file=self.body_file)["passed"])
        self.world["pr"]["body"] = self.body.replace("\n", "\r\n")          # CRLF alone is no difference
        self.assertTrue(self.check(body_file=self.body_file)["passed"])
        for edited in (self.body + "edited by hand\n", self.body.rstrip("\n"), " " + self.body):
            self.world["pr"]["body"] = edited
            result = self.check(body_file=self.body_file)
            self.assertFalse(result["passed"], repr(edited))
            self.assertIn("live PR body differs", " ".join(result["reasons"]))

    def test_the_footer_of_claude_code_is_no_difference(self):
        made = "\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)"
        link = "https://claude.ai/code/session_01AbCdEf"
        said = lambda: self.check(body_file=self.body_file)
        for footer in (made, made + "\n\n" + link, link, "Generated with Claude Code\n"):
            self.world["pr"]["body"] = self.body + "\n" + footer
            self.assertEqual(said()["reasons"], [], footer)
        kept = self.body_file
        frozen = kept.read_bytes()
        kept.write_bytes(frozen + ("\n" + made + "\n").encode("utf-8"))           # the session froze it with the footer
        self.world["pr"]["body"] = self.body
        self.assertTrue(said()["passed"])
        kept.write_bytes(frozen)
        for body in (self.body + "\n" + made + "\nmore", made + "\n\n" + self.body, "x" + self.body + "\n" + made, self.body + "\nGenerated with care",
                     self.body + "\n" + made + " and approved", self.body + "\n" + link + " x", self.body + "\nCloses #4\n\n" + made):
            self.world["pr"]["body"] = body
            self.assertIn("live PR body differs", " ".join(said()["reasons"]), body)

    def test_head_moved_since_review(self):
        result = self.check(head="0" * 40)
        self.assertFalse(result["passed"])
        self.assertIn("head", " ".join(result["reasons"]))

    def test_head_defaults_to_the_worktree_head(self):
        self.world["pr"]["headRefOid"] = "f" * 40
        result = self.check()
        self.assertFalse(result["passed"])
        self.assertIn("live PR head " + "f" * 40, " ".join(result["reasons"]))

    def test_retargeted_base(self):
        self.world["pr"]["baseRefName"] = "release"
        self.assertIn("base", " ".join(self.check(base="main")["reasons"]))

    def test_base_moved_past_the_branch(self):
        self.commit(self.other, "upstream")
        self.git(self.other, "push", "-q", "origin", "HEAD:main")
        result = self.check()
        self.assertFalse(result["passed"])
        self.assertIn("origin/main is not contained", " ".join(result["reasons"]))

    def test_required_check_pending_or_failing(self):
        self.world["checks_required"] = [{"name": "verify", "bucket": "pending", "state": "IN_PROGRESS"}]
        self.assertIn("required check pending: verify", self.check()["reasons"])
        self.world["checks_required"] = [{"name": "verify", "bucket": "fail", "state": "FAILURE"}]
        self.assertIn("required check failed: verify", self.check()["reasons"])

    def test_optional_checks_fail_blocks_pending_does_not(self):
        self.world["checks_all"].append({"name": "docs", "bucket": "pending", "state": "QUEUED"})
        self.assertTrue(self.check()["passed"])
        self.world["checks_all"].append({"name": "e2e", "bucket": "fail", "state": "FAILURE"})
        self.assertIn("check failed: e2e", self.check()["reasons"])

    def test_no_checks_reported_satisfies_the_gate(self):
        # gh 2.97's real texts: `--required` names "required checks"; the plain call does not.
        self.world["checks_required"] = {"exit": 1, "stderr": "no required checks reported on the 'feature' branch\n"}
        self.world["checks_all"] = {"exit": 1, "stderr": "no checks reported on the 'feature' branch\n"}
        self.assertTrue(self.check()["passed"])

    def test_no_required_checks_beside_real_optional_checks(self):
        self.world["checks_required"] = {"exit": 1, "stderr": "no required checks reported on the 'feature' branch\n"}
        self.assertTrue(self.check()["passed"])
        self.assertEqual(self.check()["required_checks"], 0)

    def test_a_failed_read_never_passes(self):
        self.world["checks_required"] = {"exit": 1, "stderr": "HTTP 502: bad gateway\n"}
        result = self.check()
        self.assertFalse(result["passed"])
        self.assertIn("required checks could not be read", " ".join(result["reasons"]))

    def test_a_failed_thread_read_is_not_zero_threads(self):
        self.world["thread_pages"] = [[thread(True, 1)], "not a page"]
        result = self.check()
        self.assertFalse(result["passed"])
        self.assertIn("review threads could not be read", " ".join(result["reasons"]))
        self.assertIsNone(result["threads"])

    def test_closed_or_draft(self):
        self.world["pr"].update(state="MERGED", isDraft=True)
        reasons = " ".join(self.check()["reasons"])
        self.assertIn("PR is MERGED", reasons)
        self.assertIn("draft", reasons)


class CliTests(Gate):
    def cli(self, *extra):
        with self.world_path.open("w", encoding="utf-8") as stream:
            json.dump(self.world, stream)
        return subprocess.run([sys.executable, str(SCRIPT), "check", "--project", str(self.tree), "--pr", "7", *extra],
                              capture_output=True, encoding="utf-8")

    def test_cli_exit_codes(self):
        done = self.cli("--head", self.head, "--body-file", str(self.body_file))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)["passed"])
        state = self.body_file.parent / "run/state.json"
        missing = self.cli("--head", self.head, "--state", str(state))
        self.assertEqual(missing.returncode, 2)                 # no frozen body: never a silent skip
        self.assertIn("pr-body --state", missing.stderr)
        state.parent.mkdir()
        (state.parent / "pr-body.md").write_bytes(self.body.encode("utf-8"))
        self.assertEqual(self.cli("--head", self.head, "--state", str(state)).returncode, 0)
        self.world["pr"]["body"] = "edited live"
        self.assertEqual(self.cli("--head", self.head, "--state", str(state)).returncode, 1)
        self.world["pr"]["body"] = self.body
        self.world["thread_pages"] = [[thread(False)]]
        done = self.cli()
        self.assertEqual(done.returncode, 1)
        self.assertFalse(json.loads(done.stdout)["passed"])



class AttributionTests(unittest.TestCase):
    LINK = "https://claude.ai/code/session_01AbCdEf"

    def test_only_a_trailing_session_link_is_adopted(self):
        import review_inputs
        body = "## Summary\n\nOne change.\n"
        made = "\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)\n"
        for live in (body + "\n" + made, body + "\n" + made + "\n" + self.LINK, body + "\n" + self.LINK, body + self.LINK + "\n", body.rstrip() + "\r\n\r\n" + self.LINK):
            self.assertTrue(review_inputs.attribution_only(body, live), live)
        for live in (body, body + "extra line", body + "\n" + self.LINK + "\nmore", body.replace("One", "Two") + self.LINK,
                     "intro\n" + body + self.LINK, body + "https://example.com/session_x", body + self.LINK + "x y"):
            self.assertFalse(review_inputs.attribution_only(body, live), live)

if __name__ == "__main__":
    unittest.main()
