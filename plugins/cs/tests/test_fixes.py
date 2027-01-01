import json
import os
import threading
import time
from pathlib import Path
from unittest import mock

from cs_tool import card, fixes, judge, opener, review
from cs_tool.board import Boards
from tests.test_board import BASIC as BOARD
from tests.test_board import Provider, answer
from tests.test_card import can_symlink
from tests.test_judge import fix, matter, reply
from tests.test_review import NOW, ReviewCase

ALL = [fix("clear_run", key="SHOP-31"), fix("clear_run", key="SHOP-32"), fix("add_fact", fact="The logs are fine.", source="src:0:s1")]


class FixesCase(ReviewCase):
    def setUp(self):
        super().setUp()
        fixes._started.clear()
        self.found["runs"].append(dict(self.found["runs"][0], id="run:SHOP-32", key="SHOP-32"))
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


class AtOnceTest(FixesCase):
    """Changes of tickets go to the provider, the rest to a session."""

    def setUp(self):
        super().setUp()
        next(e for e in self.found["epics"] if e["key"] == "SHOP-12")["next"] = []
        for t in self.found["tickets"]:
            t["resolved"] = t["resolved"] or t["epic"] == "SHOP-12"
        self.run_with(reply(matter(members="abc"), fixes=[fix("set_ticket_status", key="SHOP-20", status="dropped"),
                                                         fix("close_epic", key="SHOP-12"), *ALL]))
        self.drop, self.close, *self.rest = [f["id"] for f in self.present()["fixes"]]
        self.asked, self.back = [], {"op": "move", "args": {"key": "SHOP-20", "to": "ready", "seen": "a1"}}
        self.reply = answer(True, "SHOP-20 is dropped.", undo=self.back)
        self.board = json.loads(json.dumps(BOARD))
        self.board["tickets"] = [t for t in self.board["tickets"] if t["key"] != "SHOP-53"]
        self.row("SHOP-13").update(open=False, stage="merged")
        for item in self.epic()["done_when"]:
            item["met"] = True

    def row(self, key):
        return next(t for t in self.board["tickets"] if t["key"] == key)

    def epic(self):
        return next(e for e in self.board["epics"] if e["key"] == "SHOP-12")

    def boards(self, change=None):
        """A stand-in without a queue; RealBoardsTest has the real one."""
        def run(_, op, args, check, since=0):
            why = check(self.board)
            return answer(False, why) if why else (change or self.change)(op, args)
        return mock.Mock(change=run, clock=lambda: 0)

    def change(self, op, args, check=None):
        why = check(self.board) if check else ""
        if why:
            return answer(False, why)
        self.asked.append((op, args, {f["id"]: f["state"] for f in self.present()["fixes"]}))
        return self.reply

    def apply(self, *ids, now=NOW + 5):
        return fixes.apply(self.root, list(ids), self.found, now, self.boards())

    def fixes(self):
        return {f["id"]: (f["state"], f["note"], f["direct"]) for f in self.present(found=self.found)["fixes"]}

    def test_a_change_of_a_ticket_is_done_at_once(self):
        self.assertEqual(self.apply(self.drop), (True, "SHOP-20 is dropped."))
        [(op, args, shown)] = self.asked
        self.assertEqual((op, args, shown[self.drop]), ("move", {"key": "SHOP-20", "to": "dropped"}, "applying"))
        self.assertEqual((self.opened, self.files(), self.entry()["applying"]), ([], [], {}))
        self.assertNotIn(self.drop, self.fixes())
        [row] = self.present()["applied"]
        self.assertEqual((row["id"], row["undo"]), (self.drop, True))
        self.assertTrue(row["text"].startswith("Mark SHOP-20 "))
        self.assertFalse(self.apply(self.drop)[0])
        self.assertEqual(len(self.asked), 1)

    def test_undo(self):
        self.apply(self.drop)
        self.reply = answer(False, "GitHub cannot be reached.")
        self.assertEqual(fixes.undo(self.root, self.drop, self.change), (False, "GitHub cannot be reached."))
        self.assertEqual(len(self.present()["applied"]), 1)
        self.reply = answer(True, "SHOP-20 can start.")
        self.assertEqual(fixes.undo(self.root, self.drop, self.change), (True, "SHOP-20 can start."))
        self.assertEqual(self.asked[-1][:2], (self.back["op"], self.back["args"]))
        self.assertEqual((self.present()["applied"], self.fixes()[self.drop]), ([], ("", "", True)))
        self.assertFalse(fixes.undo(self.root, self.drop, self.change)[0])
        self.reply = answer(True, "Closed.")        # the provider has no way back
        self.apply(self.close)
        self.assertEqual((self.asked[-1][:2], self.present()["applied"][0]["undo"]), (("close_epic", {"key": "SHOP-12"}), False))
        self.assertFalse(fixes.undo(self.root, self.close, self.change)[0])

    def test_undo_takes_nothing_newer_back(self):
        self.row("SHOP-20").update(stage="dropped", open=False)
        self.reply = answer(True, "SHOP-20 is dropped.", [dict(self.row("SHOP-20"))], undo=self.back)
        good, board = json.dumps(self.board), self.board
        before = json.loads(good)
        next(t for t in before["tickets"] if t["key"] == "SHOP-20").update(stage="can-start", open=True)
        self.board = before
        self.apply(self.drop)
        self.board = board
        self.row("SHOP-20").update(updated="2099-01-01T00:00:00Z")      # a time alone is no change
        self.board, offline = None, self.board
        ok, message = fixes.undo(self.root, self.drop, self.change)
        self.assertEqual((ok, self.present()["applied"][0]["undo"]), (False, True))
        self.assertIn("could not be read", message)
        self.board = offline
        self.assertTrue(fixes.undo(self.root, self.drop, self.change)[0])
        self.board = before
        self.apply(self.drop)
        self.board = json.loads(good)
        self.row("SHOP-20").update(stage="in-progress", open=True)
        n = len(self.asked)
        ok, message = fixes.undo(self.root, self.drop, self.change)
        self.assertEqual((ok, message, len(self.asked)), (False, "SHOP-20 has changed since, so this can no longer be undone.", n))
        self.assertFalse(self.present()["applied"][0]["undo"])

    def test_linked_tickets_are_undone_in_any_order(self):
        row = {"SHOP-20": self.row("SHOP-20"), "SHOP-13": self.row("SHOP-13")}
        waits = {"key": "SHOP-20", "title": "Old", "open": True, "dropped": False}
        row["SHOP-13"]["waits_for"] = [waits]

        def boards():
            def change(project, op, args, check=None, since=None):
                why = check(self.board) if check else ""
                if why:
                    return answer(False, why)
                one, back = row[args["key"]], {"op": "move", "args": {"key": args["key"], "to": "ready"}}
                one.update(open=args["to"] == "ready", stage="can-start" if args["to"] == "ready" else args["to"])
                waits.update(open=row["SHOP-20"]["open"], dropped=row["SHOP-20"]["stage"] == "dropped")
                if row["SHOP-13"]["open"]:
                    row["SHOP-13"]["stage"] = "blocked" if waits["open"] else "can-start"
                return answer(True, "x", [json.loads(json.dumps(one))], undo=back)
            return mock.Mock(change=change, clock=lambda: NOW)
        first, second = ({"id": judge.fix_id("set_ticket_status", args), "kind": "set_ticket_status", "args": args, "matter": "", "reason": "r", "evidence": []}
                         for args in ({"key": "SHOP-20", "status": "dropped"}, {"key": "SHOP-13", "status": "merged"}))
        ids = [first["id"], second["id"]]
        undo = lambda ident: fixes.undo(self.root, ident, lambda op, args, check: boards().change(self.root, op, args, check))
        tick = mock.patch.object(fixes, "time", mock.Mock(monotonic=lambda: 1.0, time=time.time))      # both in one tick of the clock, as on Windows
        tick.start()
        self.addCleanup(tick.stop)
        for order in (ids, ids[::-1]):
            for one in row.values():
                one.update(open=True, stage="can-start")
            row["SHOP-13"].update(stage="blocked")
            waits.update(open=True, dropped=False, title="Old")
            old = {ids[1]: {"text": "", "undo": None, "left": None, "at": NOW - 60}}     # applied before, and proposed again since
            review.change(self.root, lambda e: (e["review"].update(fixes=[first, second]), e.update(based={}, done=old, failed={}, applying={})))
            self.assertTrue(fixes.apply(self.root, ids, self.found, NOW + 5, boards())[0])
            self.assertEqual(fixes.undone(self.root, ids, NOW + 5), ids[::-1])       # the last one goes back first
            waits["title"] = "New"
            self.assertEqual([undo(i)[0] for i in order], [True, True], order)
        review.change(self.root, lambda e: e.update(done={}))
        fixes.apply(self.root, [ids[1]], self.found, NOW + 5, boards())
        row["SHOP-13"]["waits_for"] = [waits, dict(waits, key="SHOP-99")]
        self.assertIn("has changed since", undo(ids[1])[1])

    def test_a_refusal_shows_its_sentence_and_the_fix_stays(self):
        self.reply = answer(False, "SHOP-20 is merged already, so it cannot be dropped.")
        ok, message = self.apply(self.drop)
        self.assertEqual((ok, message), (False, "Not applied: SHOP-20 is merged already, so it cannot be dropped."))
        self.assertEqual(self.fixes()[self.drop], ("failed", "SHOP-20 is merged already, so it cannot be dropped.", True))
        self.reply = dict(answer(False, "It is not known whether the change was made."), unsure=True)
        self.assertEqual(self.apply(self.drop), (False, "It is not known whether the change was made."))
        row = next(f for f in self.present(found=self.found)["fixes"] if f["id"] == self.drop)
        self.assertEqual((row["state"], row["note"], row["unsure"]), ("failed", "It is not known whether the change was made.", True))
        self.reply = answer(True, "Done.")
        self.assertTrue(self.apply(self.drop)[0])

    def refused(self, ident, part):
        ok, message = self.apply(ident)
        self.assertEqual((ok, self.asked), (False, []), message)
        self.assertIn(part, message)
        self.assertEqual(self.fixes()[ident][0], "failed")

    def test_a_ticket_that_changed_since_the_review_is_left_alone(self):
        good = json.dumps(self.board)
        for changed, part in ((dict(stage="in-progress"), "has begun"), (dict(claim={"machine": "x", "at": "", "mine": False}), "has begun"),
                              (dict(under_way=True), "has begun"), (dict(stage="merged", open=False), "merged already"),
                              (dict(stage="blocked"), "was can start and is blocked now"), (dict(key="SHOP-99"), "not in the ticket list")):
            self.board = json.loads(good)
            self.row("SHOP-20").update(changed)
            self.refused(self.drop, part)
        self.board = None
        self.refused(self.drop, "could not be read")
        self.board = json.loads(good)
        self.assertTrue(self.apply(self.drop)[0])

    def review_again(self):
        self.run_with(reply(matter(members="abc"), fixes=[fix("set_ticket_status", key="SHOP-20", status="dropped"),
                                                         fix("close_epic", key="SHOP-12")]))

    def test_a_refusal_says_what_to_do_and_goes_with_the_next_review(self):
        self.row("SHOP-20").update(stage="in-progress")
        self.refused(self.drop, "has begun since the review. Refresh reviews it again.")
        self.run_with(mock.Mock(side_effect=ValueError("x")), now=NOW + 100)
        self.assertEqual(self.fixes()[self.drop][0], "failed")      # no new review was stored
        self.review_again()
        self.assertEqual(self.fixes()[self.drop], ("", "", True))

    def test_what_a_session_said_stays_over_a_review(self):
        review.change(self.root, lambda e: e["failed"].update({self.rest[0]: "The run is live."}))
        self.run_with(reply(matter(members="abc"), fixes=ALL), now=NOW + 100)
        self.assertEqual(self.fixes()[self.rest[0]][:2], ("failed", "The run is live."))

    def test_the_text_and_begun_work_of_the_review(self):
        row = next(t for t in self.found["tickets"] if t["key"] == "SHOP-20")
        row.update(text_sha="a", claimed=True, status="in-progress")
        self.review_again()
        self.row("SHOP-20").update(stage="in-progress", text_sha="b")
        self.refused(self.drop, "text of SHOP-20 changed")
        self.row("SHOP-20").update(text_sha="a")
        self.assertTrue(self.apply(self.drop)[0])                   # it was begun at the review as well
        self.assertEqual(self.asked[0][1], {"key": "SHOP-20", "to": "dropped", "seen": "a"})

    def test_an_epic_that_changed_since_the_review_is_left_alone(self):
        good = json.dumps(self.board)
        more = lambda **changes: self.board["tickets"].append(dict(self.row("SHOP-13"), key="SHOP-70", number=70, **changes))
        outside = lambda: self.epic()["done_when"].append({"kind": "external", "key": "", "text": "Lee signs", "met": False})
        for state in (None, "met"):
            if state:
                next(e for e in self.found["epics"] if e["key"] == "SHOP-12")["goal_state"] = "met"
                self.review_again()
            for change, part in ((lambda: more(open=True, stage="can-start"), "open tickets: SHOP-70"), (more, "SHOP-70 is new"),
                                 (lambda: self.row("SHOP-12").update(open=False, stage="done"), "done already"),
                                 (lambda: self.epic().update(goal_state="invalid"), "goal"), (lambda: self.epic().update(goal_state="open"), "goal"),
                                 (outside, "goal" if not state else "Lee signs")):
                self.board = json.loads(good)
                if state:
                    self.epic()["goal_state"] = state
                change()
                self.refused(self.close, part)
        self.board = json.loads(good)
        self.assertTrue(self.apply(self.close)[0])

    def test_an_outside_line_the_owner_saw_does_not_hold_an_epic_back(self):
        next(e for e in self.found["epics"] if e["key"] == "SHOP-12").update(
            goal_state="met", next=["Done when, still open: external: Lee signs"])
        self.review_again()
        self.epic()["goal_state"] = "met"
        self.epic()["done_when"].append({"kind": "external", "key": "", "text": "Lee signs", "met": False})
        self.assertTrue(self.apply(self.close)[0])

    def test_the_rest_opens_one_session(self):
        ok, message = self.apply(self.drop, self.close, *self.rest)
        self.assertTrue(ok, message)
        self.assertEqual((len(self.opened), [a[0] for a in self.asked]), (1, ["move", "close_epic"]))
        self.assertIn("applies 3 fixes", message)
        body = json.loads(self.files()[0].read_text(encoding="utf-8"))
        self.assertEqual([f["kind"] for f in body["fixes"]], ["clear_run", "clear_run", "add_fact"])
        self.assertEqual({i: s[2] for i, s in self.fixes().items()}, {i: False for i in self.rest})

    def test_without_direct_a_close_goes_to_a_session(self):
        del self.found["apply"]["direct"]
        self.apply(self.close)
        self.assertEqual((len(self.opened), self.asked), (1, []))

    def test_a_review_on_older_facts_does_not_bring_it_back(self):
        self.apply(self.drop, now=NOW + 100)
        same = reply(matter(members="abc"), fixes=[fix("set_ticket_status", key="SHOP-20", status="dropped")])
        self.run_with(same, now=NOW + 60)
        self.assertEqual(self.fixes(), {})
        self.run_with(same, now=NOW + 200)
        self.assertEqual(list(self.fixes()), [self.drop])

    def test_a_change_counts_from_its_end(self):
        """A review that began while it was under way rests on the old facts."""
        def slow(op, args):
            clock[0] += 60
            return self.reply
        clock = [1000.0]
        with mock.patch.object(fixes.time, "monotonic", lambda: clock[0]):
            fixes.apply(self.root, [self.drop], self.found, NOW + 5, self.boards(slow))
        self.assertEqual(self.entry()["done"][self.drop]["at"], NOW + 65)

    def test_a_change_cut_off_by_the_end_of_the_server_is_open_again(self):
        def cut(*_):
            raise SystemExit
        with self.assertRaises(SystemExit):
            fixes.apply(self.root, [self.drop], self.found, NOW + 5, self.boards(cut))
        fixes.results(self.root, NOW + 600)
        self.assertEqual(self.fixes()[self.drop][0], "applying")
        fixes.results(self.root, NOW + 1000)
        self.assertEqual(self.fixes()[self.drop][0], "")


