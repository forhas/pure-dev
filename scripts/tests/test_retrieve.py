"""knowledge.py retrieve: the epic-root call, run from a temporary export at a git ref."""
import argparse
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "plugins/notion-dev/scripts/knowledge.py"
FIXTURE = ROOT / "scripts/fixtures/knowledge/valid"
EPIC = "epic/STO-1-demo-epic"

sys.path.insert(0, str(SCRIPT.parent))
import execution
import knowledge


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


class RetrieveTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="retrieve-test-")
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.repo = self.tmp / "repo"
        shutil.copytree(FIXTURE, self.repo / "knowledge")
        epic = self.repo / "knowledge" / "epic" / "STO-1-demo-epic.md"
        # Three concepts one hop away, so a tiny budget has something to drop.
        text = (epic.read_text(encoding="utf-8")
                + "\n- [Old trap](../gotcha/old-trap.md)\n- [New trap](../gotcha/new-trap.md)\n"
                + "- [Legacy cache](../decision/legacy-cache.md)\n"
                + "- [Index](../index.md)\n- [Log](../log.md)\n")
        # Path.write_text gained `newline` only in 3.10; the floor is 3.8.
        with epic.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "t@example.invalid")
        git(self.repo, "config", "commit.gpgsign", "false")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "bundle")
        self.out = self.tmp / "out.md"

    def run_retrieve(self, root=EPIC, ref="main", budget=8000, env=None):
        p = subprocess.run(
            [sys.executable, str(SCRIPT), "retrieve", "--project", str(self.repo), "--ref", ref,
             "--root", root, "--budget", str(budget), "--output", str(self.out)],
            capture_output=True, encoding="utf-8", env=env)
        return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p

    def text(self):
        return self.out.read_text(encoding="utf-8")

    # #113: a capture can push a linked document past the retrieve budget without anyone noticing.
    def capture_commit(self, change, budget=None, epic_root=EPIC):
        config = self.repo / ".claude/notion-dev.config.json"
        owner = self.repo / ".claude/notion-dev/locks/primary/owner"
        owner.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"knowledge": {"extraTypes": ["commitment"],   # the fixture bundle's own type
                                                    "retrieveBudget": budget or self.tight_budget()}}), encoding="utf-8")
        owner.write_text("run: fixture\n", encoding="utf-8")
        change()
        result = execution.knowledge_commit(self.repo, "main", "fixture", "docs(knowledge): capture", epic_root=epic_root)
        self.assertTrue(result["passed"], Path(result["log"]).read_text(encoding="utf-8"))
        return result

    def tight_budget(self):
        """The smallest budget (to 10 tokens) at which every reachable document still fits."""
        low, high = 10, 8000
        while high - low > 10:
            middle = (low + high) // 2
            if self.run_retrieve(budget=middle)[1]["status"] == "ok":
                high = middle
            else:
                low = middle
        return high

    def concept(self, name):
        return self.repo / "knowledge" / "gotcha" / (name + ".md")

    def grow(self, name):
        with self.concept(name).open("a", encoding="utf-8", newline="\n") as stream:
            stream.write("\nThe trap has one more detail worth keeping.\n" * 40)

    def test_commit_names_the_document_a_capture_pushed_past_the_budget(self):
        result = self.capture_commit(lambda: self.grow("new-trap"))
        self.assertTrue(result["retrieveDropped"])
        for name in result["retrieveDropped"]:
            self.assertIn(name, result["warning"])
        self.assertIsNotNone(result["commit"])   # a warning, never a gate

    def test_commit_that_still_fits_warns_nothing(self):
        result = self.capture_commit(lambda: self.grow("new-trap"), budget=8000)
        self.assertEqual(result["retrieveDropped"], [])
        self.assertNotIn("warning", result)

    def test_superseded_concept_leaving_the_retrieve_is_not_a_drop(self):
        def supersede():
            chain = self.concept("old-trap")          # the chain may not end at a deprecated concept
            chain_text = chain.read_text(encoding="utf-8").replace("gotcha/new-trap.md", "decision/keep-cache.md")
            with chain.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(chain_text)
            path = self.concept("new-trap")
            text = path.read_text(encoding="utf-8")
            self.assertIn("status: stable", text)
            with path.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(text.replace("status: stable", "status: deprecated\nsuperseded_by: decision/keep-cache"))
        result = self.capture_commit(supersede, budget=8000)
        self.assertEqual(result["retrieveDropped"], [])

    def test_unknown_epic_root_is_reported_not_silently_clean(self):
        result = self.capture_commit(lambda: self.grow("new-trap"), budget=8000, epic_root="epic/STO-9-absent")
        self.assertIn("not compared", result["warning"])

    def test_title_with_no_shared_word_still_returns_root(self):
        # The 1.0.0 bug: --lexical "<title>" with a title sharing no word with the brief
        # returned 0 bytes, exit 0. The call no longer takes a title at all.
        rc, res, _ = self.run_retrieve()
        self.assertEqual((rc, res["status"]), (0, "ok"))
        self.assertIn("# [STO-1] Demo epic", self.text())
        self.assertGreater(res["bytes"], 0)

    def test_index_and_log_excluded(self):
        self.run_retrieve()
        keys = [ln.split("#", 1)[1].strip() for ln in self.text().splitlines()
                if ln.startswith("```") and "#" in ln]
        self.assertIn(EPIC, keys)
        self.assertNotIn("index", keys)
        self.assertNotIn("log", keys)

    def test_deprecated_concept_is_not_retrieved(self):
        self.run_retrieve()
        self.assertIn("# The new trap", self.text())
        self.assertNotIn("# The old trap", self.text())

    def test_retired_concepts_never_reach_the_iwe_command_line(self):
        # npm's `iwe.cmd` runs through cmd.exe, whose line limit a flag per retired concept outgrows.
        calls, spawn = [], knowledge._retrieve_iwe

        def record(args, cwd):
            calls.append(args)
            return spawn(args, cwd)

        args = argparse.Namespace(project=str(self.repo), ref="main", root=EPIC, budget=8000,
                                  output=str(self.out), keys=None)
        with patch.object(knowledge, "_retrieve_iwe", record), patch.object(sys, "stdout", io.StringIO()):
            with self.assertRaises(SystemExit):
                knowledge.cmd_retrieve(args)
        for call in calls:
            self.assertNotIn("gotcha/old-trap", call)
        self.assertNotIn("# The old trap", self.text())

    def test_no_backlinks_section(self):
        self.run_retrieve()
        self.assertNotIn("referencedBy", self.text())

    def test_truncation_reported(self):
        rc, res, _ = self.run_retrieve(budget=50)
        self.assertEqual((rc, res["status"]), (0, "truncated"))
        self.assertLess(res["documents"], res["reachable"])
        self.assertIn("# [STO-1] Demo epic", self.text())

    def test_empty_is_exit_3(self):
        rc, res, _ = self.run_retrieve(root="epic/STO-9-absent")
        self.assertEqual((rc, res["status"]), (3, "empty"))

    def test_missing_iwe_is_unavailable(self):
        # PATH is the directory holding git, never a copy of it: Git for Windows' git.exe
        # cannot run outside its install tree.
        git_dir = os.path.dirname(shutil.which("git"))
        if shutil.which("iwe", path=git_dir):
            self.skipTest("iwe resolvable from the directory that holds git")
        env = dict(os.environ, PATH=git_dir)
        rc, res, _ = self.run_retrieve(env=env)
        self.assertEqual((rc, res["status"]), (2, "unavailable"))
        self.assertIn("iwe", res["cause"])

    def test_symlink_in_bundle_is_skipped(self):
        link = self.repo / "knowledge" / "link.md"
        try:
            os.symlink("/etc/hostname", link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "symlink")
        rc, res, _ = self.run_retrieve()
        self.assertEqual((rc, res["status"]), (0, "ok"))

    def test_bad_ref_is_unavailable(self):
        rc, res, _ = self.run_retrieve(ref="origin/nope")
        self.assertEqual((rc, res["status"]), (2, "unavailable"))

    def test_output_lf_utf8(self):
        self.run_retrieve()
        data = self.out.read_bytes()
        self.assertNotIn(b"\r", data)
        self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
        data.decode("utf-8")


if __name__ == "__main__":
    unittest.main()
