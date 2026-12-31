import json
import os
import threading
from pathlib import Path
from unittest import mock

from cs_tool import fixes, opener, review
from tests.test_card import can_symlink
from tests.test_judge import fix, matter, reply
from tests.test_review import NOW, ReviewCase

ALL = [fix("set_ticket_status", key="SHOP-20", status="implemented"), fix("clear_run", key="SHOP-31"),
       fix("add_fact", fact="The logs are fine.", source="src:0:s1")]


class FixesCase(ReviewCase):
    def setUp(self):
        super().setUp()
        fixes._started.clear()
        self.run_with(reply(matter(members="abc"), fixes=ALL))
        self.ids = [f["id"] for f in self.present()["fixes"]]
        self.opened = []
        patch = mock.patch.object(opener, "open_prompt", side_effect=lambda root, prompt: self.opened.append(prompt) or (True, "Opening."))
        self.open = patch.start()
        self.addCleanup(patch.stop)

    def files(self):
        return sorted((Path(self.root) / ".claude/notion-dev/align").glob("*"))

    def entry(self):
        return review.load(self.root)


class ApplyTest(FixesCase):
    def test_writes_file_and_opens_one_terminal(self):
        ok, message = fixes.apply(self.root, self.ids, self.found, NOW)
        self.assertTrue(ok, message)
        [file] = self.files()
        self.assertRegex(file.name, r"^[a-z0-9-]{8,40}\.json$")
        self.assertEqual(self.opened, ["/notion-dev:align " + file.name])
        body = json.loads(file.read_text(encoding="utf-8"))
        self.assertEqual((body["version"], body["results"], [f["id"] for f in body["fixes"]]), (1, {}, self.ids))
        self.assertEqual(set(body["fixes"][0]), {"id", "kind", "args", "reason", "source"})
        self.assertEqual(set(body["fixes"][0]["source"]), {"label", "link"})
        self.assertIn("Re: Logs", body["fixes"][2]["source"]["label"])
        self.assertEqual({f["state"] for f in self.present()["fixes"]}, {"applying"})

    def test_notion_dev_accepts_the_file(self):
        scripts = Path(__file__).resolve().parents[2] / "notion-dev" / "scripts"
        if not scripts.is_dir():
            self.skipTest("only in the pure-dev repository")
        import subprocess
        import sys
        fixes.apply(self.root, self.ids, self.found, NOW)
        done = subprocess.run([sys.executable, str(scripts / "align.py"), "read", "--root", self.root, "--file", self.files()[0].name],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_second_click_opens_nothing(self):
        jobs = [threading.Thread(target=fixes.apply, args=(self.root, self.ids, self.found, NOW)) for _ in range(4)]
        for job in jobs:
            job.start()
        for job in jobs:
            job.join()
        self.assertEqual((len(self.opened), len(self.files())), (1, 1))
        self.assertFalse(fixes.apply(self.root, self.ids, self.found, NOW + 60)[0])
        self.assertTrue(fixes.apply(self.root, self.ids, self.found, NOW + 25 * 3600)[0])

    def test_unknown_or_dismissed_fixes_are_refused(self):
        review.dismiss(self.root, self.ids[0])
        for ids in (["ghost"], [self.ids[0]], []):
            self.assertFalse(fixes.apply(self.root, ids, self.found, NOW)[0])
        self.assertEqual((self.opened, self.files()), ([], []))

    def test_failed_terminal_leaves_nothing_behind(self):
        self.open.side_effect = lambda *_: (False, "No terminal opened (x).")
        ok, message = fixes.apply(self.root, self.ids, self.found, NOW)
        self.assertFalse(ok)
        self.assertIn("No terminal", message)
        self.assertEqual((self.files(), self.entry()["applying"]), ([], {}))

    def test_dir_outside_the_project_refused(self):
        bad = ["../out", str(self.tmp / "out"), ".claude/../../out", "", 3]
        if can_symlink():
            (self.tmp / "out").mkdir()
            os.symlink(str(self.tmp / "out"), os.path.join(self.root, "linked"), target_is_directory=True)
            bad.append("linked/x")
        for folder in bad:
            found = dict(self.found, apply=dict(self.found["apply"], dir=folder))
            self.assertFalse(fixes.apply(self.root, self.ids, found, NOW)[0], folder)
        self.assertEqual((self.opened, self.entry()["applying"]), ([], {}))
        self.assertFalse(any(p.is_file() for p in (self.tmp / "out").rglob("*")))

    def test_an_unusable_prompt_is_refused(self):
        for prompt in ("/x {file}; rm", None, "-x {file}"):
            found = dict(self.found, apply=dict(self.found["apply"], prompt=prompt))
            self.assertFalse(fixes.apply(self.root, self.ids, found, NOW)[0])
        self.assertEqual((self.opened, self.files()), ([], []))


class ResultsTest(FixesCase):
    def write(self, results):
        [file] = self.files()
        body = json.loads(file.read_text(encoding="utf-8"))
        body["results"] = results
        file.write_text(json.dumps(body), encoding="utf-8")

    def shown(self):
        return {f["id"]: (f["state"], f["note"]) for f in self.present()["fixes"]}

    def test_results(self):
        a, b, c = self.ids
        fixes.apply(self.root, self.ids, self.found, NOW)
        fixes.results(self.root, NOW + 60)
        self.assertEqual(len(self.shown()), 3)
        self.write({a: {"status": "done", "reason": ""}, b: {"status": "skipped", "reason": "It is live."}})
        fixes.results(self.root, NOW + 60)
        self.assertEqual(self.shown(), {b: ("failed", "It is live."), c: ("applying", "")})
        self.assertEqual(len(self.files()), 1)
        self.write({a: {"status": "done", "reason": ""}, b: {"status": "skipped", "reason": "It is live."},
                    c: {"status": "failed", "reason": ""}})
        fixes.results(self.root, NOW + 60)
        self.assertEqual(self.files(), [])
        self.assertEqual(self.shown()[c][0], "failed")
        self.assertTrue(self.shown()[c][1])

    def test_an_unanswered_file_goes_after_24_hours(self):
        fixes.apply(self.root, self.ids, self.found, NOW)
        fixes.results(self.root, NOW + 25 * 3600)
        self.assertEqual((self.files(), self.entry()["applying"]), ([], {}))

    def test_a_deleted_or_damaged_file_frees_or_keeps_the_fixes(self):
        fixes.apply(self.root, self.ids, self.found, NOW)
        self.files()[0].write_text("{", encoding="utf-8")
        fixes.results(self.root, NOW + 600)
        self.assertEqual(len(self.entry()["applying"]), 3)
        self.files()[0].unlink()
        fixes.results(self.root, NOW + 60)
        self.assertEqual(len(self.entry()["applying"]), 3)
        fixes.results(self.root, NOW + 600)
        self.assertEqual(self.entry()["applying"], {})


class StartTest(FixesCase):
    def start(self, kind, target, found=None):
        return fixes.start(self.root, found or self.found, kind, target)

    def test_start_finish_and_talk(self):
        for kind, target in (("start", "SHOP-20"), ("finish", "SHOP-51"), ("talk", "")):
            ok, message, command = self.start(kind, target)
            self.assertTrue(ok, message)
            self.assertIn(self.opened[-1], command)
        self.assertEqual(self.opened, ["/notion-dev:ticket SHOP-20", "/notion-dev:finalize 216", "/notion-dev:status"])

    def test_start_refuses(self):
        for kind, target in (("start", "SHOP-999"), ("start", "SHOP-44"), ("start", "SHOP-13"), ("finish", "SHOP-31"),
                             ("finish", "SHOP-20"), ("erase", "SHOP-20")):
            self.assertFalse(self.start(kind, target)[0], (kind, target))
        for prompt in ("/x {key}; rm", None):
            found = dict(self.found, prompts=dict(self.found["prompts"], start=prompt))
            self.assertFalse(self.start("start", "SHOP-20", found)[0])
        self.assertEqual(self.opened, [])

    def test_the_same_target_twice_opens_one_terminal(self):
        self.start("start", "SHOP-20")
        ok, message, _ = self.start("start", "SHOP-20")
        self.assertFalse(ok)
        self.assertIn("already", message)
        self.assertEqual(len(self.opened), 1)
        with mock.patch.object(fixes.time, "monotonic", return_value=fixes.time.monotonic() + 121):
            self.assertTrue(self.start("start", "SHOP-20")[0])

    def test_a_failed_start_can_be_repeated(self):
        self.open.side_effect = lambda *_: (False, "No terminal.")
        self.assertFalse(self.start("start", "SHOP-20")[0])
        self.open.side_effect = None
        self.open.return_value = (True, "Opening.")
        self.assertTrue(self.start("start", "SHOP-20")[0])
