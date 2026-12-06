"""closeout.py: session-closeout §1's git/gh sources as one query (spec §5.10).

Each source the skill enumerated by hand-run commands is one key: 1 uncommitted, 2 unpushed,
3 worktrees (leftover worktrees and branches), 4 open_prs, 6 deferred; plus stashes and the
runtime's open workers. The resolved/tracked/blocked judgment stays prose. `gh` is
scripts/tests/fake_gh.py through $NOTION_DEV_GH_FAKE; git is a real bare origin + clones.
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
import closeout

SCRIPT = ROOT / "plugins/notion-dev/scripts/closeout.py"
FAKE_GH = Path(__file__).resolve().parent / "fake_gh.py"
KEYS = {"uncommitted", "unpushed", "worktrees", "open_prs", "stashes", "runtime_open", "deferred", "errors"}


def run(*argv):
    return subprocess.run(list(argv), check=True, capture_output=True, encoding="utf-8").stdout.strip()


class Repo(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-closeout-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.origin, self.project, self.other = self.base / "origin.git", self.base / "primary", self.base / "other"
        run("git", "init", "-q", "--bare", "-b", "main", str(self.origin))
        run("git", "clone", "-q", str(self.origin), str(self.other))
        self.commit(self.other, "base")
        self.git(self.other, "push", "-q", "origin", "HEAD:main")
        run("git", "clone", "-q", str(self.origin), str(self.project))
        (self.project / ".claude").mkdir()
        (self.project / ".claude/notion-dev.config.json").write_text(json.dumps({"git": {"baseBranch": "main"}}), encoding="utf-8")
        with (self.project / ".git/info/exclude").open("a", encoding="utf-8") as stream:
            stream.write(".claude/\n")
        self.world_path = self.base / "world.json"
        self.world = {"prs": []}
        env = patch.dict(os.environ, {"NOTION_DEV_GH_FAKE": str(FAKE_GH), "NOTION_DEV_FAKE_GH_WORLD": str(self.world_path)})
        env.start()
        self.addCleanup(env.stop)

    def git(self, where, *args):
        return run("git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@t", *args)

    def commit(self, where, message, name="f.txt"):
        with (Path(where) / name).open("a", encoding="utf-8") as stream:
            stream.write(message.splitlines()[0] + "\n")
        self.git(where, "add", "-A")
        self.git(where, "commit", "-q", "-m", message)
        return self.git(where, "rev-parse", "HEAD")

    def worktree(self, branch, start="origin/main"):
        path = self.base / ("wt-" + branch)
        self.git(self.project, "worktree", "add", "-q", "-b", branch, str(path), start)
        return path

    def sources(self, **kw):
        with self.world_path.open("w", encoding="utf-8") as stream:
            json.dump(self.world, stream)
        return closeout.sources(self.project, **kw)


class SourceTests(Repo):
    def test_worktree_paths_display_with_forward_slashes(self):
        # Git for Windows lists `C:\\...`; the report shows one spelling on both platforms.
        from pathlib import PureWindowsPath

        class WindowsPath(PureWindowsPath):
            def resolve(self):
                return self
        listed = "worktree C:\\Users\\me\\repo\nbranch refs/heads/main\n\nworktree C:\\Users\\me\\wt\nbranch refs/heads/f\n"
        with patch.object(closeout, "Path", WindowsPath), patch.object(closeout, "git", return_value=(0, listed, "")):
            self.assertEqual([t["path"] for t in closeout.worktrees("C:/Users/me/repo")],
                             ["C:/Users/me/repo", "C:/Users/me/wt"])

    def test_a_clean_session_has_nothing(self):
        result = self.sources()
        self.assertEqual(set(result), KEYS)
        self.assertEqual({key: value for key, value in result.items() if value}, {})

    def test_uncommitted_in_every_worktree_with_ownership(self):
        tree = self.worktree("feature")
        (tree / "f.txt").write_text("dirty\n", encoding="utf-8")
        (self.project / "new.txt").write_text("x\n", encoding="utf-8")
        result = self.sources(owned=["feature"])
        by_path = {entry["worktree"]: entry for entry in result["uncommitted"]}
        tree, project = tree.resolve().as_posix(), self.project.resolve().as_posix()
        self.assertEqual(by_path[tree]["lines"], [" M f.txt"])
        self.assertTrue(by_path[tree]["owned"])
        self.assertEqual((by_path[project]["lines"], by_path[project]["primary"]), (["?? new.txt"], True))
        self.assertFalse(by_path[project]["owned"])

    def test_unpushed_ahead_and_never_pushed(self):
        tree = self.worktree("feature")
        self.git(tree, "push", "-q", "-u", "origin", "feature")
        self.commit(tree, "local")
        local = self.worktree("local-only")
        self.git(local, "branch", "--unset-upstream")
        states = {entry["branch"]: entry for entry in self.sources()["unpushed"]}
        self.assertEqual((states["feature"]["state"], states["feature"]["ahead"]), ("ahead", 1))
        self.assertEqual(states["local-only"]["state"], "no-upstream")
        self.assertIsNone(states["feature"]["owned"])

    def test_a_fork_style_branch_is_asked_by_direction(self):
        # `gh pr checkout` of a fork PR: branch.<b>.remote is a URL, no remote-tracking ref.
        self.git(self.other, "push", "-q", "origin", "HEAD:refs/heads/fork-head")
        tree = self.worktree("fork", "origin/main")
        self.git(tree, "branch", "--unset-upstream")
        self.git(tree, "config", "branch.fork.remote", str(self.origin))
        self.git(tree, "config", "branch.fork.merge", "refs/heads/fork-head")
        self.assertEqual([e for e in self.sources()["unpushed"] if e["branch"] == "fork"], [])      # in sync
        self.commit(tree, "mine")
        entry = next(e for e in self.sources()["unpushed"] if e["branch"] == "fork")
        self.assertEqual((entry["state"], entry["ahead"]), ("ahead", 1))
        self.git(tree, "reset", "-q", "--hard", "HEAD~1")
        self.commit(self.other, "theirs")
        self.git(self.other, "push", "-q", "origin", "HEAD:refs/heads/fork-head")
        entry = next(e for e in self.sources()["unpushed"] if e["branch"] == "fork")
        self.assertEqual(entry["state"], "behind")
        self.commit(tree, "mine again")
        entry = next(e for e in self.sources()["unpushed"] if e["branch"] == "fork")
        self.assertEqual(entry["state"], "diverged")
        self.git(tree, "config", "branch.fork.merge", "refs/heads/no-such-ref")
        entry = next(e for e in self.sources()["unpushed"] if e["branch"] == "fork")
        self.assertEqual(entry["state"], "unfetchable")

    def test_no_remote_judges_nothing(self):
        self.git(self.project, "remote", "remove", "origin")
        self.worktree("feature", "main")
        states = {entry["branch"]: entry["state"] for entry in self.sources()["unpushed"]}
        self.assertEqual(states, {"main": "no-remote", "feature": "no-remote"})

    def test_leftover_worktrees_and_branches_by_pr_state(self):
        tree = self.worktree("feature")
        self.git(self.project, "branch", "landed", "origin/main")
        self.git(self.project, "branch", "abandoned", "origin/main")
        self.git(self.project, "branch", "open-one", "origin/main")
        self.world["prs"] = [{"number": 1, "headRefName": "landed", "state": "MERGED", "url": "u1"},
                             {"number": 2, "headRefName": "abandoned", "state": "CLOSED", "url": "u2"},
                             {"number": 3, "headRefName": "open-one", "state": "OPEN", "url": "u3"}]
        entries = self.sources()["worktrees"]
        self.assertIn({"kind": "worktree", "path": tree.resolve().as_posix(), "branch": "feature"}, entries)
        self.assertIn({"kind": "branch", "branch": "landed", "pr": "MERGED"}, entries)
        self.assertIn({"kind": "branch", "branch": "abandoned", "pr": "CLOSED"}, entries)
        self.assertFalse(any(entry.get("branch") in ("main", "open-one") and entry["kind"] == "branch" for entry in entries))
        lists = [call for call in json.loads(self.world_path.read_text(encoding="utf-8"))["calls"] if call[:2] == ["pr", "list"]]
        self.assertFalse(any("--merged" in call for call in lists))

    def test_open_prs_are_correlated_by_owned_head(self):
        self.world["prs"] = [{"number": 5, "headRefName": "mine", "state": "OPEN", "url": "u5"},
                             {"number": 6, "headRefName": "someone-else", "state": "OPEN", "url": "u6"}]
        self.assertEqual(self.sources(owned=["mine"])["open_prs"], [{"number": 5, "branch": "mine", "url": "u5"}])

    def test_open_prs_without_ownership_are_those_of_local_branches(self):
        self.git(self.project, "branch", "mine", "origin/main")
        self.world["prs"] = [{"number": 5, "headRefName": "mine", "state": "OPEN", "url": "u5"},
                             {"number": 6, "headRefName": "someone-else", "state": "OPEN", "url": "u6"}]
        self.assertEqual(self.sources()["open_prs"], [{"number": 5, "branch": "mine", "url": "u5"}])

    def test_stashes(self):
        (self.project / "f.txt").write_text("stash me\n", encoding="utf-8")
        self.git(self.project, "stash", "push", "-q", "-m", "closeout-test")
        stashes = self.sources()["stashes"]
        self.assertEqual(len(stashes), 1)
        self.assertEqual(stashes[0]["ref"], "stash@{0}")
        self.assertIn("closeout-test", stashes[0]["subject"])

    def test_deferred_trailers_on_this_sessions_commits(self):
        tree = self.worktree("feature")
        sha = self.commit(tree, "fix things\n\nDeferred: criterion 3, needs the API\nUnmet: criterion 4")
        self.commit(tree, "unrelated\n\nNot-a-trailer: x")
        result = closeout.sources(tree)
        self.assertEqual(result["deferred"], [{"commit": sha, "trailer": "Deferred: criterion 3, needs the API"},
                                              {"commit": sha, "trailer": "Unmet: criterion 4"}])

    def test_runtime_open_workers(self):
        state = self.base / "state.json"
        state.write_text(json.dumps({"workers": {
            "w1": {"id": "w1", "role": "completeness", "status": "consumed", "terminated": False, "accepted": True},
            "w2": {"id": "w2", "role": "completeness", "status": "running", "terminated": False},
            "w3": {"id": "w3", "role": "fact-check", "status": "pending", "terminated": True}}}), encoding="utf-8")
        self.assertEqual(self.sources(state=state)["runtime_open"], [{"id": "w2", "role": "completeness", "status": "running"}])

    def test_a_failed_gh_read_is_an_error_not_an_empty_source(self):
        self.git(self.project, "branch", "landed", "origin/main")
        self.world["fail_next"] = 5
        result = self.sources()
        self.assertTrue(any(error.startswith("worktrees:") for error in result["errors"]))
        self.assertTrue(any(error.startswith("open_prs:") for error in result["errors"]))


class CliTests(Repo):
    def test_cli_prints_every_key(self):
        with self.world_path.open("w", encoding="utf-8") as stream:
            json.dump(self.world, stream)
        done = subprocess.run([sys.executable, str(SCRIPT), "sources", "--project", str(self.project), "--owned", "x"],
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(set(json.loads(done.stdout)), KEYS)


if __name__ == "__main__":
    unittest.main()
