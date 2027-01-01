"""Which tickets may run together (spec §5.5, parallel): `parallel.batches`, deterministic.

Two tickets share a batch only with when neither waits for the other and disjoint declared
surfaces, where two globs overlap when either matches the other's literal prefix (or one
literal prefix contains the other), and two surfaces that both reach one `hotFiles` glob
overlap too. A ticket with no declared surface runs alone: fail closed.
"""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import parallel
from runtime import Invalid


def ticket(key, surface=None, waits_for=()):
    value = {"key": key, "waits_for": list(waits_for)}
    if surface is not None:
        value["surface"] = surface
    return value


class BatchTests(unittest.TestCase):
    def test_batches_respect_waits_for(self):
        tickets = [ticket("STO-3", ["web/**"], ["STO-1"]), ticket("STO-1", ["api/**"]), ticket("STO-2", ["docs/**"])]
        self.assertEqual(parallel.batches(tickets), [["STO-1", "STO-2"], ["STO-3"]])
        # The relation counts either way: the blocker never shares the blocked ticket's batch.
        chain = [ticket("STO-1", ["a/**"]), ticket("STO-2", ["b/**"], ["STO-1"]), ticket("STO-3", ["c/**"], ["STO-2"])]
        self.assertEqual(parallel.batches(chain), [["STO-1"], ["STO-2"], ["STO-3"]])
        outside = [ticket("STO-1", ["a/**"], ["STO-99"]), ticket("STO-2", ["b/**"])]
        self.assertEqual(parallel.batches(outside), [["STO-1", "STO-2"]])
        with self.assertRaisesRegex(Invalid, "wait for each other"):
            parallel.batches([ticket("STO-1", ["a/**"], ["STO-2"]), ticket("STO-2", ["b/**"], ["STO-1"])])

    def test_batches_split_on_hot_file(self):
        tickets = [ticket("STO-1", ["web/package.json", "web/src/**"]), ticket("STO-2", ["api/package.json"])]
        self.assertEqual(parallel.batches(tickets), [["STO-1", "STO-2"]])
        self.assertEqual(parallel.batches(tickets, hot_files=["**/package.json"]), [["STO-1"], ["STO-2"]])
        # A hot file only one of them reaches splits nothing.
        self.assertEqual(parallel.batches(tickets, hot_files=["web/package.json"]), [["STO-1", "STO-2"]])

    def test_wildcard_surfaces_split_on_a_wildcard_hot_file(self):
        # Neither literal prefix ("web/", "api/") matches "**/package.json", yet both surfaces
        # can touch one; the hot-file check over-approximates exactly as the surface check does.
        tickets = [ticket("STO-1", ["web/**"]), ticket("STO-2", ["api/**"])]
        self.assertEqual(parallel.batches(tickets), [["STO-1", "STO-2"]])
        self.assertEqual(parallel.batches(tickets, hot_files=["**/package.json"]), [["STO-1"], ["STO-2"]])
        self.assertEqual(parallel.batches(tickets, hot_files=["docs/**"]), [["STO-1", "STO-2"]])

    def test_overlapping_surfaces_split(self):
        self.assertTrue(parallel.overlap("src/**", "src/api/handler.py"))
        self.assertTrue(parallel.overlap("src/api/handler.py", "src/**"))
        self.assertTrue(parallel.overlap("src/**/*.py", "src/api/**"))     # literal prefixes nest
        self.assertTrue(parallel.overlap("SRC/Api", "src/api/x.py"))       # case and directories, as lanes.py
        self.assertTrue(parallel.overlap("**/*.md", "docs/x.md"))
        self.assertFalse(parallel.overlap("src/api/**", "src/web/**"))
        self.assertFalse(parallel.overlap("./web/a.ts", "web/b.ts"))
        tickets = [ticket("STO-1", ["src/**"]), ticket("STO-2", ["src/api/x.py"]), ticket("STO-3", ["lib/**"])]
        self.assertEqual(parallel.batches(tickets), [["STO-1", "STO-3"], ["STO-2"]])

    def test_no_declared_surface_runs_alone(self):
        tickets = [ticket("STO-1"), ticket("STO-2", ["b/**"]), ticket("STO-3", []), ticket("STO-4", ["d/**"])]
        self.assertEqual(parallel.batches(tickets), [["STO-1"], ["STO-2", "STO-4"], ["STO-3"]])

    def test_batch_size_follows_max_concurrent(self):
        tickets = [ticket("STO-%d" % n, ["d%d/**" % n]) for n in range(1, 6)]
        self.assertEqual(parallel.batches(tickets, limit=2), [["STO-1", "STO-2"], ["STO-3", "STO-4"], ["STO-5"]])
        self.assertEqual(parallel.batches(tickets), [[t["key"] for t in tickets]])

    def test_malformed_input_is_refused(self):
        for bad in ([{"key": ""}], [{"key": "STO-1"}, {"key": "STO-1"}], [{"key": "STO-1", "surface": "a/**"}],
                    [{"key": "STO-1", "waits_for": "STO-2"}], {"key": "STO-1"}, ["STO-1"]):
            with self.assertRaises(Invalid):
                parallel.batches(bad)
        with self.assertRaises(Invalid):
            parallel.batches([ticket("STO-1", ["a"])], hot_files="a")
        with self.assertRaises(Invalid):
            parallel.batches([ticket("STO-1", ["a"])], limit=0)

    def test_config_reads_max_concurrent_and_hot_files(self):
        self.assertEqual(parallel.settings({}), {"max_concurrent": 2, "hot_files": []})
        self.assertEqual(parallel.settings({"parallel": {"maxConcurrent": 3, "hotFiles": ["x"]}}),
                         {"max_concurrent": 3, "hot_files": ["x"]})
        for bad in (0, -1, True, "2", 1.5):
            with self.assertRaises(Invalid):
                parallel.settings({"parallel": {"maxConcurrent": bad}})

    def test_schema_declares_the_same_defaults(self):
        schema = json.loads((ROOT / "plugins/notion-dev/schema/notion-dev.config.schema.json").read_text(encoding="utf-8"))
        block = schema["properties"]["parallel"]
        self.assertFalse(block["additionalProperties"])
        limit, hot = block["properties"]["maxConcurrent"], block["properties"]["hotFiles"]
        self.assertEqual((limit["type"], limit["minimum"], limit["default"]),
                         ("integer", 1, parallel.DEFAULT_MAX_CONCURRENT))
        self.assertEqual((hot["type"], hot["items"]["type"], hot["default"]), ("array", "string", []))


if __name__ == "__main__":
    unittest.main()
