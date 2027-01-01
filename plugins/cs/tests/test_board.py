import copy
import importlib.util
import json
import shutil
import sys
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from cs_tool import board, card, issues, projects, store
from tests.base import ROOT
from tests.test_card import RepoCase, git

BASIC = json.loads((ROOT / "tests" / "fixtures" / "board-basic.json").read_text(encoding="utf-8"))
SYNCED = 1798707600.0       # the fixture's `synced`


def ticket(key, /, **changes):
    return dict(next(copy.deepcopy(t) for t in BASIC["tickets"] if t["key"] == key), **changes)


def answer(ok=True, message="", tickets=(), board=None, text=None, undo=None):
    return {"version": 1, "ok": ok, "message": message, "tickets": list(tickets), "board": board, "text": text, "undo": undo}


class Provider:
    """Stands in for `card.request`. `on[op](args)` gives the reply; `list` prints `board`."""

    def __init__(self):
        self.calls, self.board, self.on = [], copy.deepcopy(BASIC), {}

    def __call__(self, root, body, timeout):
        self.calls.append((body["op"], body["args"]))
        out = self.on.get(body["op"], lambda args: answer(board=copy.deepcopy(self.board)))(body["args"])
        return out if isinstance(out, tuple) else (out, None)

    def count(self, op):
        return sum(c[0] == op for c in self.calls)


class BoardCase(RepoCase):
    def setUp(self):
        super().setUp()
        self.root, self.now, self.provider_ = self.repo(), SYNCED, Provider()
        patch = mock.patch.object(card, "request", self.provider_)
        patch.start()
        self.addCleanup(patch.stop)
        self.boards = board.Boards(lambda: None, lambda: self.now)

    def settle(self):
        """Wait until no list is being read and no change is under way."""
        end = time.monotonic() + 20
        while time.monotonic() < end:
            with self.boards.lock:
                if not any(e["looking"] or e["queue"] for e in self.boards.entries.values()):
                    return
            time.sleep(0.005)
        self.fail("the board never came to rest")

    def look(self):
        self.boards.look(self.root)
        self.settle()
        return self.view()

    def view(self, matters=()):
        return self.boards.view(self.root, store.all_records()[0], matters)

    def row(self, key):
        return next(t for t in self.view()["tickets"] if t["key"] == key)

    def background(self, *change):
        out = []
        job = threading.Thread(target=lambda: out.append(self.boards.change(self.root, *change)), daemon=True)
        job.start()
        return job, out

    def until(self, ready):
        end = time.monotonic() + 20
        while not ready():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.005)


