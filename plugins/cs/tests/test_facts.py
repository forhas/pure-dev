import copy
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from cs_tool import card, facts, issues, projects, store
from tests.base import ROOT
from tests.test_card import RepoCase, can_symlink, git

BASIC = ROOT / "tests" / "fixtures" / "facts-basic.json"
SINCE = "2026-12-20T09:00:00Z"


class FactsCase(RepoCase):
    def facts_provider(self, root, body="", facts_argv=None):
        """The card provider of RepoCase plus a `facts` command. `body` prints; default: the demo shop."""
        self.provider(root)
        script = self.tmp / ("facts-%s.py" % Path(root).name)
        script.write_text("import json, sys\nopen(%r, 'w').write(json.dumps(sys.argv[1:]))\n%s\n" % (
            str(self.tmp / "facts-args.json"),
            body or "sys.stdout.buffer.write(open(%r, 'rb').read())" % str(BASIC)), encoding="utf-8")
        pointer = Path(root) / card.PROVIDER
        info = json.loads(pointer.read_text(encoding="utf-8"))
        info["facts"] = facts_argv or [sys.executable, str(script)]
        pointer.write_text(json.dumps(info), encoding="utf-8")

    def collect(self, root, states=None):
        return facts.collect(root, store.all_records()[0], states or {}, SINCE)


