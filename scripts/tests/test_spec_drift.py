"""`specs.py drift`: which open tickets cite a spec section that changed between two pins (#121).

Synthetic repositories only, for both shapes a spec has: a folder and a submodule.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import specs
from runtime import atomic_json, git, read_json

SHOW = """import sys
from pathlib import Path
spec = Path(sys.argv[3]) / (sys.argv[1] + ".md")
if not spec.is_file():
    sys.exit("unknown id " + sys.argv[1])
sys.stdout.write(spec.read_text(encoding="utf-8"))
"""
RESOLVE = ["{python}", "tools/show.py", "{id}", "--root", "{path}"]


def run(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "protocol.file.allow=always", "-c", "user.name=t",
                    "-c", "user.email=t@example.invalid", *args], check=True, capture_output=True)


class Folder(unittest.TestCase):
    """The spec is a folder of this repository."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "project"
        self.repo.mkdir()
        run(self.repo, "init", "-q", "-b", "main")
        (self.repo / "tools").mkdir(); (self.repo / "tools/show.py").write_text(SHOW, encoding="utf-8")
        self.config(RESOLVE)
        self.spec_repo = self.repo
        self.make_spec()
        self.start = self.publish({"A": "a1", "B": "b1", "C": "c1"}, "one")

    prefix = "spec/"    # where the spec sits inside the repository that holds it

    def make_spec(self):
        (self.repo / "spec").mkdir()

    def commit_index(self):
        run(self.repo, "commit", "-qm", "link")

    def config(self, resolve, extra=()):
        atomic_json(self.repo / ".claude/notion-dev.config.json", {
            "knowledge": {"python": sys.executable},
            "specSources": [{"name": "tree", "path": "spec", "citation": r"\[([A-Z])\]", "resolve": resolve}, *extra]})

    def publish(self, sections, message, remove=()):
        """Change the spec, commit it in this repository and return the commit."""
        for name, text in sections.items():
            (self.repo / "spec" / (name + ".md")).write_text(text + "\n", encoding="utf-8")
        for name in remove:
            (self.repo / "spec" / (name + ".md")).unlink()
        run(self.repo, "add", "-A")
        run(self.repo, "commit", "-qm", message)
        return git(self.repo, "rev-parse", "HEAD")

    def tickets(self, **cited):
        """{"T_2": "[A] [B]"} -> ticket TEST-2 of epic TEST-1; T_7 of epic TEST-6 and so on."""
        entries = []
        for name, text in cited.items():
            number = int(name.split("_")[1])
            path = self.root / (name + ".md")
            path.write_text(text, encoding="utf-8")
            entries.append({"key": "TEST-%d" % number, "epic": "TEST-%d" % (1 if number < 6 else 6), "file": str(path)})
        return entries

    def mark(self, revision):
        specs.mark(self.repo, revision)
        run(self.repo, "add", ".claude/notion-dev.spec-checked.json")
        run(self.repo, "commit", "-qm", "checked")

    def drift(self, tickets, since=None):
        return specs.drift(self.repo, "main", tickets, since)

    def test_changed_added_and_removed_sections_give_one_fact_per_epic(self):
        self.mark(self.start)
        now = self.publish({"A": "a2", "D": "d1"}, "two", remove=["B"])
        result = self.drift(self.tickets(T_2="[A] [B] [C]", T_3="[A] [D]", T_7="[C]"))
        self.assertEqual({c["id"]: c["status"] for c in result["changed"]}, {"A": "changed", "B": "removed", "D": "added"})
        self.assertEqual([e["epic"] for e in result["epics"]], ["TEST-1"])    # TEST-6 cites only the unchanged C
        fact = result["epics"][0]["fact"]
        for part in ("tree", "A (changed)", "B (removed)", "D (added)", "TEST-2", "TEST-3", self.start[:7], now[:7]):
            self.assertIn(part, fact)
        self.assertNotIn("\n", fact)
        self.assertEqual((result["revision"], result["since"], result["baseline"]), (now, self.start, False))

    def test_nothing_changed_is_reported_as_nothing(self):
        self.mark(self.start)
        result = self.drift(self.tickets(T_2="[A]"))
        self.assertEqual((result["changed"], result["epics"], result["baseline"]), ([], [], False))

    def test_without_a_stored_commit_nothing_is_compared_and_since_compares(self):
        self.publish({"A": "a2"}, "two")
        tickets = self.tickets(T_2="[A]")
        first = self.drift(tickets)
        self.assertEqual((first["baseline"], first["epics"]), (True, []))
        self.assertEqual(self.drift(tickets, self.start)["changed"][0]["id"], "A")

    def test_since_overrides_the_stored_commit(self):
        now = self.publish({"A": "a2"}, "two")
        self.mark(now)
        self.assertEqual(self.drift(self.tickets(T_2="[A]"), self.start)["changed"][0]["id"], "A")

    def test_mark_writes_one_line_that_drift_reads(self):
        specs.mark(self.repo, self.start)
        path = self.repo / ".claude/notion-dev.spec-checked.json"
        self.assertEqual(read_json(path), {"revision": self.start})
        self.assertNotIn(b"\r\n", path.read_bytes())

    def test_a_stored_commit_that_is_gone_stops(self):
        self.mark("0" * 40)
        with self.assertRaisesRegex(ValueError, "--since"):
            self.drift(self.tickets(T_2="[A]"))

    def test_a_resolve_that_does_not_read_from_path_is_refused(self):
        self.config(["{python}", "tools/show.py", "{id}"])
        with self.assertRaisesRegex(ValueError, "{path}"):
            self.drift(self.tickets(T_2="[A]"), self.start)

    def test_an_id_that_resolves_at_neither_pin_is_reported_not_flagged(self):
        self.mark(self.start)
        self.publish({"A": "a2"}, "two")
        result = self.drift(self.tickets(T_2="[A] [Z]"))
        self.assertEqual([m["id"] for m in result["missing"]], ["Z"])
        self.assertNotIn("Z", result["epics"][0]["fact"])

    def test_every_id_failing_at_one_pin_is_a_broken_command_not_a_removed_spec(self):
        self.mark(self.start)
        self.publish({}, "gone", remove=["A", "B"])
        with self.assertRaisesRegex(ValueError, "broken"):
            self.drift(self.tickets(T_2="[A] [B]"))

    def test_the_checkout_content_does_not_matter(self):
        self.mark(self.start)
        self.publish({"B": "b2"}, "two")    # the pins differ, so both trees are really read
        (self.repo / "spec/A.md").write_text("uncommitted\n", encoding="utf-8")
        self.assertEqual(self.drift(self.tickets(T_2="[A]"))["changed"], [])

    def test_a_source_added_after_the_stored_commit_has_no_baseline(self):
        self.mark(self.start)
        (self.repo / "other").mkdir(); (self.repo / "other/A.md").write_text("x\n", encoding="utf-8")
        self.publish({}, "other source")
        self.config(RESOLVE, [{"name": "other", "path": "other", "citation": r"\{([A-Z])\}", "resolve": RESOLVE}])
        result = self.drift(self.tickets(T_2="[A] {A}"))
        self.assertEqual((result["changed"], result["unchecked"]), ([], ["other"]))

    def test_a_link_in_the_spec_archive_is_refused(self):
        self.mark(self.start)
        # Added to the index directly, so it is a link on Windows too.
        blob = subprocess.run(["git", "-C", str(self.spec_repo), "hash-object", "-w", "--stdin"], input=b"A.md",
                              check=True, capture_output=True).stdout.decode().strip()
        run(self.spec_repo, "update-index", "--add", "--cacheinfo", "120000,%s,%sL.md" % (blob, self.prefix))
        self.commit_index()
        with self.assertRaisesRegex(ValueError, "link"):
            self.drift(self.tickets(T_2="[A]"))

    def test_the_stored_commit_comes_from_the_ref_not_the_checkout(self):
        self.mark(self.start)
        self.publish({"A": "a2"}, "two")
        run(self.repo, "checkout", "-q", "-b", "elsewhere")
        (self.repo / ".claude/notion-dev.spec-checked.json").unlink()
        self.assertEqual(self.drift(self.tickets(T_2="[A]"))["changed"][0]["id"], "A")

    def test_one_cited_id_failing_at_both_pins_still_stops(self):
        self.mark(self.start)
        self.publish({"A": "a2"}, "two")
        self.config(["{python}", "tools/absent.py", "{id}", "{path}"])
        with self.assertRaisesRegex(ValueError, "broken"):
            self.drift(self.tickets(T_2="[A]"))

    @unittest.skipIf(sys.platform == "win32", "Windows has no executable bit")
    def test_a_resolver_shipped_inside_the_spec_stays_executable(self):
        script = "#!/bin/sh\ncat \"$2/$1.md\"\n"
        (self.repo / "spec/show").write_text(script, encoding="utf-8", newline="\n")
        (self.repo / "spec/show").chmod(0o755)
        self.config(["{path}/show", "{id}", "{path}"])
        before = self.publish({"show-marker": "x"}, "resolver")
        self.publish({"A": "a2"}, "two")
        self.assertEqual(self.drift(self.tickets(T_2="[A]"), before)["changed"][0]["id"], "A")

    def test_names_windows_reads_as_paths_are_refused(self):
        for bad in ("..\\..\\evil", "C:\\evil", "a/C:/evil", "c:evil", "/abs", "a/../b"):
            self.assertTrue(specs.unsafe(bad), bad)
        for good in ("a.md", "dir/REQ:1.md", "a..b/c"):
            self.assertFalse(specs.unsafe(good), good)

    def test_the_command_line_reads_the_committed_config_and_prints_json(self):
        tickets = self.root / "tickets.json"
        atomic_json(tickets, self.tickets(T_2="[A]"))
        done = subprocess.run([sys.executable, str(ROOT / "plugins/notion-dev/scripts/specs.py"), "drift",
                               "--project", str(self.repo), "--ref", "main", "--tickets", str(tickets)],
                              capture_output=True, check=True)
        self.assertTrue(json.loads(done.stdout.decode("utf-8"))["baseline"])

    def test_a_project_without_the_key_is_told_so(self):
        atomic_json(self.repo / ".claude/notion-dev.config.json", {})
        with self.assertRaisesRegex(ValueError, "specSources is not set"):
            self.drift([])