class ListTest(BoardCase):
    def test_a_project_without_the_command_has_no_board_and_no_error(self):
        self.provider_.on["list"] = lambda _: (None, None)
        self.assertIsNone(self.look())
        self.assertEqual((self.boards.warning(self.root), self.boards.hint(self.root)), ("", ""))     # it prints no facts either

    def test_the_list_is_asked_for_once_a_minute(self):
        self.assertIsNone(self.view())
        for _ in range(3):
            shown = self.look()
        self.assertEqual((self.provider_.calls, shown["age"], shown["offline"], shown["changing"]), ([("list", {})], 0, "", []))
        self.now += 60
        self.look()
        self.assertEqual(self.provider_.count("list"), 2)

    def test_a_look_while_one_runs_asks_for_nothing_more(self):
        go, begun = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        self.provider_.on["list"] = lambda _: (begun.set(), go.wait(20), (None, "timed out"))[2]
        self.boards.look(self.root)
        self.assertTrue(begun.wait(20))
        for _ in range(3):
            self.now += 61
            self.boards.look(self.root)
        go.set()
        self.settle()
        self.assertEqual(self.provider_.count("list"), 1)

    def test_another_shape_is_a_warning_and_the_last_list_stays(self):
        self.look()
        spoiled = copy.deepcopy(BASIC)
        spoiled["tickets"][3]["waits_for"] = None
        for out in (answer(board=spoiled), answer(), {"version": 2}, [], answer(board=dict(BASIC, version=1)), "x"):
            self.now += 60
            self.provider_.on["list"] = lambda _: out
            with mock.patch.object(issues, "record") as record:
                shown = self.look()
            self.assertEqual(len(shown["tickets"]), len(BASIC["tickets"]))
            self.assertIn("could not be read", self.boards.warning(self.root))
            self.assertTrue(shown["offline"])
            self.assertEqual(record.call_args.args[0], "tickets:invalid-reply")
        del self.provider_.on["list"]
        self.now += 60
        self.assertEqual((self.look()["offline"], self.boards.warning(self.root)), ("", ""))

    def test_unknown_keys_are_no_other_shape(self):
        self.provider_.board.update(began="x", change=True)
        self.provider_.board["tickets"][0]["more"] = 1
        self.assertEqual(self.look()["offline"], "")

    def test_offline_shows_the_last_list_with_its_age_and_the_reason(self):
        self.look()
        self.now += 3 * 3600 + 20
        self.provider_.on["list"] = lambda _: answer(False, "GitHub cannot be reached.")
        shown = self.look()
        self.assertEqual((shown["offline"], shown["age"], len(shown["tickets"])), ("GitHub cannot be reached.", 180, len(BASIC["tickets"])))
        self.assertEqual(self.boards.warning(self.root), "")

    def test_offline_from_the_start_shows_the_list_the_provider_kept(self):
        self.provider_.on["list"] = lambda _: answer(False, "No network.", board=copy.deepcopy(BASIC))
        self.now += 600
        shown = self.look()
        self.assertEqual((shown["offline"], shown["age"], len(shown["tickets"])), ("No network.", 10, len(BASIC["tickets"])))
        self.now += 60       # an older one never replaces it
        self.provider_.on["list"] = lambda _: answer(False, "No network.", board=dict(BASIC, synced="2026-12-30T09:00:00Z", tickets=[]))
        self.assertEqual(len(self.look()["tickets"]), len(BASIC["tickets"]))

    def test_a_saved_list_of_the_same_time_does_not_take_a_change_back(self):
        self.look()
        self.provider_.on["accept"] = lambda _: answer(tickets=[ticket("SHOP-52", stage="can-start", accepted="yes")])
        self.provider_.on["list"] = lambda _: answer(False, "No network.", board=copy.deepcopy(BASIC))
        self.boards.change(self.root, "accept", {"key": "SHOP-52", "seen": "x"})
        self.settle()
        self.assertEqual((self.row("SHOP-52")["group"], self.view()["offline"]), ("start-next", "No network."))

    def test_offline_without_any_list_says_why(self):
        self.provider_.on["list"] = lambda _: answer(False, "No network.")
        self.look()
        self.assertEqual((self.view()["offline"], self.view()["synced"], self.view()["tickets"]), ("No network.", "", []))


