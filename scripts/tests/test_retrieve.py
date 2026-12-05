"""knowledge.py retrieve: the epic-root call, run from a temporary export at a git ref."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "plugins/notion-dev/scripts/knowledge.py"
FIXTURE = ROOT / "scripts/fixtures/knowledge/valid"
EPIC = "epic/STO-1-demo-epic"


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