class Submodule(Folder):
    """The spec is a submodule: the old pin is the gitlink the older commit recorded."""

    prefix = ""

    def commit_index(self):
        run(self.spec_repo, "commit", "-qm", "link")
        run(self.repo, "add", "spec"); run(self.repo, "commit", "-qm", "link")

    def make_spec(self):
        self.upstream = self.root / "upstream"
        self.upstream.mkdir()
        run(self.upstream, "init", "-q", "-b", "main")
        (self.upstream / "A.md").write_text("seed\n", encoding="utf-8")
        run(self.upstream, "add", "-A"); run(self.upstream, "commit", "-qm", "seed")
        run(self.repo, "submodule", "add", "-q", str(self.upstream), "spec")
        self.spec_repo = self.repo / "spec"

    def publish(self, sections, message, remove=()):
        for name, text in sections.items():
            (self.repo / "spec" / (name + ".md")).write_text(text + "\n", encoding="utf-8")
        for name in remove:
            (self.repo / "spec" / (name + ".md")).unlink()
        if sections or remove:
            run(self.repo / "spec", "add", "-A")
            run(self.repo / "spec", "commit", "-qm", message)
        run(self.repo, "add", "-A")
        run(self.repo, "commit", "-qm", message, "--allow-empty")
        return git(self.repo, "rev-parse", "HEAD")

    def test_changed_added_and_removed_sections_give_one_fact_per_epic(self):
        self.mark(self.start)
        old = git(self.repo / "spec", "rev-parse", "HEAD")
        now = self.publish({"A": "a2", "D": "d1"}, "two", remove=["B"])
        new = git(self.repo / "spec", "rev-parse", "HEAD")
        result = self.drift(self.tickets(T_2="[A] [B] [C]", T_3="[A] [D]", T_7="[C]"))
        self.assertEqual({c["id"]: c["status"] for c in result["changed"]}, {"A": "changed", "B": "removed", "D": "added"})
        self.assertIn(old[:7], result["epics"][0]["fact"])
        self.assertIn(new[:7], result["epics"][0]["fact"])
        self.assertEqual(result["revision"], now)

    def test_a_path_inside_the_submodule_is_compared(self):
        self.config(RESOLVE)
        value = read_json(self.repo / ".claude/notion-dev.config.json")
        value["specSources"][0]["path"] = "spec/docs"
        atomic_json(self.repo / ".claude/notion-dev.config.json", value)
        (self.repo / "spec/docs").mkdir()
        before = self.publish({"docs/A": "a1"}, "docs")
        self.publish({"docs/A": "a2"}, "docs changed")
        self.assertEqual(self.drift(self.tickets(T_2="[A]"), before)["changed"][0]["status"], "changed")
        # A commit from before the folder existed inside the submodule has no baseline.
        self.assertEqual(self.drift(self.tickets(T_2="[A]"), self.start)["unchecked"], ["tree"])

    def test_an_uninitialised_submodule_stops(self):
        self.mark(self.start)
        self.publish({"A": "a2"}, "two")
        run(self.repo, "submodule", "deinit", "-f", "spec")
        with self.assertRaisesRegex(ValueError, "submodule update --init"):
            self.drift(self.tickets(T_2="[A]"))


if __name__ == "__main__":
    unittest.main()