class ChangeTest(BoardCase):
    def setUp(self):
        super().setUp()
        self.go = threading.Event()
        self.addCleanup(self.go.set)
        self.dropped = answer(True, "SHOP-52 is dropped.", [ticket("SHOP-52", stage="dropped", open=False)],
                              undo={"op": "move", "args": {"key": "SHOP-52", "to": "to-decide"}})

        def move(args):
            self.go.wait(20)
            return dict(self.dropped, message="%s is %s." % (args["key"], args["to"]))
        self.provider_.on["move"] = move
        self.drop = ("move", {"key": "SHOP-52", "to": "dropped"})

    def test_two_equal_changes_at_once_reach_the_provider_once(self):
        first, one = self.background(*self.drop)
        self.until(lambda: self.provider_.count("move"))
        waits, wait_for = threading.Event(), self.boards.lock.wait_for

        def waiting(ready):
            waits.set()         # under the lock: nothing ends before the wait has begun
            return wait_for(ready)
        with mock.patch.object(self.boards.lock, "wait_for", waiting):
            second, two = self.background("move", {"to": "dropped", "key": "SHOP-52"})
            self.assertTrue(waits.wait(20))
        self.go.set()
        first.join(20)
        second.join(20)
        self.assertEqual((one, self.provider_.count("move")), (two, 1))
        self.assertTrue(one[0]["ok"])

    def queue(self, *changes):
        """Click all of these while the first is still under way. Return what reached the provider."""
        self.go.clear()
        self.provider_.calls.clear()
        self.provider_.on.update({op: self.provider_.on["move"] for op in ("hold", "close_epic", "block", "order")})
        clicks, change, jobs = [], self.boards.change, []
        lock_wait = self.boards.lock.wait_for
        with mock.patch.object(self.boards.lock, "wait_for", lambda ready: (clicks.append(1), lock_wait(ready))[1]):
            for n, (op, args) in enumerate(changes):
                jobs.append(self.background(op, dict({"to": "x"}, **args))[0])
                self.until(lambda: len(clicks) == n + 1)
        self.go.set()
        for job in jobs:
            job.join(20)
        self.settle()
        return [(op, args["key"]) for op, args in self.provider_.calls if op != "list"]

    def test_an_equal_change_is_joined_unless_something_between_touches_its_ticket(self):
        a, b = ("move", {"key": "SHOP-52"}), ("hold", {"key": "SHOP-52", "reason": "x"})
        other, both = ("hold", {"key": "SHOP-20", "reason": "x"}), ("block", {"key": "SHOP-20", "by": ["SHOP-52"]})
        epic, order = ("close_epic", {"key": "SHOP-40", "open_tickets": "drop"}), ("order", {"key": "SHOP-20", "after": "shop-52"})
        names = lambda *changes: [(op, args["key"]) for op, args in changes]
        self.assertEqual(self.queue(a, other, a), names(a, other))
        for between in (b, both, epic, order):
            self.assertEqual(self.queue(a, between, a), names(a, between, a))
        self.assertEqual(self.queue(a, b, other, a, a), names(a, b, other, a))

    def test_changes_run_one_after_another_in_order(self):
        self.look()
        running, most, order = [], [], []

        def hold(args):
            running.append(1)
            most.append(len(running))
            order.append(args["key"])
            time.sleep(0.02)
            running.pop()
            return answer(True, "x")
        self.provider_.on["hold"] = hold
        jobs = [self.background(*self.drop)[0]]
        for n in range(4):
            jobs.append(self.background("hold", {"key": "SHOP-%d" % n, "reason": "x"})[0])
            self.until(lambda: len(self.boards.entries[self.root]["queue"]) == n + 2)
        self.assertEqual([c["keys"] for c in self.view()["changing"]], [["SHOP-52"]] + [["SHOP-%d" % n] for n in range(4)])
        self.go.set()
        for job in jobs:
            job.join(20)
        self.assertEqual((max(most), order), (1, ["SHOP-%d" % n for n in range(4)]))
        self.assertEqual(self.view()["changing"], [])

    def test_a_change_shows_at_once_and_then_the_list_is_read_again(self):
        self.look()
        hold = threading.Event()
        self.addCleanup(hold.set)
        self.provider_.on["list"] = lambda _: hold.wait(20) and answer(board=dict(BASIC, tickets=[]))
        self.go.set()
        before = self.view()["ended"]
        reply = self.boards.change(self.root, *self.drop)
        self.assertEqual((reply["undo"], self.row("SHOP-52")["group"]), (self.dropped["undo"], "done"))
        self.assertEqual((reply["ended"], self.view()["ended"]), (before + 1, before + 1))      # so the page knows which list has it
        hold.set()
        self.settle()
        self.assertEqual((self.provider_.count("list"), self.view()["tickets"]), (2, []))

    def test_a_list_older_than_a_finished_change_never_replaces_it(self):
        self.look()
        self.now += 60
        begun, release, lists = threading.Event(), threading.Event(), []

        def listed(_):
            lists.append(1)
            if len(lists) == 1:
                begun.set()
                release.wait(20)
                return answer(board=copy.deepcopy(BASIC))       # read before the change
            return answer(board=dict(BASIC, tickets=self.dropped["tickets"]))
        self.provider_.on["list"] = listed
        self.boards.look(self.root)
        self.assertTrue(begun.wait(20))
        self.go.set()
        self.boards.change(self.root, *self.drop)
        seen = []
        take = self.boards._take
        with mock.patch.object(self.boards, "_take", lambda entry, *a: (take(entry, *a), seen.append(entry["board"]["tickets"][0]["stage"]))):
            release.set()
            self.settle()
        self.assertEqual((seen, len(lists)), (["dropped"], 2))

    def test_a_refusal_and_a_failure_are_replies(self):
        self.provider_.on["move"] = lambda _: answer(False, "SHOP-52 is merged already, so it cannot be dropped.")
        self.assertEqual(self.boards.change(self.root, *self.drop)["message"], "SHOP-52 is merged already, so it cannot be dropped.")
        self.provider_.on["move"] = lambda _: (None, "timed out after 300 s")
        reply = self.boards.change(self.root, *self.drop)
        self.assertFalse(reply["ok"])
        self.assertIn("not known", reply["message"])
        self.assertTrue(reply["unsure"])

        def broken(_):
            raise RuntimeError("x")
        self.provider_.on["move"] = broken
        reply = self.boards.change(self.root, *self.drop)
        self.assertEqual((reply["ok"], reply["unsure"]), (False, True))
        self.assertFalse(self.boards.change(self.root, *self.drop, lambda _: "No.")["unsure"])        # it was not sent
        self.provider_.on["move"] = lambda _: self.dropped
        self.assertTrue(self.boards.change(self.root, *self.drop)["ok"])        # the queue goes on

    def test_what_a_change_needs(self):
        ok = board.checked("move", {"key": "SHOP-52", "to": "dropped", "reason": None}, BASIC)
        self.assertEqual(ok, {"key": "SHOP-52", "to": "dropped"})
        board.checked("move", {"key": "SHOP-20", "to": "ready"}, BASIC)
        board.checked("move", {"key": "SHOP-12", "to": "ready"}, BASIC)
        board.checked("edit", {"key": "SHOP-52", "epic": "SHOP-40"}, BASIC)
        board.checked("create", {"title": "x", "once": "a1"}, None)
        for op, args in (("list", {}), ("rpc", {}), ("move", []), ("create", {"title": "x"}), ("accept", {"key": "SHOP-52"}),
                         ("edit", {"key": "SHOP-52", "body": "x"}), ("edit", {"key": "SHOP-52", "title": "x", "seen": None}),
                         ("move", {"key": "SHOP-52", "to": "ready"}), ("move", {"key": "#15", "to": "ready"})):
            with self.assertRaises(ValueError, msg=(op, args)):
                board.checked(op, args, BASIC)
        for known in (None, BASIC):
            with self.assertRaises(ValueError):
                board.checked("move", {"key": "SHOP-999", "to": "ready"}, known)
            board.checked("move", {"key": "SHOP-999", "to": "ready", "seen": "x"}, known)

    def test_text(self):
        text = {"title": "x", "body": "Hi", "seen": "a", "sections": {}, "comments": []}
        self.provider_.on["show"] = lambda args: answer(tickets=[ticket(args["key"])], text=text)
        self.assertEqual(self.boards.text(self.root, "SHOP-20")["text"], text)
        self.provider_.on["show"] = lambda args: answer(tickets=[ticket(args["key"])])
        self.assertIn("could not be read", self.boards.text(self.root, "SHOP-20")["message"])