class RealBoardsTest(AtOnceTest):
    """The check and the queue together: what counts is the ticket when the change is sent."""

    def setUp(self):
        super().setUp()
        self.tickets, self.now, self.go = Provider(), 1000.0, threading.Event()
        self.tickets.board = self.board
        self.addCleanup(self.go.set)
        patch = mock.patch.object(card, "request", self.tickets)
        patch.start()
        self.addCleanup(patch.stop)
        self.real = Boards(lambda: None, lambda: self.now)
        self.tickets.on["move"] = lambda args: self.change("move", args)
        self.tickets.on["close_epic"] = lambda args: self.change("close_epic", args)

    def boards(self, change=None):
        if change:
            self.tickets.on["move"] = lambda args: change("move", args)
        self.tickets.board = self.board
        self.tickets.on["list"] = lambda _: answer(board=json.loads(json.dumps(self.board))) if self.board else (None, "broken")
        self.now += 1
        return self.real

    def until(self, ready):
        end = time.monotonic() + 20
        while not ready():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.005)

    def click(self, boards):
        out = []
        job = threading.Thread(target=lambda: out.append(fixes.apply(self.root, [self.drop], self.found, NOW + 5, boards)), daemon=True)
        job.start()
        return job, out

    def test_work_begun_since_the_last_list_is_seen(self):
        """Start it in a terminal, come back, click Apply."""
        boards = self.boards()
        boards.look(self.root)
        self.until(lambda: boards.last(self.root))
        self.now += 5
        self.row("SHOP-20").update(stage="in-progress")
        self.refused(self.drop, "has begun")
        self.row("SHOP-20").update(stage="can-start")
        self.assertTrue(self.apply(self.drop)[0])          # a second click is not refused for the list of the first

    def test_a_read_in_progress_is_waited_for(self):
        boards, old = self.boards(), json.loads(json.dumps(self.board))
        boards.look(self.root)
        self.until(lambda: boards.last(self.root))
        self.now += 90
        self.row("SHOP-20").update(stage="in-progress")
        begun = threading.Event()
        self.tickets.on["list"] = lambda _: (begun.set(), self.go.wait(20), answer(board=self.board))[2]
        boards.look(self.root)
        self.assertTrue(begun.wait(20))
        self.assertEqual(boards.last(self.root)["tickets"], old["tickets"])
        job, out = self.click(boards)
        self.until(lambda: self.fixes()[self.drop][0] == "applying" and boards.view(self.root, [])["changing"])
        self.assertFalse(out)
        self.go.set()
        job.join(20)
        self.assertEqual((out[0][0], self.asked), (False, []))
        self.assertIn("has begun", out[0][1])

    def test_a_list_read_before_the_click_does_not_count_even_if_it_comes_after(self):
        boards, begun = self.boards(), threading.Event()
        old = json.loads(json.dumps(self.board))
        self.tickets.on["list"] = lambda _: (begun.set(), self.go.wait(20), answer(board=old))[2]
        boards.look(self.root)
        self.assertTrue(begun.wait(20))
        self.now += 2
        self.row("SHOP-20").update(stage="in-progress")
        self.tickets.on["list"] = lambda _: answer(board=self.board)
        job, out = self.click(boards)
        self.until(lambda: boards.entries[self.root]["queue"])
        self.go.set()
        job.join(20)
        self.assertEqual((out[0][0], self.asked), (False, []))
        self.assertIn("has begun", out[0][1])

    def test_fixes_of_one_click_read_one_list_each(self):
        boards = self.boards()
        self.tickets.on["move"] = lambda args: (setattr(self, "now", self.now + 5), self.change("move", args))[1]
        ok, message = fixes.apply(self.root, [self.drop, self.close], self.found, NOW + 5, boards)
        self.assertTrue(ok, message)
        self.until(lambda: not boards.entries[self.root]["looking"])
        self.assertEqual(self.tickets.count("list"), 3)     # before each of them, and one after the last

    def test_a_list_that_cannot_be_read_is_waited_for_once(self):
        boards = self.boards()
        self.tickets.on["list"] = lambda _: (None, "timed out after 90 s")
        ok, message = fixes.apply(self.root, [self.drop, self.close], self.found, NOW + 5, boards)
        self.until(lambda: not boards.entries[self.root]["looking"])
        self.assertEqual((ok, self.asked, self.tickets.count("list")), (False, [], 2))     # before the first, and one after it
        self.assertEqual(message.count("could not be read"), 1)
        self.assertEqual({i: self.fixes()[i][0] for i in (self.drop, self.close)}, {self.drop: "failed", self.close: "failed"})

    def test_an_earlier_change_in_the_queue_counts(self):
        boards, begun = self.boards(), threading.Event()

        def accept(args):
            begun.set()
            self.go.wait(20)
            self.row("SHOP-20").update(text_sha="other", stage="to-decide")
            return answer(tickets=[dict(self.row("SHOP-20"))])
        self.tickets.on["edit"] = accept
        first = threading.Thread(target=boards.change, args=(self.root, "edit", {"key": "SHOP-20", "title": "x", "seen": "a"}), daemon=True)
        first.start()
        self.assertTrue(begun.wait(20))
        job, out = self.click(boards)
        self.until(lambda: len(boards.view(self.root, [])["changing"]) == 2 if boards.last(self.root) else len(boards.entries[self.root]["queue"]) == 2)
        self.go.set()
        job.join(20)
        self.assertEqual((out[0][0], self.asked), (False, []))
        self.assertIn("is to decide now", out[0][1])

    def test_without_a_connection_nothing_is_sent(self):
        boards = self.boards()
        boards.look(self.root)
        self.until(lambda: boards.last(self.root))
        self.now += 5
        self.tickets.on["list"] = lambda _: answer(False, "No network.", board=self.board)
        ok, message = fixes.apply(self.root, [self.drop], self.found, NOW + 5, boards)
        self.assertEqual((ok, self.asked), (False, []))
        self.assertIn("could not be read", message)

    def test_an_own_change_does_not_join_a_checked_one(self):
        boards, begun = self.boards(), threading.Event()
        self.row("SHOP-20").update(stage="in-progress")
        self.tickets.on["list"] = lambda _: (begun.set(), self.go.wait(20), answer(board=self.board))[2]
        job, out = self.click(boards)
        self.assertTrue(begun.wait(20))
        mine = []
        own = threading.Thread(target=lambda: mine.append(boards.change(self.root, "move", {"key": "SHOP-20", "to": "dropped"})), daemon=True)
        own.start()
        self.until(lambda: len(boards.entries[self.root]["queue"]) == 2)
        self.go.set()
        job.join(20)
        own.join(20)
        self.assertEqual((out[0][0], mine[0]["ok"], len(self.asked)), (False, True, 1))


