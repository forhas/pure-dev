"""primary_sync.py: lock -> fetch -> checkout base -> pull --ff-only, and a release safe on every exit.

Wraps `knowledge.py lock` (the primary lock), so the lock directory, owner format, re-entrancy and
stale rule are knowledge.py's. Fixtures: a bare `origin` and a primary clone of it.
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
import primary_sync
from runtime import Invalid

SCRIPT = ROOT / "plugins/notion-dev/scripts/primary_sync.py"
KNOWLEDGE = ROOT / "plugins/notion-dev/scripts/knowledge.py"


def run(*argv, cwd=None):
    return subprocess.run(list(argv), cwd=cwd, check=True, capture_output=True, encoding="utf-8").stdout.strip()


class Repo(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-primary-sync-")
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.origin = base / "origin.git"
        self.project = base / "primary"
        self.other = base / "other"
        run("git", "init", "-q", "--bare", "-b", "main", str(self.origin))
        run("git", "clone", "-q", str(self.origin), str(self.other))
        self.commit(self.other, "base")
        self.commit(self.other, "{}", name=".mcp.json")
        self.git(self.other, "push", "-q", "origin", "HEAD:main")
        run("git", "clone", "-q", str(self.origin), str(self.project))
        (self.project / ".claude").mkdir()
        (self.project / ".claude/notion-dev.config.json").write_text(
            json.dumps({"git": {"baseBranch": "main"}}), encoding="utf-8")
        with (self.project / ".git/info/exclude").open("a", encoding="utf-8") as stream:
            stream.write(".claude/\n")
        self.git(self.project, "checkout", "-q", "-b", "feature")

    def git(self, where, *args):
        return run("git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@t", *args)

    def commit(self, where, message, name="f.txt"):
        with (Path(where) / name).open("a", encoding="utf-8") as stream:
            stream.write(message + "\n")
        self.git(where, "add", "-A")
        self.git(where, "commit", "-q", "-m", message)
        return self.git(where, "rev-parse", "HEAD")

    def upstream(self, message):
        sha = self.commit(self.other, message)
        self.git(self.other, "push", "-q", "origin", "HEAD:main")
        return sha

    def owner(self):
        return run(sys.executable, str(KNOWLEDGE), "lock", "status", cwd=str(self.project))

    def take(self, session="run-1", **kw):
        return primary_sync.take(self.project, session, kw.pop("section", "capture"), wait=kw.pop("wait", 0), **kw)


class TakeTests(Repo):
    def test_take_locks_checks_out_and_fast_forwards(self):
        sha = self.upstream("upstream")
        result = self.take()
        self.assertTrue(result["taken"], result)
        self.assertEqual((result["lock"], result["branch"], result["head"]), ("taken", "main", sha))
        self.assertEqual(self.git(self.project, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertIn("held by run-1 (capture)", self.owner())

    def test_branch_defaults_to_pr_target_then_base(self):
        (self.project / ".claude/notion-dev.config.json").write_text(
            json.dumps({"git": {"baseBranch": "main", "prTargetBranch": "epic"}}), encoding="utf-8")
        self.git(self.other, "push", "-q", "origin", "HEAD:epic")
        self.assertEqual(self.take()["branch"], "epic")

    def test_held_by_another_run_fails_without_touching_the_checkout(self):
        self.assertTrue(self.take("run-1")["taken"])
        self.git(self.project, "checkout", "-q", "feature")
        result = self.take("run-2")
        self.assertFalse(result["taken"])
        self.assertRegex(result["cause"], r"^primary lock held by run-1 \(capture\) since ")
        self.assertEqual(self.git(self.project, "rev-parse", "--abbrev-ref", "HEAD"), "feature")

    def test_diverged_base_fails_and_releases_the_lock_it_took(self):
        self.git(self.project, "checkout", "-q", "main")
        self.commit(self.project, "local only")
        self.upstream("upstream")
        result = self.take()
        self.assertFalse(result["taken"])
        self.assertEqual(result["cause"], "main has diverged from origin")
        self.assertTrue(result["released"])
        self.assertEqual(self.owner(), "free")

    def test_a_reentrant_failure_keeps_the_enclosing_lock(self):
        self.assertTrue(self.take()["taken"])
        self.commit(self.project, "local only")
        self.upstream("upstream")
        result = self.take()
        self.assertFalse(result["taken"])
        self.assertFalse(result["released"])
        self.assertIn("held by run-1", self.owner())

    def test_no_checkout_asserts_the_branch(self):
        result = self.take(checkout="never")
        self.assertFalse(result["taken"])
        self.assertEqual(result["cause"], "primary checkout is not on main")
        self.assertEqual(self.owner(), "free")

    def test_auto_checkout_refuses_a_dirty_primary_off_the_branch(self):
        (self.project / "f.txt").write_text("dirty\n", encoding="utf-8")
        result = self.take()
        self.assertFalse(result["taken"])
        self.assertEqual(result["cause"], "primary checkout is dirty and not on main")
        self.assertEqual(self.git(self.project, "rev-parse", "--abbrev-ref", "HEAD"), "feature")

    def test_dirty_exempt_paths_do_not_block_the_checkout(self):
        (self.project / ".mcp.json").write_text('{"x": 1}', encoding="utf-8")
        self.assertTrue(self.take()["taken"])

    def test_lock_only_takes_no_git_step(self):
        self.upstream("upstream")
        result = self.take(sync=False)
        self.assertTrue(result["taken"])
        self.assertEqual(self.git(self.project, "rev-parse", "--abbrev-ref", "HEAD"), "feature")

    def test_held_syncs_without_taking_the_lock(self):
        sha = self.upstream("upstream")
        result = self.take(held=True)
        self.assertEqual((result["taken"], result["lock"], result["head"]), (True, "held-by-caller", sha))
        self.assertEqual(self.owner(), "free")

    def test_note_branch_asserts_ancestry_without_pulling(self):
        self.git(self.project, "fetch", "-q", "origin")
        self.git(self.project, "checkout", "-q", "-b", "notes/x", "origin/main")
        self.assertTrue(self.take(note_branch="notes/x")["taken"])
        primary_sync.release(self.project, "run-1")
        self.upstream("moved on")
        result = self.take(note_branch="notes/x")
        self.assertFalse(result["taken"])
        self.assertEqual(result["cause"], "notes/x no longer contains origin/main")
        self.assertEqual(self.owner(), "free")

    def test_worktree_locks_the_primary(self):
        tree = Path(self.temp.name).resolve() / "wt"
        self.git(self.project, "worktree", "add", "-q", str(tree), "-b", "other-branch")
        result = primary_sync.take(tree, "run-1", "capture", wait=0, sync=False)
        self.assertTrue(result["taken"])
        self.assertIn("held by run-1", self.owner())

    def test_stale_break_is_reported(self):
        locks = self.project / ".claude/notion-dev/locks/primary"
        locks.mkdir(parents=True)
        (locks / "owner").write_text("run: old\nsection: capture\nsince: 2000-01-01T00:00:00Z\n", encoding="utf-8")
        result = self.take(sync=False)
        self.assertEqual((result["taken"], result["broke"]), (True, "old"))


    def test_missing_branch_config_takes_no_lock(self):
        (self.project / ".claude/notion-dev.config.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(Invalid, "no branch"):
            self.take()
        self.assertEqual(self.owner(), "free")

    def test_an_error_after_the_take_releases_it(self):
        with patch.object(primary_sync, "sync_primary", side_effect=OSError("disk gone")):
            with self.assertRaises(OSError):
                self.take()
        self.assertEqual(self.owner(), "free")
        self.take("run-1", sync=False)
        with patch.object(primary_sync, "sync_primary", side_effect=OSError("disk gone")):
            with self.assertRaises(OSError):
                self.take("run-1")                   # re-entrant: the enclosing lock stays
        self.assertIn("held by run-1", self.owner())


class ReleaseTests(Repo):
    def test_release_is_idempotent(self):
        self.take(sync=False)
        self.assertEqual(primary_sync.release(self.project, "run-1"), {"released": True, "owner": None})
        self.assertEqual(primary_sync.release(self.project, "run-1"), {"released": False, "owner": None})

    def test_release_never_removes_another_runs_lock(self):
        self.take("run-1", sync=False)
        result = primary_sync.release(self.project, "run-2")
        self.assertFalse(result["released"])
        self.assertIn("run-1", result["owner"])
        self.assertIn("held by run-1", self.owner())

    def test_session_is_required(self):
        with self.assertRaises(Invalid):
            primary_sync.release(self.project, "")


class CliTests(Repo):
    def cli(self, *argv):
        return subprocess.run([sys.executable, str(SCRIPT), *argv, "--project", str(self.project)],
                              capture_output=True, encoding="utf-8")

    def test_cli_take_and_release(self):
        done = self.cli("take", "--session", "run-1", "--section", "capture", "--wait", "0")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)["taken"])
        self.assertEqual(json.loads(self.cli("release", "--session", "run-1").stdout)["released"], True)
        again = self.cli("release", "--session", "run-1")
        self.assertEqual((again.returncode, json.loads(again.stdout)["released"]), (0, False))

    def test_cli_missing_branch_config_exits_2_without_a_lock(self):
        (self.project / ".claude/notion-dev.config.json").write_text("{}", encoding="utf-8")
        done = self.cli("take", "--session", "run-1", "--section", "capture", "--wait", "0")
        self.assertEqual(done.returncode, 2)
        self.assertIn("no branch", json.loads(done.stderr)["error"])
        self.assertEqual(self.owner(), "free")

    def test_cli_failed_take_exits_1(self):
        self.cli("take", "--session", "run-1", "--section", "capture", "--wait", "0", "--lock-only")
        done = self.cli("take", "--session", "run-2", "--section", "capture", "--wait", "0")
        self.assertEqual(done.returncode, 1)
        self.assertIn("primary lock held by run-1", json.loads(done.stdout)["cause"])


if __name__ == "__main__":
    unittest.main()
