"""Catch-up: merges on the base that no record step ever saw."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import catchup
from runtime import Invalid

WORKFLOW = ROOT / "plugins/notion-dev/scripts/workflow.py"
FIXTURE = ROOT / "scripts/fixtures/knowledge/valid"
CONFIG = {"project": {"key": "STO", "name": "demo"}, "git": {"baseBranch": "main"}, "knowledge": {"dir": "knowledge"}}
DAY = 86400


class Repo(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-catchup-")
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name).resolve() / "p"
        (self.project / ".claude").mkdir(parents=True)
        self.config(CONFIG)
        self.git("init", "-q", "-b", "main")
        with (self.project / ".git/info/exclude").open("a", encoding="utf-8") as stream:
            stream.write(".claude/\n")      # the config is the test's, not a commit's
        self.n = 0
        self.commit("base", {"README.md": "x"}, age=100)

    def config(self, value):
        (self.project / ".claude/notion-dev.config.json").write_text(json.dumps(value), encoding="utf-8")

    def git(self, *args, env=None):
        return subprocess.run(["git", "-C", str(self.project), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              check=True, encoding="utf-8", stdout=subprocess.PIPE,
                              env={**os.environ, **(env or {})}).stdout.strip()

    def commit(self, message, files, age=0):
        self.n += 1
        for name, text in files.items():
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text + str(self.n), encoding="utf-8")
        self.git("add", "-A")
        when = str(int(time.time() - age * DAY)) + " +0000"
        self.git("commit", "-q", "-m", message, env={"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        return self.git("rev-parse", "HEAD")

    def listed(self, **kw):
        return catchup.unrecorded(self.project, "main", **kw)


class UnrecordedTests(Repo):
    def test_lists_merge_without_trailer(self):
        sha = self.commit("feat: thing STO-12 (#34)", {"src/a.py": "a"}, age=1)
        out = self.listed()
        self.assertEqual(out["unrecorded"], [{"sha": sha, "subject": "feat: thing STO-12 (#34)", "pr": 34, "ticket": "STO-12"}])
        self.assertEqual(out["bound"], {"kind": "window", "days": 30, "commits": 200, "truncated": False})

    def test_recorded_merge_excluded(self):
        sha = self.commit("feat: thing STO-12 (#34)", {"src/a.py": "a"}, age=2)
        self.commit("docs(knowledge): capture STO-12\n\nNotion-Dev-Recorded: " + sha, {"knowledge/c.md": "c"}, age=1)
        later = self.commit("fix: later (#35)", {"src/b.py": "b"})
        self.assertEqual([m["sha"] for m in self.listed()["unrecorded"]], [later])

    def test_a_bypassed_merge_before_a_recorded_one_is_still_listed(self):
        a = self.commit("chore: bypassed (#1)", {"src/a.py": "a"}, age=4)
        b = self.commit("feat: ticket STO-7 (#2)", {"src/b.py": "b"}, age=3)
        self.commit("docs(knowledge): capture STO-7\n\nNotion-Dev-Recorded: " + b, {"knowledge/c.md": "c"}, age=2)
        self.assertEqual([m["sha"] for m in self.listed()["unrecorded"]], [a])

    def test_a_ticket_key_never_excludes_a_merge(self):
        b = self.commit("feat: ticket STO-7 (#2)", {"src/b.py": "b"}, age=3)
        self.commit("docs(knowledge): capture\n\nNotion-Dev-Recorded: STO-7\nNotion-Dev-Recorded: " + b,
                    {"knowledge/c.md": "c"}, age=2)
        again = self.commit("fix: more STO-7 bypassing the plugin (#3)", {"src/c.py": "c"}, age=1)
        self.assertEqual([m["sha"] for m in self.listed()["unrecorded"]], [again])

    def test_a_short_abbreviation_never_excludes(self):
        a = self.commit("feat: a (#1)", {"src/a.py": "a"}, age=3)
        self.commit("docs(knowledge): capture\n\nNotion-Dev-Recorded: " + a[:11], {"knowledge/c.md": "c"}, age=1)
        self.assertEqual([m["sha"] for m in self.listed()["unrecorded"]], [a])

    def test_merge_named_by_a_trailer_is_never_listed(self):
        a = self.commit("feat: a (#1)", {"src/a.py": "a"}, age=3)
        self.commit("docs(knowledge): capture\n\nNotion-Dev-Recorded: " + a, {"knowledge/c.md": "c"}, age=1)
        self.assertEqual(self.listed()["unrecorded"], [])

    def test_trailer_may_abbreviate_the_sha_and_repeat(self):
        a = self.commit("feat: a (#1)", {"src/a.py": "a"}, age=3)
        b = self.commit("feat: b (#2)", {"src/b.py": "b"}, age=2)
        self.commit("docs(knowledge): capture\n\nNotion-Dev-Recorded: " + a[:12] + "\nNotion-Dev-Recorded: " + b,
                    {"knowledge/c.md": "c"}, age=1)
        self.assertEqual(self.listed()["unrecorded"], [])

    def test_ticketless_merge_has_null_ticket(self):
        self.commit("chore: bump deps (#40)", {"package.json": "{}"}, age=1)
        item = self.listed()["unrecorded"][0]
        self.assertIsNone(item["ticket"])
        self.assertEqual(item["pr"], 40)

    def test_commit_without_pr_suffix_has_null_pr(self):
        self.commit("hotfix direct", {"src/a.py": "a"}, age=1)
        self.assertIsNone(self.listed()["unrecorded"][0]["pr"])

    def test_a_non_utf8_commit_message_is_listed_not_a_crash(self):
        self.commit("feat: code (#2)", {"src/l.py": "l"})
        # `git commit` re-encodes a latin-1 message; a commit object written raw keeps the bytes.
        tree, head = self.git("rev-parse", "HEAD^{tree}"), self.git("rev-parse", "HEAD^")   # replaces it
        when = str(int(time.time())) + " +0000"
        raw = ("tree %s\nparent %s\nauthor t <t@t> %s\ncommitter t <t@t> %s\n\n" % (tree, head, when, when)).encode()
        sha = subprocess.run(["git", "-C", str(self.project), "hash-object", "-t", "commit", "-w", "--stdin"],
                             input=raw + b"fix: caf\xe9 latin-1 (#3)\n", stdout=subprocess.PIPE, check=True).stdout
        self.git("update-ref", "refs/remotes/origin/main", sha.decode().strip())
        listed = self.listed()["unrecorded"][-1]
        self.assertEqual((listed["pr"], listed["subject"]), (3, "fix: caf� latin-1 (#3)"))

    def test_knowledge_only_commits_are_not_merges_to_catch_up(self):
        self.commit("docs(knowledge): x", {"knowledge/c.md": "c"}, age=1)
        self.commit("docs(epic): brief", {"knowledge/epics/e.md": "c"}, age=1)
        self.assertEqual(self.listed()["unrecorded"], [])

    def test_configured_epic_docs_dir_is_plugin_territory_too(self):
        self.config(dict(CONFIG, epicDocs={"dir": "./docs/epics"}))
        self.commit("docs(epic): brief", {"docs/epics/e.md": "c"}, age=1)
        self.assertEqual(self.listed()["unrecorded"], [])

    def test_a_commit_touching_knowledge_and_code_is_listed(self):
        self.commit("feat: both (#7)", {"knowledge/c.md": "c", "src/a.py": "a"}, age=1)
        self.assertEqual(len(self.listed()["unrecorded"]), 1)

    def test_no_trailer_bounds_by_days(self):
        self.commit("old (#1)", {"src/a.py": "a"}, age=45)
        new = self.commit("new (#2)", {"src/b.py": "b"}, age=5)
        out = self.listed()
        self.assertEqual([m["sha"] for m in out["unrecorded"]], [new])
        self.assertEqual(out["bound"], {"kind": "window", "days": 30, "commits": 200, "truncated": False})

    def test_no_trailer_bounds_by_count(self):
        shas = [self.commit("c%d (#%d)" % (i, i), {"src/f%d.py" % i: "a"}, age=1) for i in range(5)]
        out = self.listed(commits=3)
        self.assertEqual([m["sha"] for m in out["unrecorded"]], shas[2:])
        self.assertEqual(out["bound"]["commits"], 3)

    def test_truncated_is_true_only_when_the_cap_cuts_inside_the_day_bound(self):
        for i in range(4):
            self.commit("c%d (#%d)" % (i, i), {"src/f%d.py" % i: "a"}, age=1)
        self.assertTrue(self.listed(commits=3)["bound"]["truncated"])
        self.assertFalse(self.listed(commits=50)["bound"]["truncated"])
        self.assertFalse(self.listed(commits=5, days=0.5)["bound"]["truncated"])   # cap hit, but the days cut first

    def test_bound_is_configurable(self):
        self.config(dict(CONFIG, catchup={"days": 3, "commits": 9, "truncated": False}))
        self.commit("older (#1)", {"src/a.py": "a"}, age=5)
        out = self.listed()
        self.assertEqual(out["unrecorded"], [])
        self.assertEqual(out["bound"], {"kind": "window", "days": 3, "commits": 9, "truncated": False})

    def test_a_trailer_does_not_widen_the_window(self):
        self.commit("ancient (#1)", {"src/a.py": "a"}, age=90)
        self.commit("docs(knowledge): c\n\nNotion-Dev-Recorded: " + "f" * 40, {"knowledge/c.md": "c"}, age=89)
        later = self.commit("later (#2)", {"src/b.py": "b"}, age=5)
        self.assertEqual([m["sha"] for m in self.listed()["unrecorded"]], [later])

    def test_only_first_parent_commits_count(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit("side work", {"src/s.py": "s"}, age=1)
        self.git("checkout", "-q", "main")
        self.git("merge", "--no-ff", "-q", "-m", "Merge pull request #9 from x/side", "side")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertEqual([m["subject"] for m in self.listed()["unrecorded"]], ["Merge pull request #9 from x/side"])

    def test_missing_remote_ref_is_an_error(self):
        with self.assertRaises(Invalid):
            catchup.unrecorded(self.project, "nope")


class CliTests(Repo):
    def run_cli(self, *args):
        proc = subprocess.run([sys.executable, str(WORKFLOW), "catch-up", "--project", str(self.project), *args],
                              encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_cli_lists_unrecorded_and_reports_ticketless_in_notes(self):
        self.commit("chore: bump (#40)", {"package.json": "{}"}, age=1)
        out = self.run_cli()
        self.assertEqual(len(out["unrecorded"]), 1)
        self.assertEqual(out["bound"], {"kind": "window", "days": 30, "commits": 200, "truncated": False})
        self.assertEqual(len(out["notes"]), 1)
        self.assertIn("#40", out["notes"][0])
        self.assertEqual(out["touched"], {})
        self.assertTrue(out["recheck"].startswith("skipped"))

    def test_cli_reports_a_truncated_window_in_notes(self):
        self.config(dict(CONFIG, catchup={"commits": 2}))
        self.commit("a STO-1 (#1)", {"src/a.py": "a"}, age=1)
        self.commit("b STO-2 (#2)", {"src/b.py": "b"}, age=1)
        out = self.run_cli()
        self.assertTrue(out["bound"]["truncated"])
        self.assertEqual(len(out["notes"]), 1)
        self.assertIn("truncated", out["notes"][0])

    def test_cli_with_nothing_unrecorded(self):
        out = self.run_cli()
        self.assertEqual((out["unrecorded"], out["notes"], out["touched"]), ([], [], {}))

    @unittest.skipUnless(shutil.which("iwe"), "iwe is not installed")
    def test_cli_runs_the_applies_to_recheck_per_merge(self):
        shutil.copytree(str(FIXTURE), str(self.project / "knowledge"))
        self.commit("docs(knowledge): seed", {"knowledge/seed.txt": "s"}, age=3)
        covered = self.commit("feat: cache STO-3 (#50)", {"src/cache/a.rs": "x"}, age=2)
        other = self.commit("feat: other STO-4 (#51)", {"src/other/b.rs": "y"}, age=1)
        out = self.run_cli()
        self.assertEqual(out["recheck"], "ran")
        self.assertIn("decision/keep-cache.md", out["touched"][covered])
        self.assertNotIn(other, out["touched"])
        self.assertEqual(out["notes"], [])


if __name__ == "__main__":
    unittest.main()