class WriteTest(FixesCase):
    def test_the_text_waits_in_a_file(self):
        text = "Export fails\n\n\"$(rm)\" תוכנית"
        ok, message, command = fixes.write(self.root, self.found, text)
        self.assertTrue(ok, message)
        [file] = self.files()
        self.assertEqual(self.opened, ["/notion-dev:new --file .claude/notion-dev/align/" + file.name])
        self.assertIn(self.opened[0], command)
        self.assertEqual(file.read_bytes(), text.encode("utf-8"))
        self.assertFalse(fixes.write(self.root, self.found, text)[0])       # a second click
        self.assertEqual(len(self.opened), 1)

    def test_a_failed_terminal_leaves_the_file_for_the_command(self):
        self.open.side_effect = lambda *_: (False, "No terminal.")
        ok, _, command = fixes.write(self.root, self.found, "x")
        self.assertFalse(ok)
        self.assertIn(self.files()[0].name, command)

    def test_old_files_go(self):
        fixes.write(self.root, self.found, "x")
        [old] = self.files()
        os.utime(old, (1, 1))
        fixes.write(self.root, self.found, "y")
        self.assertNotIn(old, self.files())
        self.assertEqual(len(self.files()), 1)

    def test_no_command_no_file(self):
        for found in (dict(self.found, prompts={}), dict(self.found, apply=dict(self.found["apply"], dir="../out"))):
            self.assertFalse(fixes.write(self.root, found, "x")[0])
        self.assertEqual((self.files(), self.opened), ([], []))