class ViewTest(BoardCase):
    def test_other_work_is_every_matter_without_a_ticket(self):
        self.look()
        matter = lambda ident, key: {"id": ident, "title": ident, "key": key, "state": "s", "move": "you", "person": "",
                                     "next": {"text": "", "kind": "none", "target": ""}, "members": [], "evidence": []}
        given = [matter("m1", "SHOP-20"), matter("m2", "SHOP-40"), matter("m3", ""), matter("m4", "#193"), matter("m5", "#15"),
                 matter("m6", "SHOP-31"), matter("unsorted", "")]
        self.assertEqual([m["id"] for m in self.view(given)["other"]], ["m3", "m4"])
        self.assertEqual(set(self.view(given)["other"][0]), {"id", "title", "state", "move", "person", "next"})
        self.assertEqual([m["id"] for m in self.view(given[:3])["other"]], ["m3"])

    def matter(self, ident, key="", move="you", text="Ask Dana", members=()):
        return {"id": ident, "title": ident, "key": key, "state": "s", "move": move, "person": "",
                "next": {"text": text, "kind": "none", "target": ""}, "members": [{"id": m} for m in members], "evidence": []}

    def others(self, *given):
        return [m["id"] for m in self.view(given)["other"]]

    def test_work_goes_on_after_its_ticket_closed(self):
        rows = self.provider_.board["tickets"]
        rows += [ticket("SHOP-54", key="SHOP-70", number=70, stage="dropped"), ticket("SHOP-55", key="SHOP-71", number=71, stage="done", open=False)]
        self.look()
        closed = [self.matter(k, k) for k in ("SHOP-54", "SHOP-70", "SHOP-71")]
        self.assertEqual(self.others(*closed, self.matter("merged", "SHOP-31"), self.matter("open", "SHOP-55")), ["SHOP-54", "SHOP-70", "SHOP-71"])
        self.assertEqual(self.others(self.matter("put off", "SHOP-54", move="parked"), self.matter("nothing", "SHOP-54", text="")), ["put off"])

    def test_a_session_of_an_open_ticket_is_no_other_work(self):
        """Before the first review, each session is a matter of its own."""
        for sid, key in (("a", "SHOP-20"), ("b", "SHOP-54"), ("c", "UTF-8")):
            self.add(sid, cwd=self.root, refs=[key])
        self.look()
        alone = [self.matter("rec:" + sid, members=[sid]) for sid in "abc"]
        self.assertEqual(self.others(*alone, self.matter("m1", members=["a"])), ["rec:b", "rec:c", "m1"])

    def test_what_has_a_tickets_key_waits_for_the_first_list(self):
        self.provider_.on["list"] = lambda _: answer(False, "No network.")
        self.look()
        self.assertEqual(self.others(self.matter("m1", "SHOP-20"), self.matter("m2", "#193"), self.matter("m3")), ["m2", "m3"])

    def runs(self, **marks):
        folder = Path(self.root) / ".claude" / "notion-dev" / "runs"
        shutil.rmtree(folder, True)
        folder.mkdir(parents=True)
        for name, (state, age) in marks.items():
            (folder / (name.replace("_", "-") + ".json")).write_text(json.dumps({"state": state, "heartbeat": projects._iso(self.now - age)}), encoding="utf-8")
        self.now += 60
        self.look()
        return folder

    def test_a_run_shows_its_last_sign_of_life(self):
        folder = self.runs(SHOP_44=("running", 120), SHOP_20=("running", 7200), SHOP_51=("stopped", 5))
        (folder / "SHOP-13.json").write_text("{half", encoding="utf-8")
        self.assertEqual({t["key"]: t["seen"] for t in self.view()["tickets"] if t["seen"]}, {"SHOP-44": projects._iso(self.now - 180)})

    def test_a_run_that_stopped_after_the_merge_is_known_before_the_facts(self):
        found = {"generated": projects._iso(self.now - 600), "runs": []}
        finish = lambda: self.boards.finish(self.root, found)
        self.runs(SHOP_31=("stopped", 5), SHOP_44=("stopped", 5))
        self.assertEqual(finish(), {"SHOP-31"})             # SHOP-44 is not merged
        self.assertEqual(self.boards.finish(self.root, None), set())
        for age, state in ((900, "stopped"), (5, "running"), (5, "complete"), (5, "dismissed")):        # 900: the facts know it
            self.runs(SHOP_31=(state, age))
            self.assertEqual(finish(), set(), (age, state))
        self.runs(SHOP_31=("stopped", 5), coordinator_SHOP_40=("running", 5))      # the run of the epic goes on with it
        self.assertEqual(finish(), set())
        found["runs"] = [{"key": "SHOP-31", "pr_merged": True, "clearable": False, "live": False}]
        self.runs()
        self.assertEqual(finish(), {"SHOP-31"})
        self.runs(SHOP_31=("complete", 5))                  # recorded since
        self.assertEqual(finish(), set())

    def test_a_stopped_run_shows_with_its_cause(self):
        row = next(t for t in self.provider_.board["tickets"] if t["key"] == "SHOP-44")
        row.update(open=True, stage="in-progress", under_way=True, claim={"machine": "box", "at": "", "mine": True}, epic="SHOP-40")
        shown = lambda: {t["key"]: t["cause"] for t in self.view()["tickets"] if t["stopped"]}

        def mark(name, **more):
            folder = self.runs(**{name: ("stopped", 5)})
            path = folder / (name.replace("_", "-") + ".json")
            path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), **more)), encoding="utf-8")
            self.now += 60
            self.look()
        for cause, said in ((None, ""), (5, ""), (["x"], ""), ("The check\n\x1b[31m failed\u202e.", "The check [31m failed ."), ("x" * 900, "x" * 299 + "\u2026")):
            mark("SHOP_44", cause=cause)
            self.assertEqual(shown(), {"SHOP-44": said})
        self.assertEqual([t["key"] for t in self.boards.view(self.root, [], (), {"SHOP-44"})["tickets"] if t["stopped"]], [])
        self.runs(SHOP_44=("stopped", 5), coordinator_SHOP_40=("running", 5))       # the run of the epic goes on with it
        self.assertEqual(shown(), {})
        row["claim"]["mine"] = False        # it went on elsewhere
        mark("SHOP_44")
        self.assertEqual(shown(), {})

    def test_a_stopped_run_of_an_epic_shows_with_the_cause_of_its_state(self):
        shown = lambda: {e["key"]: e["cause"] for e in self.view()["epics"] if e["stopped"]}
        folder = self.runs()
        states = folder.parent / "coordinator"
        states.mkdir(exist_ok=True)
        outside = Path(self.root).parent / "outside.json"
        next(e for e in self.provider_.board["epics"] if e["key"] == "SHOP-40")["active"] = False
        for row in self.provider_.board["tickets"]:
            row["under_way"] = False
        for path, text, said in ((states / "a.json", json.dumps({"cause": "blocked: no key"}), "blocked: no key"), (states / "a.json", "[1]", ""), (states / "a.json", "{half", ""),
                                 (states / "none.json", None, ""), (outside, json.dumps({"cause": "secret"}), ""), (5, None, "")):
            if text is not None:
                path.write_text(text, encoding="utf-8")
            (folder / "coordinator-SHOP-40.json").write_text(json.dumps({"state": "stopped", "heartbeat": "", "state_path": path if path == 5 else str(path)}), encoding="utf-8")
            self.now += 60
            self.look()
            self.assertEqual((shown(), self.boards.stopped_epics(self.root)), ({"SHOP-40": said}, {"SHOP-40"}), (path, text))
            self.assertTrue(next(e for e in self.view()["epics"] if e["key"] == "SHOP-40")["active"])     # not in the fold of the others
        for row in self.provider_.board["tickets"]:
            row["open"] = row["open"] and row["epic"] != "SHOP-40"
        self.now += 60
        self.look()
        self.assertEqual(shown(), {})       # nothing is left to go on with

    def test_a_change_that_needs_the_ticket_as_it_was_left(self):
        self.look()
        left = dict(self.row("SHOP-20"))
        check, tickets = board.as_left(left), self.boards.last(self.root)
        self.assertEqual(check(tickets), "")
        row = next(t for t in tickets["tickets"] if t["key"] == "SHOP-20")
        row["updated"] = "2099-01-01T00:00:00Z"
        self.assertEqual(check(tickets), "")
        mine = dict(left, under_way=True, claim={"machine": "box", "at": "x", "mine": True})
        row.update(under_way=True, claim={"machine": "box", "at": "y", "mine": True})
        self.assertEqual(board.as_left(mine)(tickets), "")
        row["claim"] = {"machine": "laptop", "at": "x", "mine": False}       # the work went on elsewhere
        self.assertEqual(board.as_left(mine)(tickets), "SHOP-20 has changed since, so this can no longer be undone.")
        row.update(left, title="New")
        row.pop("under_way", None)
        self.assertEqual(check(tickets), "SHOP-20 has changed since, so this can no longer be undone.")
        self.assertIn("could not be read", check(None))
        self.assertIsNone(board.as_left(None))
        for bad in ({}, {"key": "SHOP-20"}, [1], "x", dict(left, waits_for=[1])):
            with self.assertRaises(ValueError):
                board.as_left(bad)

    def test_the_marks_are_read_as_notion_dev_reads_them(self):
        with mock.patch.object(sys, "path", [str(ROOT.parent / "notion-dev" / "scripts"), *sys.path]), \
                mock.patch.dict(sys.modules, {"card": None}):
            spec = importlib.util.spec_from_file_location("nd_card", ROOT.parent / "notion-dev" / "scripts" / "card.py")
            theirs = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(theirs)
        self.assertEqual(board.RUN_SECONDS, theirs.LIVE_MINUTES * 60)
        self.runs(SHOP_44=("running", 100), SHOP_20=("running", 7300), SHOP_31=("stopped", 5))
        now = datetime.fromtimestamp(self.now, timezone.utc)
        live = {i["ticket"] for i in theirs.inflight(self.root, now)["items"] if i["kind"] == "ticket-run" and not i["resume"]}
        self.assertEqual(live, {t["key"] for t in self.view()["tickets"] if t["seen"]})

    def test_sessions_of_a_ticket(self):
        other = self.repo("other")
        self.add("a", cwd=self.root, refs=["SHOP-20", "src/x.py"], updated=1.0)
        self.add("b", cwd=self.root, branch="ticket/SHOP-20-count-retries", updated=2.0)
        self.add("c", cwd=self.root, refs=["SHOP-201", "XSHOP-20"], state="done")
        self.add("d", cwd=other, refs=["SHOP-20"])
        self.look()
        self.assertEqual((self.row("SHOP-20")["sessions"], self.row("SHOP-13")["sessions"]), (["b", "a"], []))

    def test_a_stale_nudge_goes_when_a_session_is_newer(self):
        [nudge] = BASIC["nudges"]
        self.assertEqual((nudge["kind"], nudge["key"]), ("stale", "SHOP-44"))
        since = SYNCED - 5 * 86400 + 3600       # 2026-12-26T10:00Z
        self.provider_.board["nudges"].append({"kind": "epic-complete", "key": "SHOP-44", "text": "x", "since": ""})
        self.look()
        for updated, kinds in ((since - 60, ["stale", "epic-complete"]), (since + 60, ["epic-complete"])):
            self.add("a", cwd=self.root, refs=["SHOP-44"], updated=updated)
            self.assertEqual([n["kind"] for n in self.view()["nudges"]], kinds)

    def test_every_ticket_is_in_one_group(self):
        rows = self.provider_.board["tickets"]
        rows += [ticket("SHOP-20", key="SHOP-60", number=60, claim={"machine": "laptop", "at": "x", "mine": True}),
                 ticket("SHOP-20", key="SHOP-61", number=61, problem="2 issues have the number SHOP-61.")]
        self.assertEqual({t["key"] or "#%d" % t["number"]: t["group"] for t in self.look()["tickets"]}, {
            "SHOP-12": "", "SHOP-40": "", "SHOP-55": "", "SHOP-13": "blocked", "SHOP-20": "start-next", "SHOP-31": "merged",
            "SHOP-44": "in-progress", "SHOP-45": "blocked", "SHOP-51": "in-progress", "SHOP-52": "to-decide", "#15": "to-decide",
            "SHOP-53": "needs-detail", "SHOP-54": "done", "SHOP-60": "in-progress", "SHOP-61": "blocked"})

    def test_work_that_has_begun_is_in_progress_whatever_its_stage(self):
        claim = {"machine": "laptop", "at": "x", "mine": True}
        rows = [ticket("SHOP-52", key="SHOP-60", number=60, claim=claim), ticket("SHOP-45", key="SHOP-61", number=61, claim=claim),
                ticket("SHOP-20", key="SHOP-62", number=62, under_way=True), ticket("SHOP-20", key="SHOP-63", number=63, under_way=False),
                ticket("SHOP-31", key="SHOP-64", number=64, claim=claim)]
        self.provider_.board["tickets"] += rows
        self.provider_.board["start_next"] += [{"key": key, "reason": ""} for key in ("SHOP-62", "SHOP-63")]
        shown = self.look()
        self.assertEqual([t["group"] for t in shown["tickets"][-5:]], ["in-progress"] * 3 + ["start-next", "merged"])
        self.assertEqual([e["key"] for e in shown["start_next"]], ["SHOP-20", "SHOP-63"])

    def test_an_epic_with_begun_work_is_active(self):
        self.assertEqual([e["active"] for e in self.look()["epics"]], [False, True, False])
        self.provider_.board["tickets"].append(ticket("SHOP-20", key="SHOP-60", number=60, epic="SHOP-55", under_way=True))
        self.now += 60
        self.assertEqual([e["active"] for e in self.look()["epics"]], [False, True, True])

    def test_a_run_that_stopped_before_it_recorded_can_be_finished(self):
        self.look()
        shown = self.boards.view(self.root, [], (), {"SHOP-51"})
        self.assertEqual([t["key"] for t in shown["tickets"] if t["finish"]], ["SHOP-51"])

    def test_a_run_to_finish_is_never_among_the_done(self):
        key = next(t["key"] for t in self.look()["tickets"] if t["group"] == "done")
        matter = {"id": "m1", "title": "m1", "key": key, "state": "s", "move": "you", "person": "", "next": {"text": "Finish it", "target": "run:" + key}, "evidence": []}
        view = lambda *more: self.boards.view(self.root, [], [matter], *more)
        group = lambda shown: next(t["group"] for t in shown["tickets"] if t["key"] == key)
        before, shown = view(), view({key})
        self.assertEqual((group(before), len(before["other"])), ("done", 1))
        self.assertEqual((group(shown), shown["other"]), ("in-progress", []))

    def test_the_provider_says_what_is_under_way(self):
        rows = self.provider_.board["tickets"]
        rows += [ticket("SHOP-20", key="SHOP-60", number=60, under_way=True),
                 ticket("SHOP-20", key="SHOP-61", number=61, under_way=False, claim={"machine": "laptop", "at": "x", "mine": True})]
        self.provider_.board["start_next"].append({"key": "SHOP-61", "reason": ""})
        self.look()
        self.assertEqual((self.row("SHOP-60")["group"], self.row("SHOP-61")["group"]), ("in-progress", "start-next"))

    def test_an_epic_whose_goal_cannot_be_read_is_not_closable(self):
        self.provider_.board["epics"][0]["goal_state"] = "invalid"
        self.provider_.board["epics"][1]["goal_state"] = "unmet"
        self.assertEqual([(e["closable"], e["goal_state"]) for e in self.look()["epics"]], [(False, "invalid"), (True, "unmet"), (True, "")])

    def test_a_checked_change_reads_the_list_first(self):
        seen = []
        self.provider_.on["note"] = lambda _: answer(True, "Noted.")
        note = lambda: self.boards.change(self.root, "note", {"key": "SHOP-20", "text": "x"}, lambda b: seen.append(b and len(b["tickets"])) or "No.")
        self.assertEqual((note()["message"], seen, self.provider_.count("note")), ("No.", [len(BASIC["tickets"])], 0))
        for out in ((None, None), (None, "broken"), answer(False, "No network.")):
            self.boards = board.Boards(lambda: None, lambda: self.now)
            self.provider_.on["list"] = lambda _: out
            self.assertEqual((note()["message"], seen[-1]), ("No.", None))

    def test_an_accepted_ticket_can_start_before_the_next_list(self):
        self.look()
        self.provider_.on["accept"] = lambda _: answer(tickets=[ticket("SHOP-52", stage="can-start", accepted="yes")])
        self.provider_.on["list"] = lambda _: answer(False, "No network.")
        self.boards.change(self.root, "accept", {"key": "SHOP-52", "seen": "x"})
        self.assertEqual((self.row("SHOP-52")["group"], [e["key"] for e in self.view()["start_next"]]), ("start-next", ["SHOP-20", "SHOP-52"]))


