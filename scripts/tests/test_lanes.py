"""Lane classification (product / internal) and the build-end re-check against the real diff."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import lanes

WORKFLOW = ROOT / "plugins/notion-dev/scripts/workflow.py"
CONFIG = {"lanes": {"highRiskPaths": ["src/**", "contracts/*.sol"]}}


def run(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, encoding="utf-8", stdout=subprocess.PIPE).stdout


class ClassifyTests(unittest.TestCase):
    def test_internal_type_without_risky_paths_is_internal(self):
        out = lanes.classify(CONFIG, "Internal", ["docs/a.md", "scripts/x.sh"])
        self.assertEqual(out["lane"], "internal")
        self.assertTrue(out["reason"])

    def test_resolved_label_comes_from_type_map(self):
        config = dict(CONFIG, ticketSystem={"typeMap": {"internal": "Tooling"}})
        self.assertEqual(lanes.classify(config, "Tooling", [])["lane"], "internal")
        self.assertEqual(lanes.classify(config, "Feature", [])["lane"], "product")

    def test_top_level_type_map_is_not_the_config_shape(self):
        config = dict(CONFIG, typeMap={"internal": "Tooling"})
        self.assertEqual(lanes.classify(config, "Tooling", [])["lane"], "product")

    def test_other_types_are_product(self):
        for kind in ("Feature", "Bug", "Improvement", "Research", None):
            self.assertEqual(lanes.classify(CONFIG, kind, [])["lane"], "product")

    def test_risky_path_forces_product(self):
        out = lanes.classify(CONFIG, "Internal", ["docs/a.md", "src/a.ts"])
        self.assertEqual(out["lane"], "product")
        self.assertIn("src/a.ts", out["reason"])

    def test_override_cannot_downgrade_risky(self):
        self.assertEqual(lanes.classify(CONFIG, "Feature", ["src/a.ts"], "internal")["lane"], "product")
        self.assertEqual(lanes.classify(CONFIG, "Internal", ["src/a.ts"], "internal")["lane"], "product")

    def test_override_never_makes_a_product_ticket_internal(self):
        self.assertEqual(lanes.classify(CONFIG, "Feature", [], "internal")["lane"], "product")
        self.assertEqual(lanes.classify(CONFIG, "Internal", [], "product")["lane"], "product")

    def test_matching_fails_closed(self):
        def hit(pattern, path):
            return bool(lanes.risky({"lanes": {"highRiskPaths": [pattern]}}, [path]))
        self.assertTrue(hit("src/**", "SRC/A.ts"))
        self.assertTrue(hit("Contracts/*.SOL", "contracts/a.sol"))
        self.assertTrue(hit("src/", "src/deep/a.ts"))
        self.assertTrue(hit("src", "src/a.ts"))
        self.assertTrue(hit("src", "src"))
        self.assertTrue(hit("/src/**", "src/a.ts"))
        self.assertFalse(hit("src", "srcs/a.ts"))
        self.assertFalse(hit("src", "docs/src.md"))

    def test_globs(self):
        config = {"lanes": {"highRiskPaths": ["**/*.sol", "a/**/z", "?.k"]}}
        hit = lambda p: bool(lanes.risky(config, [p]))
        self.assertTrue(hit("x.sol")); self.assertTrue(hit("deep/er/x.sol"))
        self.assertTrue(hit("a/z")); self.assertTrue(hit("a/b/c/z")); self.assertTrue(hit("a.k"))
        self.assertFalse(hit("x.sol.md")); self.assertFalse(hit("ab.k")); self.assertFalse(hit("b/z"))
        self.assertTrue(lanes.risky({"lanes": {"highRiskPaths": ["src/**"]}}, ["src\\a.ts"]))
        self.assertEqual(lanes.risky({}, ["src/a.ts"]), [])


class RecheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-lanes-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name).resolve() / "repo"
        self.repo.mkdir()
        run(self.repo, "init", "-q", "-b", "main")
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude/notion-dev.config.json").write_text(json.dumps(CONFIG), encoding="utf-8")
        run(self.repo, "add", "-A"); run(self.repo, "commit", "-q", "-m", "base")
        run(self.repo, "checkout", "-q", "-b", "work")

    def commit(self, *names):
        for name in names:
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n", encoding="utf-8")
        run(self.repo, "add", "-A"); run(self.repo, "commit", "-q", "-m", "work")

    def test_recheck_upgrades_on_actual_diff(self):
        self.commit("docs/a.md", "src/x.sol")
        out = lanes.recheck(self.repo, "main", "work", "internal")
        self.assertEqual((out["lane"], out["changed"]), ("product", True))
        self.assertEqual(sorted(out["paths"]), ["docs/a.md", "src/x.sol"])

    def test_recheck_keeps_a_clean_internal_diff(self):
        self.commit("docs/a.md")
        out = lanes.recheck(self.repo, "main", "work", "internal")
        self.assertEqual((out["lane"], out["changed"]), ("internal", False))

    def test_recheck_never_downgrades_product(self):
        self.commit("docs/a.md")
        self.assertEqual(lanes.recheck(self.repo, "main", "work", "product")["lane"], "product")

    def test_moving_a_file_out_of_a_risky_directory_upgrades(self):
        self.commit("src/a.ts")
        run(self.repo, "checkout", "-q", "-b", "base2")
        (self.repo / "docs").mkdir()
        run(self.repo, "mv", "src/a.ts", "docs/a.ts")
        run(self.repo, "commit", "-q", "-m", "move")
        out = lanes.recheck(self.repo, "work", "base2", "internal")
        self.assertEqual((out["lane"], out["changed"]), ("product", True))
        self.assertIn("src/a.ts", out["paths"])

    def test_paths_with_unicode_and_spaces(self):
        self.commit("docs/café notes.md", "src/שלום file.ts")
        out = lanes.recheck(self.repo, "main", "work", "internal")
        self.assertIn("docs/café notes.md", out["paths"])
        self.assertIn("src/שלום file.ts", out["paths"])
        self.assertEqual(out["lane"], "product")

    def test_cli(self):
        self.commit("src/x.sol")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")

        def cli(*args):
            done = subprocess.run([sys.executable, str(WORKFLOW), *args], check=True, env=env,
                                  stdout=subprocess.PIPE, encoding="utf-8")
            return json.loads(done.stdout)

        out = cli("lane-recheck", "--project", str(self.repo), "--base", "main", "--head", "work", "--lane", "internal")
        self.assertEqual((out["lane"], out["changed"]), ("product", True))
        out = cli("lane", "--project", str(self.repo), "--type", "Internal", "--path", "docs/a.md")
        self.assertEqual(out["lane"], "internal")
        out = cli("lane", "--project", str(self.repo), "--type", "Internal", "--path", "src/a.ts", "--lane", "internal")
        self.assertEqual(out["lane"], "product")


if __name__ == "__main__":
    unittest.main()