class CollectTest(FactsCase):
    def test_the_facts_command_gets_the_arguments_and_its_facts_are_returned(self):
        root = self.repo()
        self.facts_provider(root)
        found = self.collect(root)
        self.assertEqual(json.loads((self.tmp / "facts-args.json").read_text()), ["--since", SINCE, "--root", root])
        basic = json.loads(BASIC.read_text(encoding="utf-8"))
        self.assertEqual({k: found[k] for k in basic}, basic)

    def test_records_of_this_project_only(self):
        root, other = self.repo(), self.repo("other")
        self.add("a", cwd=root, topic="One", action="Do it", status="you", manual_next="My words")
        self.add("b", cwd=other)
        store.add_note("Remember", "2027-01-02", root)
        found = self.collect(root, {"a": {"state": "running"}})
        self.assertEqual([(s["id"], s["rec"], s["title"], s["typed_next"], s["running"]) for s in found["sessions"]],
                         [("rec:a", "a", "One", "My words", True)])
        self.assertEqual([(n["text"], n["due"]) for n in found["notes"]], [("Remember", "2027-01-02")])
        self.assertTrue(found["notes"][0]["id"].startswith("rec:note-"))

    def test_an_idle_session_in_an_open_terminal_is_not_running(self):
        root = self.repo()
        self.add("a", cwd=root)
        self.assertFalse(self.collect(root, {"a": {"state": "open"}})["sessions"][0]["running"])

    def test_closed_after_14_days_left_out(self):
        root, now = self.repo(), time.time()
        self.add("a", cwd=root, topic="Fresh", state="done", closed_at=now - 13 * 86400)
        self.add("b", cwd=root, topic="Old", state="done", closed_at=now - 15 * 86400)
        self.assertEqual(self.collect(root)["closed"], ["Fresh"])

    def test_without_provider_or_facts_argv(self):
        root = self.repo()
        found = self.collect(root)
        self.assertEqual((found["tickets"], found["items"], found["apply"], found["warnings"]), ([], [], {}, []))
        self.provider(root)
        warnings = self.collect(root)["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("notion-dev", warnings[0])

    def test_tracked_or_linked_pointer_is_refused(self):
        root = self.repo()
        self.facts_provider(root)
        git("add", "-f", ".claude", cwd=root)
        self.assertIn("tracked", self.collect(root)["warnings"][0])
        self.assertFalse((self.tmp / "facts-args.json").exists())
        if can_symlink():
            other = self.repo("linked")
            self.facts_provider(other)
            folder = Path(other) / ".claude"
            folder.rename(self.tmp / "elsewhere")
            os.symlink(str(self.tmp / "elsewhere"), str(folder), target_is_directory=True)
            self.assertIn("symlink", self.collect(other)["warnings"][0])

    def test_provider_failure_is_a_warning(self):
        for name, body, kind in (("code", "sys.stderr.write('private words'); sys.exit(1)", "exit-code"),
                                 ("json", "print('private words')", "invalid-json"),
                                 ("shape", "print('{\"version\": 1, \"tickets\": [3]}')", "invalid-facts"),
                                 ("unread", "d = json.load(open(%r, encoding='utf-8')); d['unread'] = 'prs'; print(json.dumps(d))" % str(BASIC),
                                  "invalid-facts"),
                                 ("hang", "import time; time.sleep(30)", "timeout")):
            with self.subTest(name), mock.patch.object(facts, "TIMEOUT", 1 if name == "hang" else 60):
                root = self.repo(name)
                self.add("rec-" + name, cwd=root)
                self.facts_provider(root, body)
                with mock.patch.object(issues, "record") as record:
                    found = self.collect(root)
                self.assertEqual((len(found["warnings"]), len(found["sessions"]), found["tickets"]), (1, 1, []))
                self.assertEqual(set(found["unread"]), set(facts.SECTIONS))
                self.assertEqual(record.call_args.args[0], "facts:" + kind)
                self.assertNotIn("private", json.dumps(record.call_args.args))

    def test_hebrew_and_spaces(self):
        root = self.repo("my שלום repo")
        self.facts_provider(root, "d = json.load(open(%r, encoding='utf-8')); d['items'][0]['subject'] = 'תוכנית';"
                            "sys.stdout.buffer.write(json.dumps(d, ensure_ascii=False).encode('utf-8'))" % str(BASIC))
        self.add("a", cwd=root, topic="שדרוג")
        found = self.collect(root)
        self.assertEqual((found["items"][0]["subject"], found["sessions"][0]["title"], found["warnings"]),
                         ("תוכנית", "שדרוג", []))
        self.assertIn("תוכנית", facts.for_prompt(found)[0])


class ReadingTest(FactsCase):
    def setUp(self):
        super().setUp()
        self.root = self.repo()
        self.facts_provider(self.root)
        self.add("a", cwd=self.root, topic="One", updated=1000.0)
        store.add_note("Remember", None, self.root)
        self.found = self.collect(self.root)

    def changed(self, fn):
        other = copy.deepcopy(self.found)
        fn(other)
        return facts.changes(facts.row_prints(self.found), facts.row_prints(other)) > 0

    def test_a_tickets_text_counts_only_by_its_sha(self):
        def shas(f, sha):
            for t in f["tickets"]:
                t.update(text_sha=sha + t["key"])
        self.assertFalse(self.changed(lambda f: [t.pop("text", None) for t in f["tickets"]]))       # offline
        self.assertFalse(self.changed(lambda f: [t.update(text="Cut shorter") for t in f["tickets"]]))
        self.assertFalse(self.changed(lambda f: shas(f, "a")))      # no text_sha before: no news
        bare = copy.deepcopy(self.found)
        shas(self.found, "a")
        self.assertFalse(self.changed(lambda f: f.update(tickets=bare["tickets"])))
        self.assertTrue(self.changed(lambda f: shas(f, "b")))
        more = lambda f: f["tickets"].append(dict(f["tickets"][0], id="ticket:SHOP-99", key="SHOP-99"))
        other = copy.deepcopy(self.found)
        more(other)
        self.assertEqual(facts.changes(facts.row_prints(self.found), facts.row_prints(other)), 1)

    def test_a_review_without_the_shas_keeps_those_of_the_one_before(self):
        rows = lambda sha, status="can-start", old=None: facts.row_prints(
            dict(self.found, tickets=[dict(self.found["tickets"][1], status=status, **sha)]), old)
        kept = rows({}, "in-progress", rows({"text_sha": "a"}))
        self.assertEqual((facts.changes(kept, rows({"text_sha": "a"}, "in-progress")), facts.changes(kept, rows({"text_sha": "b"}, "in-progress"))), (0, 1))

    def test_a_section_that_could_not_be_read_keeps_its_old_prints(self):
        old = facts.row_prints(self.found)
        away = dict(self.found, unread=["prs", "runs", "releases"], prs=[],
                    runs=[dict(r, pr_merged=False, clearable=False) for r in self.found["runs"]])
        self.assertEqual(facts.row_prints(away, old), old)
        away["epics"] = away["epics"][1:]           # what was read, is compared
        self.assertEqual(facts.changes(old, facts.row_prints(away, old)), 1)

    def test_in_a_section_read_in_part_the_rows_that_are_there_are_compared(self):
        """One mail source of two is broken for days; a mail in the other one is news."""
        lost, *rest = self.found["items"]
        old, away = facts.row_prints(self.found), dict(self.found, unread=["items"], items=rest)
        self.assertEqual(facts.row_prints(away, old), old)
        away["items"] = [dict(rest[0], text="An answer."), dict(rest[1], id="src:1:new"), *rest[1:]]
        now = facts.row_prints(away, old)
        self.assertEqual(facts.changes(old, now), 2)
        self.assertEqual(facts.changes(now, facts.row_prints(dict(away, unread=[], items=[lost, *away["items"]]), now)), 0)

    def test_an_epic_that_came_without_its_brief_keeps_the_one_it_had(self):
        first, *rest = self.found["epics"]
        first.update(brief_date="2026-12-20", threads=["Ask Dana"])
        old = facts.row_prints(self.found)
        bare = dict(first, brief_date="", threads=[], next=["News."])
        away = dict(self.found, unread=["epics"], epics=[bare, *rest])
        self.assertEqual(facts.filled(away, self.found)["epics"][0], dict(first, next=["News."]))
        kept = facts.row_prints(away, old)
        self.assertEqual(facts.changes(old, kept), 0)
        self.assertEqual(facts.changes(kept, facts.row_prints(dict(self.found, epics=[dict(first, next=["News."]), *rest]))), 1)
        self.assertEqual(facts.changes(old, facts.row_prints(dict(away, unread=[]), old)), 1)       # the brief is gone

    def test_what_could_not_be_read_is_shown_as_it_was(self):
        first, *rest = self.found["items"]
        runs = [dict(r, pr_merged=False, clearable=False) for r in self.found["runs"]]
        away = dict(self.found, unread=["items", "runs", "prs", "done"], runs=runs, prs=[], items=[dict(first, text="New.")])
        shown = facts.filled(away, self.found)
        self.assertEqual((shown["runs"], shown["prs"], shown["unread"]), (self.found["runs"], self.found["prs"], away["unread"]))
        self.assertEqual({i["id"]: i["text"] for i in shown["items"]}, {**{i["id"]: i["text"] for i in rest}, first["id"]: "New."})
        nothing = {**self.found, "unread": [*facts.SECTIONS], "prompts": {}, "apply": {}, **{n: [] for n in facts.SECTIONS}}
        shown = facts.filled(nothing, self.found)
        self.assertEqual([shown[k] for k in ("tickets", "prompts", "apply")], [self.found[k] for k in ("tickets", "prompts", "apply")])
        self.assertIs(facts.filled(nothing, None), nothing)
        self.assertIs(facts.filled(self.found, nothing), self.found)

    def test_claude_and_the_owner_hear_what_was_not_read(self):
        text, cut = facts.for_prompt(dict(self.found, unread=["prs", "runs"]))
        self.assertIn("pull requests, runs", cut["notes"][0])
        self.assertIn(cut["notes"][0], json.loads(text)["warnings"])
        self.assertEqual((cut["unread"], facts.for_prompt(self.found)[1]["notes"]), (["prs", "runs"], []))

    def test_the_prompt_has_the_text_but_not_its_sha(self):
        self.found["tickets"][1]["text_sha"] = "f00d"
        text = facts.for_prompt(self.found)[0]
        self.assertIn("every retry apart", text)
        self.assertNotIn("f00d", text)

    def test_fingerprint_ignores_volatile(self):
        def volatile(f):
            f.update(generated="x", tickets_synced="x", done=["x"], closed=["x"], since="x", warnings=["x"])
            f["runs"][0]["age_days"] += 1
            f["sessions"][0]["running"] = True
        self.assertFalse(self.changed(volatile))
        self.assertFalse(self.changed(lambda f: f["items"].reverse()))
        draft = next(n for n, i in enumerate(self.found["items"]) if i["state"] == "draft")
        self.assertTrue(self.changed(lambda f: f["items"][draft].update(state="sent")))
        self.assertTrue(self.changed(lambda f: f["tickets"][0].update(status="Done")))
        self.assertTrue(self.changed(lambda f: f["sessions"][0].update(updated=1001.0)))
        self.assertTrue(self.changed(lambda f: f["notes"][0].update(text="Edited")))

    def test_evidence_names_everything(self):
        known = facts.evidence(self.found)
        ids = [r["id"] for k in ("tickets", "epics", "runs", "prs", "items", "sessions", "notes") for r in self.found[k]]
        self.assertEqual(set(known), set(ids))
        self.assertEqual(known["src:0:d1"], {"kind": "Client mail", "date": "2026-12-30 15:31Z", "state": "draft",
                                             "label": "Payment provider plan (me -> dana@example.com)",
                                             "link": "https://mail.example.com/d1"})
        self.assertEqual(known["rec:a"]["kind"], "session")

    def test_large_project_fits(self):
        big = copy.deepcopy(self.found)
        session, ticket, item = big["sessions"][0], big["tickets"][0], big["items"][0]
        big["sessions"] = [dict(session, id="rec:%d" % n, rec=str(n), updated=float(n), context="c" * 400) for n in range(400)]
        big["tickets"] = [dict(ticket, id="ticket:X-%d" % n, key="X-%d" % n) for n in range(400)]
        big["items"] = [dict(item, id="src:0:%d" % n, time="2026-12-%02d" % (28 - n), text="t" * 5000) for n in range(10)]
        text, cut = facts.for_prompt(big)
        left = cut["records"]
        self.assertLessEqual(len(text), 200000)
        sent = json.loads(text)
        self.assertEqual(len(sent["items"]), 10)        # what arrived outranks the oldest sessions
        self.assertTrue(left)
        self.assertEqual(cut["notes"], ["The project is too large for one review: %d of 400 sessions were left out." % len(left)])
        self.assertEqual(sent["warnings"][-1:], cut["notes"])
        self.assertEqual(sorted(map(int, left)), list(range(len(left))))
        self.assertEqual(len(sent["sessions"]) + len(left), 400)
        self.assertEqual(len(sent["tickets"]), 400)

    def test_the_oldest_items_go_first_and_no_session_goes_while_items_remain(self):
        big = copy.deepcopy(self.found)
        big["items"] = [dict(big["items"][0], id="src:0:%d" % n, time="2026-12-%02d" % (n + 1), text="t" * 30000)
                        for n in range(9)]
        text, cut = facts.for_prompt(big)
        left = cut["records"]
        kept = [i["id"] for i in json.loads(text)["items"]]
        self.assertEqual(left, [])
        self.assertEqual(kept, ["src:0:%d" % n for n in range(8, 8 - len(kept), -1)])
        self.assertLess(len(kept), 9)
        self.assertEqual(cut["sources"], [])
        self.assertIn("%d of 9 messages or threads from Client mail (read back to 2026-12-%02d)" % (9 - len(kept), 10 - len(kept)), cut["notes"][0])

    def test_items_without_a_time(self):
        """The lines of a source without a `review` command."""
        found = copy.deepcopy(self.found)
        found["items"] = [dict(found["items"][0], id="src:0:%d" % n, time="", text="t" * 30000) for n in range(9)]
        self.assertEqual(facts.for_prompt(dict(found, items=found["items"][:1]))[1]["notes"], [])
        notes = facts.for_prompt(found)[1]["notes"]
        self.assertRegex(notes[0], r"\d of 9 messages or threads from Client mail were left out")

    def test_resolved_tickets_go_before_mail_and_sessions(self):
        big = copy.deepcopy(self.found)
        ticket = big["tickets"][0]
        big["tickets"] = [dict(ticket, id="ticket:X-%d" % n, key="X-%d" % n, title="t" * 200, resolved=n >= 50) for n in range(900)]
        sent = json.loads(facts.for_prompt(big)[0])
        self.assertEqual((len(sent["items"]), len(sent["sessions"])), (len(big["items"]), len(big["sessions"])))
        self.assertEqual(len([t for t in sent["tickets"] if not t.get("resolved")]), 50)
        self.assertRegex(sent["warnings"][-1], r"\d+ of 850 finished tickets were left out")