class RequestTest(RepoCase):
    def tickets(self, root, body):
        script = self.tmp / "tickets.py"
        script.write_text("import json, sys\nraw = sys.stdin.buffer.read()\nasked = json.loads(raw)\n" + body, encoding="utf-8")
        self.provider(root)
        path = Path(root) / card.PROVIDER
        path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), tickets=[sys.executable, str(script), "rpc"])), encoding="utf-8")

    def test_the_request_goes_in_on_stdin_only(self):
        root = self.repo()
        self.tickets(root, "print(json.dumps([sys.argv[1:], asked]))")
        body = {"version": 1, "op": "note", "args": {"text": "שלום \"$(x)\"\n--flag" + "x" * 70000}}
        self.assertEqual(card.request(root, body, 30), ([["rpc"], body], None))

    def test_no_command_is_no_problem(self):
        root = self.repo()
        self.assertEqual(card.request(root, {}, 5), (None, None))
        self.provider(root)
        self.assertEqual(card.request(root, {}, 5), (None, None))

    def test_a_failure_is_recorded_without_its_text(self):
        root = self.repo()
        self.tickets(root, "sys.stderr.write('private words'); sys.exit(1)")
        with mock.patch.object(issues, "record") as record:
            reply, problem = card.request(root, {}, 30)
        self.assertIsNone(reply)
        self.assertIn("exit code 1", problem)
        self.assertEqual(record.call_args.args[0], "tickets:exit-code")
        self.assertNotIn("private", json.dumps(record.call_args.args))
        git("add", "-f", ".claude", cwd=root)
        self.assertIn("tracked", card.request(root, {}, 5)[1])


if __name__ == "__main__":
    unittest.main()