class StartTest(FixesCase):
    def start(self, kind, target, found=None):
        return fixes.start(self.root, found or self.found, kind, target)

    def test_start_finish_and_talk(self):
        for kind, target in (("start", "SHOP-20"), ("finish", "SHOP-51"), ("talk", "")):
            ok, message, command = self.start(kind, target)
            self.assertTrue(ok, message)
            self.assertIn(self.opened[-1], command)
        self.assertEqual(self.opened, ["/notion-dev:work SHOP-20", "/notion-dev:work SHOP-51", "/notion-dev:status"])

    def test_start_refuses(self):
        for kind, target in (("start", "SHOP-999"), ("start", "SHOP-44"), ("start", "SHOP-13"), ("finish", "SHOP-31"),
                             ("finish", "SHOP-20"), ("erase", "SHOP-20")):
            self.assertFalse(self.start(kind, target)[0], (kind, target))
        for prompt in ("/x {key}; rm", None):
            found = dict(self.found, prompts=dict(self.found["prompts"], start=prompt))
            self.assertFalse(self.start("start", "SHOP-20", found)[0])
        self.assertEqual(self.opened, [])

    def test_a_run_that_stopped_since_the_facts_can_be_finished(self):
        self.assertTrue(fixes.start(self.root, self.found, "finish", "SHOP-20", None, {"SHOP-20"})[0])
        self.assertEqual(self.opened, ["/notion-dev:work SHOP-20"])

    def test_a_stopped_run_of_an_epic_goes_on(self):
        self.assertFalse(fixes.start(self.root, self.found, "start_all", "SHOP-40")[0])
        self.assertTrue(fixes.start(self.root, self.found, "start_all", "SHOP-40", stopped={"SHOP-40"})[0])
        self.assertEqual(self.opened, ["/notion-dev:work SHOP-40 --all"])
        found = dict(self.found, prompts={})
        self.assertEqual(fixes.start(self.root, found, "start_all", "SHOP-12", stopped={"SHOP-12"})[:2], (False, fixes.NO_COMMAND))

    def test_a_provider_that_wants_the_pull_request_gets_it(self):
        found = dict(self.found, prompts=dict(self.found["prompts"], finish="/other:finish {pr}"))
        self.start("finish", "SHOP-51", found)
        self.assertEqual(self.opened, ["/other:finish 216"])

    def test_the_board_is_newer_than_the_facts(self):
        board = json.loads(json.dumps(BOARD))
        board["start_next"] = [{"key": "SHOP-52", "reason": ""}]
        for kind, key, ok in (("start", "SHOP-52", True), ("start", "SHOP-20", False), ("improve", "SHOP-13", True),
                              ("improve", "SHOP-40", True), ("improve", "#15", True), ("improve", "SHOP-999", False), ("improve", "", False)):
            self.assertEqual(fixes.start(self.root, self.found, kind, key, board)[0], ok, (kind, key))
        self.assertEqual(self.opened, ["/notion-dev:work SHOP-52"] + ["/notion-dev:new " + k for k in ("SHOP-13", "SHOP-40", "#15")])

    def test_work_begun_on_this_computer_goes_on(self):
        board = json.loads(json.dumps(BOARD))
        row = next(t for t in board["tickets"] if t["key"] == "SHOP-13")
        for mine, accepted, ok in ((False, "yes", False), (True, "changed", False), (True, "yes", True)):
            row.update(under_way=True, accepted=accepted, problem="", claim={"mine": mine, "machine": "laptop", "at": ""})
            self.assertEqual(fixes.start(self.root, self.found, "start", "SHOP-13", board)[0], ok)
        self.assertEqual(self.opened, ["/notion-dev:work SHOP-13"])

    def test_a_refused_start_says_why(self):
        next(t for t in self.found["tickets"] if t["key"] == "SHOP-44")["blocked"] = "its text changed since you accepted it; in progress on this machine"
        self.assertIn("its text changed since you accepted it", self.start("start", "SHOP-44")[1])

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
