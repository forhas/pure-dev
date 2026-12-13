"""run-verifications.sh sharding: every harness lands in exactly one shard."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import runtime


class ShardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.scripts = Path(self.temp.name).resolve() / "runner with space" / "scripts"
        self.scripts.mkdir(parents=True)
        self.runner = self.scripts / "run-verifications.sh"
        self.runner.write_bytes((ROOT / "scripts/run-verifications.sh").read_bytes())

    def harnesses(self, *names, body="exit 0\n"):
        for name in names:
            (self.scripts / f"verify-{name}.sh").write_bytes(body.encode())
        return [f"scripts/verify-{name}.sh" for name in names]

    def weights(self, **values):
        text = "# comment\n" + "".join(f"verify-{n}.sh {w}\n" for n, w in values.items())
        (self.scripts / "shard-weights.txt").write_bytes(text.encode())

    def run_runner(self, *args):
        return subprocess.run([runtime.bash_exe(), self.runner.as_posix(), *args],
                              capture_output=True, encoding="utf-8")

    def shard(self, index, total):
        result = self.run_runner("--list", "--shard", str(index), str(total))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def assert_partition(self, expected):
        for total in (1, 2, 3, 5):
            with self.subTest(total=total):
                listed = [path for i in range(total) for path in self.shard(i, total)]
                self.assertEqual(sorted(listed), sorted(expected))

    def test_shards_partition_every_harness(self):
        expected = self.harnesses(*"abcdefg")
        self.weights(a=50, c=7, e=1)
        self.assert_partition(expected)

    def test_heaviest_harnesses_are_separated(self):
        self.harnesses(*"abcd")
        self.weights(a=100, b=90, c=1, d=1)
        first, second = self.shard(0, 2), self.shard(1, 2)
        self.assertIn("scripts/verify-a.sh", first)
        self.assertIn("scripts/verify-b.sh", second)

    def test_runs_without_a_weights_file(self):
        self.assert_partition(self.harnesses(*"abcdefg"))

    def test_bad_arguments_and_empty_shards_fail(self):
        self.harnesses("a", "b")
        for args in (["--shard", "2", "2"], ["--shard", "0", "0"], ["--shard", "x", "2"],
                     ["--shard", "0"], ["--unknown"]):
            with self.subTest(args=args):
                self.assertEqual(self.run_runner(*args).returncode, 2)
        empty = self.run_runner("--shard", "2", "3")
        self.assertNotEqual(empty.returncode, 0)
        self.assertNotIn("harness(es) passed", empty.stdout)

    def test_a_failing_harness_fails_its_shard(self):
        self.harnesses("a", body="exit 1\n")
        self.harnesses("b")
        self.weights(a=10, b=1)
        failed = self.run_runner("--shard", "0", "2")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("scripts/verify-a.sh: FAILED", failed.stdout)
        passed = self.run_runner("--shard", "1", "2")
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertIn("All 1 harness(es) passed", passed.stdout)


if __name__ == "__main__":
    unittest.main()
