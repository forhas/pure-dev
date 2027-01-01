"""ticket_store.py: every change and its rules, against fake_github and the real github.py."""
import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
sys.path.insert(0, str(ROOT / "scripts/tests"))
import fake_github  # noqa: E402
import github  # noqa: E402
import ticket_model as model  # noqa: E402
from ticket_store import Raced, Refused, Store  # noqa: E402

NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
BODY = "## Requirements\n\nA cart.\n\n## Acceptance criteria\n\n- [ ] It adds\n- [ ] It removes"
CLAIMS = "refs/notion-dev/claims/"


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "shop"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.configure()
        self.worlds, self.folder, self.alive = 0, Path(folder.name), None
        self.ticks, self.hooks, self.drop = 0, [], ""
        self.fresh()
        self.addCleanup(lambda: self.env.stop())
        self.real_run = subprocess.run
        for patch in (mock.patch.object(github.time, "sleep"), mock.patch.object(subprocess, "run", self.run_gh)):
            patch.start()
            self.addCleanup(patch.stop)

    def configure(self, **tickets):
        path = self.root / ".claude/notion-dev.config.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({
            "project": {"key": "SHOP"}, "knowledge": {"dir": "knowledge"},
            "tickets": dict({"repo": "dana/shop", "owner": "dana", "delivers": True}, **tickets)}), encoding="utf-8")

    def fresh(self):
        if self.worlds:
            self.env.stop()
        self.worlds += 1
        self.world = fake_github.World(self.folder / ("world%d.json" % self.worlds))
        self.env = mock.patch.dict(os.environ, self.world.env())
        self.env.start()

    def run_gh(self, command, **more):
        """The fake gh in this process, which is many times faster. `alive` = n: the connection is gone
        for good once the n-th write from now was made."""
        if command[1:2] != [str(Path(fake_github.__file__).resolve())]:
            return self.real_run(command, **more)
        method, path, _ = fake_github.parse_argv(command[2:])
        body = json.loads(more["input"] or "{}")
        writes = method != "GET" and (path != "graphql" or body["query"].startswith("mutation"))
        self.meet(False, writes, method, path)
        drop, self.drop = self.drop, ""     # "asked": this request never arrives; "reply": only its answer is lost
        if self.alive == 0 or drop == "asked":
            return subprocess.CompletedProcess(command, 1, "", "error connecting to api.github.com")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.world.edit() as state:
            before = len(state["writes"])
            fake_github.finish_imports(state)
            state["calls"].append(command[2:])
            code = fake_github.handle(state, command[2:], more["input"])
            wrote = len(state["writes"]) > before
        self.meet(True, writes, method, path)
        if drop:
            return subprocess.CompletedProcess(command, 1, "", "error connecting to api.github.com")
        if wrote and self.alive:
            self.alive -= 1
            if not self.alive:
                return subprocess.CompletedProcess(command, 1, "", "error connecting to api.github.com")
        return subprocess.CompletedProcess(command, code, out.getvalue(), err.getvalue())

    def meet(self, after, writes, method, path):
        for hook in [hook for hook in self.hooks if hook[0] == after]:
            if hook in self.hooks and hook[1](writes, method, path):
                self.hooks.remove(hook)     # first: what it does makes calls of its own
                return hook[2]()

    def around(self, match, act, after=False):
        """Do `act` once, just before or after the first call that `match(writes, method, path)` names."""
        self.hooks.append((after, match, act))

    def around_write(self, turn, act, after=False):
        left = [turn]

        def match(writes, method, path):
            left[0] -= writes
            return writes and not left[0]
        self.around(match, act, after)

    def clock(self):
        self.ticks += 1
        return NOW + timedelta(microseconds=self.ticks)

    def store(self, machine="desk"):
        store = Store(self.root, now=self.clock)
        store.me = dict(store.me, machine=machine)
        return store

    def add(self, key, body=BODY, accept=True, **more):
        number = self.world.add_issue("[SHOP-%d] Cart" % key if key else "Cart", body, **more)
        if accept:
            self.accept(number)
        return number

    def accept(self, number):
        issue = self.world.issue(number)
        self.world.add_comment(number, model.marker(
            "accept", model.fingerprint(issue["title"], issue["body"])) + "\nAccepted.", user="dana")

    def change(self, number, **fields):
        with self.world.edit() as state:
            state["issues"][str(number)].update(fields)

    def row(self, key):
        return next(t for t in self.store().load()["tickets"] if t["key"] == key)

    def stage(self, key):
        return self.row(key)["stage"]

    def claims(self):
        return [ref[len(CLAIMS):] for ref in self.world.load()["refs"] if ref.startswith(CLAIMS)]

    def refused(self, call, *parts):
        """Refused with a sentence holding every part, and before anything was written."""
        before = len(self.world.writes)
        with self.assertRaises(Refused) as caught:
            call()
        for part in parts:
            self.assertIn(part, str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))
        self.assertEqual(self.world.writes[before:], [])
        return caught.exception

    def bodies(self, number, kind):
        return [c["body"] for c in self.world.issue(number)["comments"] if model.marked(c["body"])[0] == kind]

    def undo(self, result):
        return getattr(self.store(), result.undo["op"])(**result.undo["args"])

    def snapshot(self):
        """Everything but times and random ids."""
        state = self.world.load()
        plain = lambda text: re.sub(r"(notion-dev:(?:create|claim)) \S+", r"\1 ID", text)
        return {"issues": [dict({name: issue[name] for name in (
                    "number", "title", "state", "reason", "labels", "milestone", "parent", "sub_issues", "blocked_by")},
                    body=plain(issue["body"]), comments=[plain(c["body"]) for c in issue["comments"]])
                    for issue in state["issues"].values()],
                "claims": self.claims(), "milestones": [m["title"] for m in state["milestones"].values()]}


def seed(test):
    """SHOP-40 is an epic with 1, 2 and 3; 4 is undecided, 5 in progress here, 6 merged, 7 on hold."""
    test.add(40, labels=["epic"])
    for key in (1, 2, 3):
        test.add(key, parent=1, labels=["type: feature"])
    test.add(4, accept=False)
    test.add(5)
    test.store().claim("SHOP-5", "r5")
    test.add(6, state="closed")
    test.add(7, BODY + "\n\n## On hold\n\nDana is away", labels=["on hold"])
    test.add(0, accept=False)       # issue 9, without a key
    test.change(3, blocked_by=[2])


OPERATIONS = {
    "create": lambda s: s.create("Pay", "feature", BODY, epic="SHOP-40", waits_for=["SHOP-1", "SHOP-2"], once="op:1"),
    "create undecided": lambda s: s.create("Pay", "bug", BODY, epic="SHOP-40", to_decide=True, once="op:1"),
    "edit": lambda s: s.edit("SHOP-1", title="Basket", type="bug", epic="none", body=BODY + "\n\nMore."),
    "accept": lambda s: s.accept("SHOP-4", epic="SHOP-40"),
    "accept without a key": lambda s: s.accept("#9", epic="SHOP-40"),
    "to-decide": lambda s: s.move("SHOP-5", "to-decide"),
    "ready": lambda s: s.move("SHOP-5", "ready"),
    "ready, reopened": lambda s: s.move("SHOP-6", "ready"),
    "in-progress": lambda s: s.move("SHOP-1", "in-progress"),
    "merged": lambda s: s.move("SHOP-5", "merged"),
    "dropped": lambda s: s.move("SHOP-5", "dropped", reason="SHOP-1 asks the same"),
    "close-epic, keep": lambda s: s.close_epic("SHOP-40", "keep"),
    "close-epic, drop": lambda s: s.close_epic("SHOP-40", "drop"),
    "hold": lambda s: s.hold("SHOP-1", "Dana is away"),
    "resume": lambda s: s.resume("SHOP-7"),
    "block": lambda s: s.block("SHOP-3", ["SHOP-1", "SHOP-4"]),
    "unblock": lambda s: s.unblock("SHOP-2", ["SHOP-1"]),
    "order": lambda s: s.order("SHOP-3", before="SHOP-1"),
    "pin": lambda s: s.order("SHOP-3", pin=True),
    "note": lambda s: s.note("SHOP-1", "Dana called"),
    "deliver": lambda s: s.deliver(["SHOP-6"], "1.4", note="By mail"),
    "comment": lambda s: s.comment("SHOP-1", "resolution", "op:2", "Done."),
    "tick": lambda s: s.tick("SHOP-1", {"It adds": "met", "It removes": "unverified"}),
    "claim": lambda s: s.claim("SHOP-1", "r1"),
    "release": lambda s: s.release("SHOP-5"),
}


class FreshTests(Base):
    def test_one_ticket_in_one_call(self):
        self.add(1)
        number = self.add(2, BODY + "\n\n## On hold\n\nDana is away", labels=["on hold", "in progress"])
        store = self.store()
        store.load()
        saved, self.world.calls = store.path.read_bytes(), []
        ticket = store.fresh(number)
        self.assertEqual(len(self.world.calls), 1)
        self.assertEqual((ticket["key"], ticket["accepted"], ticket["open"], ticket["on_hold"]), ("SHOP-2", "yes", True, True))
        self.assertEqual(store.path.read_bytes(), saved)    # one ticket is no board
        self.assertEqual(len(store.load()["tickets"]), 2)

    def test_further_comments_only_until_the_acceptance(self):
        number = self.add(1, accept=False)
        self.world.page_size = 2
        for _ in range(3):
            self.world.add_comment(number, "Busy.", user="lee")
        self.accept(number)
        for _ in range(4):
            self.world.add_comment(number, "Busy.", user="lee")
        self.world.calls = []
        self.assertEqual(self.store().fresh(number)["accepted"], "yes")
        self.assertEqual(len(self.world.calls), 2)

    def test_on_hold_by_label_or_by_text(self):
        for body, labels, held in ((BODY, [], False), (BODY, ["On Hold"], True), (BODY + "\n\n## On hold\n\nWait", [], True)):
            with self.subTest(labels=labels):
                self.assertIs(self.store().fresh(self.add(1, body, labels=labels))["on_hold"], held)

    def test_refused_and_unavailable_are_plain(self):
        self.refused(lambda: self.store().fresh(99), "GitHub refused this")
        self.world.signed_out = True
        with self.assertRaises(github.Unavailable):
            self.store().fresh(99)


class RepeatTest(Base):
    def start(self):
        self.alive, self.hooks = None, []
        self.fresh()
        seed(self)

    def test_repeating_and_losing_any_reply(self):
        for name, act in OPERATIONS.items():
            self.start()
            at = len(self.world.writes)
            first = act(self.store())
            self.assertTrue(first.ok and first.message and first.tickets, name)
            self.assertNotIn("\n", first.message)
            wanted, writes = self.snapshot(), len(self.world.writes) - at
            self.assertTrue(writes, name)
            again = act(self.store())
            self.assertEqual((self.snapshot(), len(self.world.writes) - at), (wanted, writes), name)
            self.assertIsNone(again.undo, name)
            for turn in range(1, writes + 1):
                with self.subTest(name, reply_lost=turn):
                    self.start()
                    self.world.lose_reply = turn
                    got = act(self.store())
                    self.assertEqual((self.snapshot(), got.undo is None), (wanted, first.undo is None))
                    act(self.store())
                    self.assertEqual(self.snapshot(), wanted)
                with self.subTest(name, stopped_after=turn):
                    self.start()
                    self.alive = turn
                    with self.assertRaises(github.Unavailable) as caught:
                        act(self.store())
                    self.assertIn("again", str(caught.exception))
                    self.alive = None
                    act(self.store())
                    self.assertEqual(self.snapshot(), wanted)

    def test_the_same_change_from_two_windows(self):
        for name, act in OPERATIONS.items():
            if name.startswith("create"):
                continue        # each window names its own request
            self.start()
            at = len(self.world.writes)
            act(self.store())
            wanted, writes = self.snapshot(), len(self.world.writes) - at
            for turn in range(1, writes + 1):
                for after in (False, True):
                    with self.subTest(name, turn=turn, after=after):
                        self.start()
                        self.around_write(turn, lambda: act(self.store()), after)
                        self.assertTrue(act(self.store()).ok)
                        self.assertEqual(self.hooks, [])
                        self.assertEqual(self.snapshot(), wanted)

    def test_create_finds_its_issue_without_a_given_id(self):
        for turn in range(1, 5):
            with self.subTest(turn=turn):
                self.start()
                self.world.lose_reply = turn
                self.store().create("Pay", "feature", BODY, epic="SHOP-40", waits_for=["SHOP-1"])
                made = [i for i in self.world.load()["issues"].values() if i["title"].endswith("Pay")]
                self.assertEqual([(i["title"], i["parent"], i["blocked_by"], len(i["comments"])) for i in made],
                                 [("[SHOP-41] Pay", 1, [2], 1)])

    def order(self, board=None):
        return (board or self.store().load())["epics"][0]["order"]

    def test_undo_restores_the_former_stage(self):
        for name in ("edit", "accept", "to-decide", "ready", "ready, reopened", "in-progress", "merged", "dropped",
                     "hold", "resume", "block", "unblock", "order", "pin"):
            with self.subTest(name):
                self.start()
                act = {"accept": lambda s: s.accept("SHOP-4"),
                       "to-decide": lambda s: s.move("SHOP-1", "to-decide")}.get(name, OPERATIONS[name])
                facts = lambda board: [[t[name] for name in (
                    "key", "stage", "title", "type", "epic", "text_sha", "pinned", "hold", "accepted")]
                    + sorted(b["key"] for b in t["waits_for"]) for t in board["tickets"]]
                before = self.store().load()
                result = act(self.store())
                self.assertNotEqual(facts(self.store().load()) + self.order(), facts(before) + self.order(before))
                self.undo(result)
                after = self.store().load()
                self.assertEqual(facts(after), facts(before))
                if name == "order":
                    self.assertEqual(after["epics"][0]["order"], before["epics"][0]["order"])

    def test_no_connection(self):
        self.start()
        self.alive = 0
        with self.assertRaises(github.Unavailable) as caught:
            self.store().hold("SHOP-1", "x")
        self.assertNotIn("again", str(caught.exception))      # nothing was sent, so nothing is half made

    def test_create_without_an_id_does_not_say_run_it_again(self):
        make = lambda: self.store().create("Pay", "feature", BODY)
        for turn, part in ((1, "tickets list"), (2, "tickets show SHOP-41")):
            self.start()
            self.alive = turn
            with self.assertRaises(github.Unavailable) as caught:
                make()
            self.assertIn(part, str(caught.exception))
            self.assertIn("SHOP-41", str(caught.exception))
            self.assertNotIn("nothing is done twice", str(caught.exception))

    def lagging(self, number, times, alone=True):
        """GitHub's next `times` answers leave this issue out; asked for by number it is there if `alone`."""
        real, left = fake_github.graphql, [times]

        def late(world, query, variables):
            if left[0] and re.match(r"\s*query (Tickets|Look)\b", query) and str(number) in world["issues"]:
                left[0] -= 1
                hidden = dict(world, issues={n: i for n, i in world["issues"].items() if n != str(number)})
                if "Look" not in query or not alone:
                    return real(hidden, query, variables)
            return real(world, query, variables)
        return mock.patch.object(fake_github, "graphql", late)

    def pays(self):
        return [i["title"] for i in self.world.load()["issues"].values() if i["title"].endswith("Pay")]

    def test_one_create_makes_one_issue_when_reads_lag(self):
        make = lambda **more: self.store().create("Pay", "feature", BODY, epic="SHOP-40", **more)
        for more in ({}, {"once": "op:1"}):
            self.start()
            self.world.lose_reply = 2       # of joining the epic
            with self.lagging(10, 1):
                self.assertEqual(make(**more).tickets[0]["stage"], "can-start")
            self.assertEqual(self.pays(), ["[SHOP-41] Pay"])
            self.start()
            with self.lagging(10, 99, alone=False), self.assertRaises(Refused) as caught:
                make(**more)
            self.assertIn("run it again" if more else "tickets show SHOP-41", str(caught.exception))
            self.assertNotIn("tickets show" if more else "run it again", str(caught.exception))
            self.assertEqual(self.pays(), ["[SHOP-41] Pay"])
            self.start()
            self.world.lose_reply = 1       # of the issue itself, so its number is not known
            with self.lagging(10, 99), self.assertRaises(github.Unavailable) as caught:
                make(**more)
            self.assertIn("run it again" if more else "tickets list", str(caught.exception))
            self.assertEqual(self.pays(), ["[SHOP-41] Pay"])

    def test_a_list_that_lags_after_a_create(self):
        """Another change was saved meanwhile, so all is read again, and the new issue is not in it yet."""
        self.start()
        self.around_write(1, lambda: self.store().note("SHOP-1", "Hello"), after=True)
        looks = lambda writes, method, path: writes and path.endswith("/comments")
        with contextlib.ExitStack() as late:
            self.around(looks, lambda: late.enter_context(self.lagging(10, 99)), after=True)
            got = self.store().create("Pay", "feature", BODY)
        self.assertEqual(got.tickets[0]["key"], "SHOP-41")

    def test_a_create_refused_after_the_issue_was_made_says_so(self):
        self.start()
        raced = Raced("The text is being changed by somebody else")
        with mock.patch.object(Store, "_settle", side_effect=raced), self.assertRaises(Refused) as caught:
            self.store().create("Pay", "feature", BODY)
        self.assertIn("somebody else", str(caught.exception))
        self.assertIn("tickets show SHOP-41", str(caught.exception))
        self.assertNotIn("run it again", str(caught.exception).lower())
        self.start()
        for _ in range(2):
            self.around(lambda writes, method, path: writes and path.endswith("/blocked_by"),
                        lambda: self.world.refuse(422, "too many"))
        with self.assertRaises(Refused) as caught:
            self.store().create("Pay", "feature", BODY, waits_for="SHOP-1")
        self.assertIn("too many", str(caught.exception))
        self.assertIn("tickets show SHOP-41", str(caught.exception))
        self.start()
        with mock.patch.object(model, "next_key", lambda tickets, key: "SHOP-1"), self.assertRaises(Refused) as caught:
            self.store().create("Pay", "feature", BODY)
        self.assertIn("same moment", str(caught.exception))
        self.assertIn("tickets show", str(caught.exception))
        self.assertNotIn("run it again", str(caught.exception))

    def test_the_reply_is_what_the_next_list_shows(self):
        """Every field: the window goes on with the reply, and compares it with the list."""
        for name, act in sorted(OPERATIONS.items()):
            with self.subTest(name):
                self.start()
                rows = act(self.store()).tickets
                listed = {row["number"]: row for row in self.store().load()["tickets"]}
                self.assertEqual(rows, [listed[row["number"]] for row in rows])

    def test_calls_per_change(self):
        for name, wanted in (("create", 7), ("edit", 10), ("accept", 5), ("hold", 6), ("note", 4), ("pin", 4),
                             ("tick", 5), ("claim", 9)):
            self.start()
            with self.world.edit() as state:        # nobody else is at work
                state["refs"].pop(CLAIMS + "SHOP-5")
                state["issues"]["6"]["labels"] = []
            act = OPERATIONS[name] if name != "create" else (
                lambda s: s.create("Pay", "feature", BODY, epic="SHOP-40"))
            before = len(self.world.calls)
            act(self.store())
            self.assertEqual(len(self.world.calls) - before, wanted, name)


class CreateTest(Base):
    def test_create(self):
        self.add(3)
        self.add(8, state="closed", reason="not_planned")
        epic = self.add(5, labels=["epic"])
        got = self.store().create("  Pay\nby card ", "Feature", BODY, epic="shop-5", waits_for="SHOP-3")
        self.assertEqual(got.tickets[0]["key"], "SHOP-9")
        self.assertEqual((got.tickets[0]["title"], got.tickets[0]["type"], got.tickets[0]["epic"]),
                         ("Pay by card", "feature", "SHOP-5"))
        self.assertEqual((got.tickets[0]["stage"], got.tickets[0]["accepted"]), ("blocked", "yes"))
        self.assertIn("waits for SHOP-3", got.message)
        self.assertEqual(got.undo, {"op": "move", "args": {"key": "SHOP-9", "to": "dropped"}})
        self.assertEqual(self.world.issue(epic)["sub_issues"], [got.tickets[0]["number"]])

    def test_an_epic(self):
        got = self.store().create("Export", "epic", "## Goal\n\nShip it.").tickets[0]
        self.assertEqual((got["key"], got["is_epic"], got["stage"], got["type"]), ("SHOP-1", True, "open", ""))

    def test_who_accepts(self):
        self.assertEqual(self.store().create("A", "bug", BODY, to_decide=True).tickets[0]["stage"], "to-decide")
        self.world.viewer = "mila"
        got = self.store().create("B", "bug", BODY)
        self.assertEqual(got.tickets[0]["stage"], "to-decide")
        for part in ("To decide", "dana", "mila"):
            self.assertIn(part, got.message)
        self.world.viewer = "Dana"      # logins compare without case
        self.assertEqual(self.store().create("C", "bug", BODY).tickets[0]["stage"], "can-start")

    def race(self, title, before):
        """Another machine creates an issue at the moment our issue is being created."""
        real, done = fake_github.make_issue, []

        def make(world, name, *rest):
            if not done and name.endswith("Pay"):
                done.append(1)
                if before:
                    real(world, title, BODY, "mila")
                    return real(world, name, *rest)
                made = real(world, name, *rest)
                real(world, title, BODY, "mila")
                return made
            return real(world, name, *rest)
        return mock.patch.object(fake_github, "make_issue", make)

    def test_a_race_for_a_key(self):
        with self.race("[SHOP-1] Theirs", before=True):
            got = self.store().create("Pay", "bug", BODY).tickets[0]
        self.assertEqual((got["key"], got["number"], got["stage"]), ("SHOP-2", 2, "can-start"))
        self.assertEqual(self.world.issue(1)["title"], "[SHOP-1] Theirs")
        self.fresh()
        self.alive = 3      # the issue, its new key, the acceptance
        with self.race("[SHOP-1] Theirs", before=True), self.assertRaises(github.Unavailable) as caught:
            self.store().create("Pay", "bug", BODY)
        self.alive = None
        self.assertIn("tickets show SHOP-2", str(caught.exception))
        self.fresh()
        with self.race("[SHOP-1] Theirs", before=False):    # the higher number moves: that is theirs
            self.store().create("Pay", "bug", BODY)
        self.assertEqual(self.world.issue(1)["title"], "[SHOP-1] Pay")

    def test_too_long(self):
        self.refused(lambda: self.store().create("A", "bug", "x" * 65536), "65,536")
        self.add(1)
        self.refused(lambda: self.store().edit("SHOP-1", body="x" * 65537), "65,536")
        self.refused(lambda: self.store().note("SHOP-1", "x" * 65536), "65,536")

    def test_refusals(self):
        self.add(1)
        self.add(2, labels=["epic"], state="closed")
        create = lambda **more: lambda: self.store().create(**dict({"title": "A", "type": "bug", "body": BODY}, **more))
        self.refused(create(title=" \n"), "title")
        self.refused(create(title="[SHOP-7] A"), "number")
        self.refused(create(type="story"), "story", "feature")
        self.refused(create(epic="SHOP-1"), "SHOP-1 is not an epic")
        self.refused(create(epic="SHOP-2"), "SHOP-2", "done")
        self.refused(create(waits_for=["SHOP-9"]), "SHOP-9")
        self.refused(create(type="epic", epic="SHOP-2"), "epic")
        self.refused(create(body=BODY + "\n## On hold\n\nWait"), "On hold")
        self.refused(create(once="not an id"), "not an id")

    def test_a_repeat_accepts_only_the_text_it_was_given(self):
        self.store().create("Pay", "bug", BODY, to_decide=True, once="op:1")
        self.change(1, body=self.world.issue(1)["body"].replace("A cart", "Two carts"))
        got = self.store().create("Pay", "bug", BODY, once="op:1")
        self.assertEqual(got.tickets[0]["stage"], "to-decide")
        self.assertIn("changed", got.message)

    def test_a_repeat_does_not_accept_what_the_owner_withdrew(self):
        make = lambda: self.store().create("Pay", "bug", BODY, once="op:1")
        make()
        self.store().move("SHOP-1", "to-decide")
        self.assertEqual(self.row("SHOP-1")["accepted"], "no")
        self.assertEqual(make().tickets[0]["stage"], "to-decide")
        self.assertEqual(self.store().move("SHOP-1", "ready").tickets[0]["stage"], "can-start")
        self.assertEqual(len(self.bodies(1, "accept")), 1)

    def test_what_create_has_to_say_survives_a_lost_read_back(self):
        """The acceptance is written, the read after it fails, and the next pass finds a finished ticket."""
        unread = "## Goal\n\nPay.\n\nDone when:\n- all is well\n"
        for more, words in (({"waits_for": ["SHOP-77"], "leave_gone": True}, "wait for SHOP-77, which was not there any more"),
                            ({"type": "epic", "body": unread}, "cannot be read: ")):
            given = dict({"title": "Pay", "type": "bug", "body": BODY, "once": "op:1"}, **more)
            for lost in (False, True):
                with self.subTest(words, lost=lost):
                    self.fresh()
                    if lost:
                        self.around(lambda writes, method, path: writes and path.endswith("/comments"),
                                    lambda: self.around(lambda writes, method, path: path == "graphql",
                                                        lambda: self.world.refuse(502, "bad gateway", times=3)), after=True)
                    with mock.patch.object(github.time, "sleep"):
                        got = self.store().create(**given)
                    self.assertEqual(self.hooks, [])
                    self.assertIn(words, got.message)
                    self.assertEqual(got.tickets[0]["accepted"], "yes")

    def test_create_looks_again_for_the_acceptance_it_just_wrote(self):
        hidden = []

        def hide():
            with self.world.edit() as world:
                hidden.extend(world["issues"]["1"]["comments"])
                world["issues"]["1"]["comments"] = []
            self.around(lambda writes, method, path: path == "graphql", show, after=True)

        def show():
            with self.world.edit() as world:
                world["issues"]["1"]["comments"] = hidden
        self.around(lambda writes, method, path: writes and path.endswith("/comments"), hide, after=True)
        got = self.store().create("Pay", "bug", BODY)
        self.assertEqual((len(hidden), got.tickets[0]["accepted"], got.message), (1, "yes", "SHOP-1 can start."))

    def test_a_repeat_leaves_a_finished_ticket_alone(self):
        self.add(40, labels=["epic"])
        make = lambda: self.store().create("Pay", "bug", BODY, epic="SHOP-40", once="op:1")
        make()
        self.store().edit("SHOP-41", epic="none")
        self.assertEqual(make().tickets[0]["epic"], "")


class AcceptTest(Base):
    def test_an_issue_without_a_key(self):
        self.add(12)
        number = self.add(0, accept=False, user="mila")
        got = self.store().accept("#%d" % number).tickets[0]
        self.assertEqual((got["key"], got["title"], got["stage"]), ("SHOP-13", "Cart", "can-start"))
        self.assertEqual(self.world.issue(number)["title"], "[SHOP-13] Cart")

    def test_a_key_given_to_an_old_issue_races_with_a_new_one(self):
        for moves in (True, False):         # whether the creator of the new issue still looks
            with self.subTest(moves=moves):
                self.fresh()
                old, store = self.add(0, accept=False), self.store()
                real, new = store.github.rest, []

                def rest(method, path, body=None):
                    if method == "PATCH" and not new:
                        new.append(self.world.add_issue("[SHOP-1] New", BODY, user="mila"))
                    return real(method, path, body)
                store.github.rest = rest
                with mock.patch.object(github.time, "sleep", side_effect=lambda seconds: moves and self.change(
                        new[0], title="[SHOP-2] New")) as sleep:
                    got = store.accept("#%d" % old).tickets[0]
                self.assertEqual(sleep.call_count, 1)
                self.assertEqual((got["key"], got["problem"], got["accepted"]),
                                 ("SHOP-1" if moves else "SHOP-2", "", "yes"))

    def test_only_the_owner(self):
        self.add(1, accept=False)
        self.world.viewer = "mila"
        self.refused(lambda: self.store().accept("SHOP-1"), "dana", "mila")
        self.refused(lambda: self.store().move("SHOP-1", "ready"), "dana", "mila")

    def test_changed_text_is_accepted_in_the_same_comment(self):
        number = self.add(1)
        self.change(number, title="[SHOP-1] Basket")
        self.assertEqual(self.row("SHOP-1")["accepted"], "changed")
        self.assertEqual(self.store().accept("SHOP-1").tickets[0]["accepted"], "yes")
        self.assertEqual(len(self.bodies(number, "accept")), 1)

    def test_text_the_owner_did_not_see(self):
        number = self.add(1, accept=False)
        seen = self.row("SHOP-1")["text_sha"]
        self.store().tick("SHOP-1", {"It adds": "met"})     # is no change of the text
        self.change(number, body=BODY + "\n\nTheirs.")
        for call in (lambda: self.store().accept("SHOP-1", seen=seen),
                     lambda: self.store().move("SHOP-1", "ready", seen=seen)):
            self.assertIn("Theirs", self.refused(call, "SHOP-1", "changed").text["body"])
        self.store().accept("SHOP-1", seen=self.row("SHOP-1")["text_sha"])
        keyless = self.add(0, accept=False)
        seen = next(t for t in self.store().load()["tickets"] if t["number"] == keyless)["text_sha"]
        for _ in range(2):
            self.assertEqual(self.store().accept("#%d" % keyless, seen=seen).tickets[0]["stage"], "can-start")

    def test_text_changed_while_it_is_accepted(self):
        for after in (False, True):
            for keyed in (False, True):
                for lost in (0, 1):
                    with self.subTest(after=after, keyed=keyed, lost=lost):
                        self.fresh()
                        number = self.add(1 if keyed else 0, accept=False)
                        self.world.lose_reply = lost
                        self.around_write(1, lambda: self.change(number, body="Theirs"), after)
                        with self.assertRaises(Refused) as caught:
                            if keyed and lost:
                                self.store().move("SHOP-1", "ready")
                            else:
                                self.store().accept("#%d" % number)
                        self.assertIn("changed", str(caught.exception))
                        self.assertEqual(caught.exception.text["body"], "Theirs")
                        row = self.store().load()["tickets"][0]
                        self.assertNotEqual(row["accepted"], "yes")

        self.fresh()
        self.add(1, accept=False)
        self.around_write(1, lambda: self.change(1, body="Theirs"), after=True)
        with self.assertRaises(Refused):
            self.store().move("SHOP-1", "ready")

    def test_into_an_epic(self):
        self.add(40, labels=["epic"])
        self.add(1, accept=False)
        self.assertEqual(self.store().accept("SHOP-1", epic="SHOP-40").tickets[0]["epic"], "SHOP-40")

    def test_a_hold_typed_by_hand_becomes_a_real_one(self):
        self.add(1, BODY + "\n\n## On hold\n\nUntil May")
        self.assertEqual(self.stage("SHOP-1"), "to-decide")
        self.assertEqual(self.store().accept("SHOP-1").tickets[0]["stage"], "on-hold")

    def test_a_closed_ticket(self):
        self.add(1, state="closed")
        self.refused(lambda: self.store().accept("SHOP-1"), "SHOP-1", "merged")

    def test_two_issues_with_one_key(self):
        self.add(1)
        second = self.add(1)
        self.refused(lambda: self.store().move("SHOP-1", "merged"), "2 issues", "SHOP-1")
        self.assertEqual(self.store().accept("#%d" % second).tickets[0]["key"], "SHOP-2")
        self.assertEqual(self.row("SHOP-1")["problem"], "")

    def test_two_equal_comments_become_one(self):
        number = self.add(1)
        for _ in range(2):
            self.accept(number)
            self.around_write(1, lambda: self.store().note("SHOP-1", "Dana called"))
            self.store().note("SHOP-1", "Dana called")
        self.assertEqual(len(self.bodies(number, "note")), 1)
        self.store().accept("SHOP-1")
        self.assertEqual(len(self.bodies(number, "accept")), 1)

    def test_more_comments_than_one_page(self):
        self.world.page_size = 3
        number = self.add(1, accept=False)
        for count in range(7):
            self.world.add_comment(number, "Hello %d" % count)
        self.accept(number)
        self.assertEqual(self.stage("SHOP-1"), "can-start")
        self.assertEqual(self.store().accept("SHOP-1").undo, None)
        self.store().note("SHOP-1", "Dana called")
        self.store().note("SHOP-1", "Dana called")
        self.assertEqual(len(self.bodies(number, "note")), 1)
        self.assertEqual(len(self.store().show("SHOP-1")["text"]["comments"]), 9)


class EditTest(Base):
    def test_seen(self):
        number = self.add(1)
        seen = self.store().show("SHOP-1")["text"]["seen"]
        self.store().edit("SHOP-1", body=BODY + "\n\nMore.", seen=seen)
        caught = self.refused(lambda: self.store().edit("SHOP-1", body="Mine", seen=seen), "SHOP-1", "newer")
        self.assertEqual(caught.text["body"], BODY + "\n\nMore.")
        self.store().edit("SHOP-1", body="Mine", seen=caught.text["seen"])
        self.assertEqual(self.world.issue(number)["body"], "Mine")

    def test_a_tick_made_meanwhile_is_not_lost(self):
        number = self.add(1)
        seen = self.store().show("SHOP-1")["text"]["seen"]
        self.store().tick("SHOP-1", {"It adds": "met"})
        self.refused(lambda: self.store().edit("SHOP-1", body=BODY + "\n\nMore.", seen=seen), "newer")
        self.assertIn("- [x] It adds", self.world.issue(number)["body"])

    def test_changes_made_during_the_call(self):
        patch = lambda writes, method, path: method == "GET" and re.search(r"/issues/[0-9]+\?", path)
        theirs = lambda: self.store().tick("SHOP-1", {"It adds": "met"})
        cases = [("edit", lambda s: s.edit("SHOP-1", body=BODY + "\n\nMore."), False),
                 ("title", lambda s: s.edit("SHOP-1", title="Basket"), False),
                 ("tick", lambda s: s.tick("SHOP-1", {"It removes": "met"}), True),
                 ("hold", lambda s: s.hold("SHOP-1", "Dana is away"), True)]
        for name, act, carried in cases:
            with self.subTest(name):
                self.fresh()
                number = self.add(1)
                self.around(patch, theirs)
                if carried:
                    act(self.store())
                else:
                    with self.assertRaises(Refused) as caught:
                        act(self.store())
                    self.assertIn("newer", str(caught.exception))
                    self.assertIn("[x] It adds", caught.exception.text["body"])
                self.assertIn("- [x] It adds", self.world.issue(number)["body"])
                self.assertEqual((self.row("SHOP-1")["accepted"], len(self.bodies(number, "accept"))), ("yes", 1))

    def test_a_label_set_during_the_call_stays(self):
        self.add(1)
        self.around_write(1, lambda: self.store().order("SHOP-1", pin=True))
        self.store().hold("SHOP-1", "Dana is away")
        got = self.row("SHOP-1")
        self.assertEqual((got["pinned"], got["stage"]), (True, "on-hold"))

    def test_the_hold_and_the_create_marker_stay(self):
        self.store().create("Pay", "bug", BODY, once="op:1")
        text = self.store().show("SHOP-1")["text"]
        self.assertEqual(text["body"], BODY)
        self.store().hold("SHOP-1", "Dana is away")
        self.store().edit("SHOP-1", body=BODY + "\n\nMore.", seen=text["seen"])
        got = self.row("SHOP-1")
        self.assertEqual((got["stage"], got["hold"], got["accepted"]), ("on-hold", "Dana is away", "yes"))
        self.assertTrue(self.world.issue(1)["body"].endswith("<!-- notion-dev:create op:1 -->"))

    def test_acceptance_is_renewed_only_if_it_matched(self):
        number = self.add(1)
        self.store().edit("SHOP-1", title="[SHOP-1] Basket")
        self.assertEqual((self.row("SHOP-1")["accepted"], self.row("SHOP-1")["title"]), ("yes", "Basket"))
        self.assertEqual(len(self.bodies(number, "accept")), 1)
        self.change(number, body=BODY + "\n\nTheirs.")
        self.store().edit("SHOP-1", title="Cart")
        self.assertEqual(self.row("SHOP-1")["accepted"], "changed")

    def test_by_somebody_else(self):
        self.add(1)
        self.world.viewer = "mila"
        got = self.store().edit("SHOP-1", title="Basket")
        self.assertEqual(got.tickets[0]["accepted"], "changed")
        for part in ("dana", "mila"):
            self.assertIn(part, got.message)

    def test_type_and_epic(self):
        self.add(40, labels=["epic"])
        self.add(41, labels=["epic"])
        number = self.add(1, labels=["type: bug", "Pinned"], parent=1)
        got = self.store().edit("SHOP-1", type="research", epic="SHOP-41").tickets[0]
        self.assertEqual((got["type"], got["epic"], got["accepted"]), ("research", "SHOP-41", "yes"))
        self.assertEqual(self.world.issue(number)["labels"], ["Pinned", "type: research"])
        self.refused(lambda: self.store().edit("SHOP-1", type="epic"), "epic")
        self.refused(lambda: self.store().edit("SHOP-40", type="bug"), "epic")
        self.refused(lambda: self.store().edit("SHOP-40", epic="SHOP-41"), "epic")
        self.assertEqual(self.store().edit("SHOP-1", epic="none").tickets[0]["epic"], "")

    def test_one_without_a_key_can_only_leave_its_epic(self):
        epic = self.add(40, labels=["epic"])
        name = "#%d" % self.add(0, accept=False, parent=epic)
        for change in (dict(epic="SHOP-40"), dict(title="Basket"), dict(type="bug"), dict(body="More"), dict(epic="none", title="Basket"),
                       dict(epic="none", type="bug"), dict(epic="none", body="More"), dict(seen="x"), {}):
            with self.subTest(change=change):
                self.refused(lambda: self.store().edit(name, **change), name, "accept it first")
        got = self.store().edit(name, epic="none")
        self.assertEqual((got.tickets[0]["epic"], got.tickets[0]["stage"], got.undo), ("", "to-decide", None))
        self.assertEqual(self.world.issue(epic)["sub_issues"], [])
        before = len(self.world.writes)
        self.store().edit(name, epic="none")        # again, after a lost reply
        self.assertEqual(len(self.world.writes), before)

    def test_two_with_the_same_key_leave_their_epic_by_their_issue(self):
        epic = self.add(40, labels=["epic"])
        numbers = [self.add(4, accept=False, parent=epic) for _ in range(2)]
        self.refused(lambda: self.store().edit("SHOP-4", epic="none"), "2 issues")
        for number in numbers:
            self.assertTrue(self.store().edit("#%d" % number, epic="none").ok)
        self.assertEqual(self.world.issue(epic)["sub_issues"], [])

    def test_crlf_from_the_browser_is_no_change(self):
        self.add(1, BODY.replace("\n", "\r\n") + "\r\n")
        before = len(self.world.writes)
        self.store().edit("SHOP-1", body=self.store().show("SHOP-1")["text"]["body"])
        self.assertEqual(len(self.world.writes), before)


class MoveTest(Base):
    def test_wrong_moves(self):
        self.add(1)
        self.add(2, accept=False)
        self.add(3, state="closed")
        self.add(4, state="closed", reason="not_planned")
        self.add(40, labels=["epic"])
        self.add(5, parent=5)
        number = self.add(6)
        self.change(number, body=BODY + "\n\nTheirs.")
        keyless = "#%d" % self.add(0, accept=False)
        move = lambda key, to: lambda: self.store().move(key, to)
        self.refused(move("SHOP-9", "ready"), "no ticket SHOP-9")
        self.refused(move("8", "dropped"), "no ticket 8")
        self.refused(move("SHOP-1", "blocked"), "blocked", "to-decide")
        self.refused(move("SHOP-2", "in-progress"), "not accepted")
        self.refused(move("SHOP-6", "in-progress"), "changed")
        self.refused(move("SHOP-6", "ready"), "changed")
        self.refused(lambda: self.store().claim("SHOP-3", "r1"), "merged", "ready")
        self.refused(lambda: self.store().move("SHOP-2", "in-progress", reason="Now"), "not accepted")
        self.refused(move("SHOP-3", "dropped"), "merged")
        self.refused(move("SHOP-4", "merged"), "dropped", "ready")
        for to in ("to-decide", "in-progress", "merged"):
            self.refused(move("SHOP-40", to), "epic")
        self.refused(move("SHOP-40", "dropped"), "SHOP-5", "close-epic")
        for to in ("ready", "in-progress", "merged"):
            self.refused(move(keyless, to), "accept")

    def test_merged(self):
        number = self.add(1)
        self.store().move("SHOP-1", "in-progress")
        self.assertEqual((self.claims(), self.stage("SHOP-1")), (["SHOP-1"], "in-progress"))
        got = self.store().move("SHOP-1", "merged")
        issue = self.world.issue(number)
        self.assertEqual((issue["state"], issue["reason"], issue["labels"], self.claims()),
                         ("closed", "completed", [], []))
        self.assertIn("not delivered", got.message)
        self.undo(got)
        self.assertEqual((self.stage("SHOP-1"), self.claims()), ("in-progress", ["SHOP-1"]))

    def test_dropped(self):
        number = self.add(1)
        self.store().claim("SHOP-1", "r1")
        self.store().move("SHOP-1", "dropped", reason="SHOP-2 asks the same")
        issue = self.world.issue(number)
        self.assertEqual((issue["state"], issue["reason"], issue["labels"], self.claims()),
                         ("closed", "not_planned", [], []))
        self.assertIn("SHOP-2 asks the same", self.bodies(number, "note")[0])

    def test_to_decide_forgets_every_acceptance(self):
        number = self.add(1)
        self.change(number, body=BODY + "\n\nTheirs.")
        self.assertEqual(self.store().move("SHOP-1", "to-decide").tickets[0]["accepted"], "no")
        self.change(number, body=BODY)
        self.assertEqual(self.row("SHOP-1")["accepted"], "no")

    def test_delivered_is_never_taken_back_by_merged(self):
        self.add(1, state="closed")
        self.store().deliver(["SHOP-1"], "1.4")
        self.assertEqual(self.store().move("SHOP-1", "merged").tickets[0]["stage"], "delivered")
        got = self.store().move("SHOP-1", "ready").tickets[0]
        self.assertEqual((got["stage"], got["release"], got["problem"]), ("can-start", "", ""))

    def test_a_delivered_label_on_an_open_ticket_is_no_delivery(self):
        self.add(1, labels=["delivered"])
        self.assertEqual(self.store().move("SHOP-1", "merged").tickets[0]["stage"], "merged")

    def test_an_issue_without_a_key_can_be_dropped_and_come_back(self):
        number = self.add(0, accept=False)
        got = self.store().move("#%d" % number, "dropped")
        self.assertEqual(self.world.issue(number)["reason"], "not_planned")
        self.undo(got)
        self.assertEqual(self.world.issue(number)["state"], "open")

    def test_closed_work_can_go_on(self):
        self.add(1, state="closed")
        self.store().deliver(["SHOP-1"], "1.4")
        got = self.store().move("SHOP-1", "in-progress").tickets[0]
        self.assertEqual((got["stage"], got["release"], got["problem"], self.claims()),
                         ("in-progress", "", "", ["SHOP-1"]))

    def test_undo_does_not_accept_text_that_changed_since(self):
        for to in ("to-decide", "dropped", "merged", "in-progress"):
            with self.subTest(to):
                self.fresh()
                number = self.add(1)
                got = self.store().move("SHOP-1", to)
                self.assertEqual((got.undo["args"]["to"], got.undo["args"]["seen"]), ("ready", got.tickets[0]["text_sha"]))
                self.change(number, body="Theirs")
                self.assertEqual(self.refused(lambda: self.undo(got), "changed").text["body"], "Theirs")

    def test_no_undo_that_would_not_restore_it(self):
        self.add(1)
        self.store("laptop").claim("SHOP-1", "r1")
        self.assertIsNone(self.store().move("SHOP-1", "merged").undo)


class EpicTest(Base):
    def plan(self):
        self.epic = self.add(40, labels=["epic"])
        self.add(1, parent=self.epic, state="closed")
        self.add(2, parent=self.epic)
        self.add(3, parent=self.epic)

    def test_close_epic(self):
        self.plan()
        self.refused(lambda: self.store().close_epic("SHOP-40"), "SHOP-2", "SHOP-3", "keep", "drop")
        self.refused(lambda: self.store().close_epic("SHOP-40", "both"), "both")
        self.refused(lambda: self.store().close_epic("SHOP-2"), "not an epic")
        got = self.store().close_epic("SHOP-40", "keep")
        self.assertIsNone(got.undo)
        self.assertEqual(self.world.issue(self.epic)["sub_issues"], [2])
        self.assertEqual([self.stage(key) for key in ("SHOP-40", "SHOP-2", "SHOP-3")], ["done", "can-start", "can-start"])

    def test_drop(self):
        self.plan()
        self.store().claim("SHOP-2", "r1")
        self.store().close_epic("SHOP-40", "drop")
        self.assertEqual([self.stage(key) for key in ("SHOP-40", "SHOP-1", "SHOP-2", "SHOP-3")],
                         ["done", "merged", "dropped", "dropped"])
        self.assertEqual(self.claims(), [])

    def test_without_open_tickets(self):
        self.add(40, labels=["epic"])
        got = self.store().close_epic("SHOP-40")
        self.assertEqual(self.stage("SHOP-40"), "done")
        self.undo(got)
        self.assertEqual(self.stage("SHOP-40"), "open")
        self.store().move("SHOP-40", "dropped")
        self.refused(lambda: self.store().close_epic("SHOP-40"), "dropped")

    def test_an_unreadable_ticket_is_in_no_epic_and_does_not_keep_it_open(self):
        epic = self.add(40, labels=["epic"])
        number, real = self.add(1, parent=epic), model.parse

        def broken(nodes, *rest):
            next(n for n in nodes if n["number"] == number).update(blockedBy=None)
            return real(nodes, *rest)
        with mock.patch.object(model, "parse", broken):
            self.assertEqual([self.row("SHOP-1")[name] for name in ("epic", "text_sha")], ["", ""])
            for call in (lambda: self.store().edit("#%d" % number, epic="none"), lambda: self.store().move("#%d" % number, "dropped")):
                self.refused(call, "could not be read")
            self.store().close_epic("SHOP-40")
            self.assertEqual(self.stage("SHOP-40"), "done")

    def test_epic_full(self):
        epic = self.add(40, labels=["epic"])
        for key in range(100, 200):
            self.add(key, accept=False, parent=epic)
        self.add(1)
        for call in (lambda: self.store().edit("SHOP-1", epic="SHOP-40"),
                     lambda: self.store().accept("SHOP-1", epic="SHOP-40"),
                     lambda: self.store().create("A", "bug", BODY, epic="SHOP-40")):
            self.refused(call, "SHOP-40", "100")

    def test_order(self):
        self.plan()
        order = lambda: self.store().load()["epics"][0]["order"]
        self.store().order("SHOP-3", before="SHOP-1")
        self.assertEqual(order(), ["SHOP-3", "SHOP-1", "SHOP-2"])
        self.store().order("SHOP-3", after="SHOP-1")
        self.assertEqual(order(), ["SHOP-1", "SHOP-3", "SHOP-2"])
        self.add(7)
        self.refused(lambda: self.store().order("SHOP-3", before="SHOP-7"), "SHOP-7", "epic")
        self.refused(lambda: self.store().order("SHOP-3", before="SHOP-3"), "SHOP-3")
        self.refused(lambda: self.store().order("SHOP-3"), "before")
        self.refused(lambda: self.store().order("SHOP-3", before="SHOP-1", pin=True), "one")


class LinkTest(Base):
    def test_hold(self):
        number = self.add(1)
        got = self.store().hold("SHOP-1", "Dana is away\r\nuntil May")
        self.assertEqual((got.tickets[0]["stage"], got.tickets[0]["accepted"]), ("on-hold", "yes"))
        self.assertEqual(got.tickets[0]["hold"], "Dana is away\nuntil May")
        self.refused(lambda: self.store().hold("SHOP-1", " "), "reason")
        self.refused(lambda: self.store().hold("SHOP-1", "# No\n\nheadings"), "headings")
        self.store().resume("SHOP-1")
        self.assertEqual((self.stage("SHOP-1"), self.world.issue(number)["body"]), ("can-start", BODY))
        self.add(2, state="closed")
        self.refused(lambda: self.store().hold("SHOP-2", "x"), "merged")

    def test_a_hold_never_reads_as_changed_text(self):
        self.add(1)
        for act in (lambda: self.store().hold("SHOP-1", "Dana is away"), lambda: self.store().resume("SHOP-1")):
            seen = []
            self.around_write(1, lambda: seen.append(self.row("SHOP-1")["accepted"]), after=True)
            act()
            self.assertEqual(seen, ["yes"])

    def test_a_circle_names_both(self):
        for key in (1, 2, 3):
            self.add(key)
        self.store().block("SHOP-2", ["SHOP-1"])
        self.store().block("SHOP-3", "SHOP-2")
        self.refused(lambda: self.store().block("SHOP-1", "SHOP-2"), "SHOP-1 cannot wait for SHOP-2")
        self.refused(lambda: self.store().block("SHOP-1", "SHOP-3"), "SHOP-1", "SHOP-3", "through SHOP-2")
        self.refused(lambda: self.store().block("SHOP-1", "SHOP-1"), "itself")
        self.add(4)
        self.add(5)
        blocks = lambda writes, method, path: writes and path.endswith("/blocked_by")
        self.around(blocks, lambda: self.store().block("SHOP-1", "SHOP-4"))
        with self.assertRaises(Refused) as caught:
            self.store().block("SHOP-4", "SHOP-1")
        self.assertIn("SHOP-4 cannot wait for SHOP-1, because SHOP-1 already waits", str(caught.exception))
        for _ in range(2):
            self.around(blocks, lambda: self.world.refuse(422, "too many"))
        with self.assertRaises(Refused) as caught:
            self.store().block("SHOP-4", "SHOP-5")
        self.assertIn("SHOP-4 cannot wait for SHOP-5: GitHub says too many", str(caught.exception))

    def test_a_ticket_never_waits_for_its_own_epic(self):
        epic = self.add(1, labels=["epic"])
        self.add(2, parent=epic)
        self.add(3)
        self.refused(lambda: self.store().create("A", "bug", BODY, epic="SHOP-1", waits_for=["SHOP-1"]), "its own epic")
        self.refused(lambda: self.store().block("SHOP-2", ["SHOP-1"]), "its own epic")
        self.assertEqual(self.world.load()["writes"], [])
        self.store().block("SHOP-3", ["SHOP-1"])
        self.refused(lambda: self.store().edit("SHOP-3", epic="SHOP-1"), "its own epic")
        self.refused(lambda: self.store().accept("SHOP-3", epic="SHOP-1"), "its own epic")

    def test_unblock(self):
        self.add(1)
        self.add(2, blocked_by=[1])
        self.assertEqual(self.store().unblock("SHOP-2", "SHOP-1").tickets[0]["stage"], "can-start")

    def test_tick(self):
        number = self.add(1)
        self.refused(lambda: self.store().tick("SHOP-1", {"It flies": "met"}), "It flies")
        self.refused(lambda: self.store().tick("SHOP-1", {"It adds": "yes"}), "yes")
        got = self.store().tick("SHOP-1", {"It adds": "met"})
        self.assertEqual(got.tickets[0]["accepted"], "yes")
        self.assertIn("- [x] It adds\n- [ ] It removes", self.world.issue(number)["body"])

    def test_a_tick_that_leaves_changed_criteria_alone(self):
        number = self.add(1)
        got = self.store().tick("SHOP-1", {"It adds": "met", "It sings": "met", "It hums": "unverified"}, leave_changed=True)
        self.assertIn("- [x] It adds\n- [ ] It removes", self.world.issue(number)["body"])
        self.assertTrue(got.message.endswith("Not ticked, because the text changed: It sings."), got.message)
        self.refused(lambda: self.store().tick("SHOP-1", {"It sings": "met"}), "It sings")

    def test_markers_of_others_are_not_ours(self):
        number, line = self.add(1), model.marker("pr", "run:pr")
        theirs = self.world.add_comment(number, line + "\nLook here", user="mila")
        for text in ("One", "Two"):
            self.store().comment("SHOP-1", "pr", "run:pr", text)
        found = [c for c in self.world.issue(number)["comments"] if c["body"].startswith(line)]
        self.assertEqual([c["body"].split("\n")[1] for c in found], ["Look here", "Two"])
        self.assertEqual(found[0]["id"], theirs)
        self.world.viewer = "Dana"      # the same login, written otherwise
        self.store().comment("SHOP-1", "pr", "run:pr", "Three")
        self.assertEqual([c["body"].split("\n")[1] for c in self.world.issue(number)["comments"]
                          if c["body"].startswith(line)], ["Look here", "Three"])

    def test_an_issue_or_acceptance_of_others_is_not_what_create_made(self):
        theirs = self.world.add_issue("[SHOP-1] Pay", BODY + "\n\n" + model.marker("create", "op:1"), user="mila")
        make = lambda: self.store().create("Pay", "bug", BODY, once="op:1")
        # The connection goes before the acceptance is written, and a comment by Mila looks like one.
        self.around(lambda writes, method, path: writes and "comments" in path, lambda: (self.world.add_comment(
            theirs + 1, model.marker("accept", "0" * 64) + "\nAccepted.", user="mila"), setattr(self, "alive", 0)))
        with self.assertRaises(github.Unavailable):
            make()
        self.alive = None
        self.assertEqual((make().tickets[0]["key"], self.row("SHOP-2")["accepted"]), ("SHOP-2", "yes"))
        self.assertEqual(len(self.world.load()["issues"]), 2)

    def test_a_move_that_leaves_closed_tickets_as_they_are(self):
        for to in ("merged", "in-progress", "dropped"):
            for state, labels in ("not_planned", []), ("completed", ["delivered"]):
                with self.subTest(to=to, state=state):
                    self.fresh()
                    number = self.add(1)

                    def closes():
                        with self.world.edit() as world:
                            issue = world["issues"][str(number)]
                            issue.update(state="closed", reason=state)
                            fake_github.set_labels(world, issue, labels)
                    # Dropped while this call is under way: its first write is lost, and it looks again.
                    self.around_write(1, lambda: (closes(), setattr(self, "drop", "asked")))
                    got = self.store().move("SHOP-1", to, "why", leave_closed=True)
                    self.assertIn("SHOP-1 is " + ("dropped" if state == "not_planned" else "delivered"), got.message)
                    self.assertEqual((self.world.issue(number)["state"], self.world.issue(number)["reason"],
                                      self.world.issue(number)["labels"]), ("closed", state, labels))
                    self.assertEqual(self.row("SHOP-1")["claim"], None)

    def test_a_drop_during_a_claim_is_left_and_the_claim_goes(self):
        number = self.add(1)
        def drops():
            with self.world.edit() as world:
                world["issues"][str(number)].update(state="closed", reason="not_planned")
        self.around(lambda writes, method, path: writes and path.endswith("/comments"), drops, after=True)
        got = self.store().move("SHOP-1", "in-progress", leave_closed=True)
        self.assertIn("No change: SHOP-1 is dropped", got.message)
        self.assertEqual((self.row("SHOP-1")["stage"], self.row("SHOP-1")["claim"]), ("dropped", None))
        self.assertEqual(self.world.issue(number)["labels"], [])

    def test_a_claim_whose_reply_was_lost_goes_when_the_ticket_was_dropped(self):
        number = self.add(1)
        self.around(lambda writes, method, path: writes and path.endswith("/git/refs"), lambda: (
            self.change(number, state="closed", reason="not_planned"), setattr(self, "drop", "reply")))
        got = self.store().move("SHOP-1", "in-progress", leave_closed=True)
        self.assertIn("No change: SHOP-1 is dropped", got.message)
        self.assertEqual(self.claims(), [])

    def test_an_own_drop_whose_reply_was_lost_still_gives_up_the_claim(self):
        self.add(1)
        self.store().claim("SHOP-1", "run")
        self.around(lambda writes, method, path: method == "PATCH", lambda: setattr(self, "alive", 1))
        with self.assertRaises(github.Unavailable):
            self.store().move("SHOP-1", "dropped", leave_closed=True)
        self.alive = None
        self.store().move("SHOP-1", "dropped", leave_closed=True)
        self.assertEqual((self.row("SHOP-1")["stage"], self.row("SHOP-1")["claim"]), ("dropped", None))

    def test_comment(self):
        number = self.add(1)
        self.store().comment("SHOP-1", "epic-log", "r1", "One")
        self.store().comment("SHOP-1", "epic-log", "r1", "Two")
        self.store().comment("SHOP-1", "epic-log", "r2", "Three")
        self.assertEqual([body.split("\n", 1)[1] for body in self.bodies(number, "epic-log")], ["Two", "Three"])
        self.refused(lambda: self.store().comment("SHOP-1", "accept", "x", "y"), "accept")
        self.refused(lambda: self.store().comment("SHOP-1", "note", "a b", "y"), "a b")
        self.refused(lambda: self.store().note("SHOP-1", "\n"), "text")


class DeliverTest(Base):
    def setUp(self):
        super().setUp()
        for key in (1, 2, 3):
            self.add(key, state="closed")

    def test_deliver(self):
        got = self.store().deliver(["SHOP-1", "SHOP-2", "SHOP-1"], "1.4", note="By mail")
        self.assertEqual([(t["key"], t["stage"], t["release"]) for t in got.tickets],
                         [("SHOP-1", "delivered", "1.4"), ("SHOP-2", "delivered", "1.4")])
        self.assertIn("By mail", self.bodies(1, "delivery")[0])
        self.assertEqual(len(self.world.load()["milestones"]), 1)
        self.store().deliver("SHOP-3", "1.4")
        self.assertEqual(len(self.world.load()["milestones"]), 1)
        self.refused(lambda: self.store().deliver(["SHOP-1"], "1.5"), "SHOP-1", "1.4")

    def test_one_unmerged_refuses_all(self):
        self.add(4)
        self.add(40, labels=["epic"], state="closed")
        self.refused(lambda: self.store().deliver(["SHOP-1", "SHOP-4", "SHOP-40"], "1.4"), "SHOP-4", "SHOP-40")
        self.refused(lambda: self.store().deliver(["SHOP-1"], " "), "release")
        self.refused(lambda: self.store().deliver([], "1.4"), "ticket")
        self.refused(lambda: self.store().deliver(["SHOP-1"], "1.4", note="x" * 65500), "65,536")
        self.configure(delivers=False)
        self.refused(lambda: self.store().deliver(["SHOP-1"], "1.4"), "does not deliver")

    def test_a_failure_midway(self):
        self.alive = 5      # milestone; comment, release and label of SHOP-1; comment of SHOP-2
        with self.assertRaises(github.Unavailable) as caught:
            self.store().deliver(["SHOP-1", "SHOP-2", "SHOP-3"], "1.4")
        self.assertIn("Delivered so far: SHOP-1. Still to do: SHOP-2, SHOP-3", str(caught.exception))
        self.alive = None
        self.store().deliver(["SHOP-1", "SHOP-2", "SHOP-3"], "1.4")
        self.assertEqual([self.stage("SHOP-%d" % key) for key in (1, 2, 3)], ["delivered"] * 3)
        self.assertEqual([len(self.bodies(number, "delivery")) for number in (1, 2, 3)], [1, 1, 1])

    def test_open_promises_are_a_warning(self):
        path = self.root / "knowledge/epic/SHOP-40-export.md"
        path.parent.mkdir(parents=True)
        path.write_text(
            "# Export\n\n## Release obligations\n"
            "- [SHOP-1] new status value — sign-off: yes — gate: none — released: no\n"
            "- [SHOP-1] no approval here — sign-off: no — gate: none — released: no\n"
            "- [SHOP-2] another ticket — sign-off: yes — gate: none — released: no\n"
            "- commitment: the retry fix — for: Dana — ticket: [SHOP-1] — released: no\n"
            "- commitment: long gone — for: Dana — ticket: [SHOP-1] — released: yes\n", encoding="utf-8")
        got = self.store().deliver(["SHOP-1"], "1.4")
        self.assertEqual(got.tickets[0]["stage"], "delivered")
        for part in ("new status value", "the retry fix"):
            self.assertIn(part, got.message)
        for part in ("no approval here", "another ticket", "long gone"):
            self.assertNotIn(part, got.message)


class ClaimTest(Base):
    def test_one_machine_wins(self):
        self.add(1)
        self.store("laptop").claim("SHOP-1", "r1")
        self.refused(lambda: self.store("desk").claim("SHOP-1", "r2"), "SHOP-1", "laptop", "since", "2026-12-31")
        self.refused(lambda: self.store("desk").move("SHOP-1", "in-progress"), "laptop")
        self.assertEqual(self.store("laptop").claim("SHOP-1", "r1").tickets[0]["claim"],
                         {"machine": "laptop", "at": "2026-12-31T12:00:00Z", "mine": True})

    def collide(self, store, act):
        """`act` runs between the store's look and its claim."""
        real, done = store.github.rest, []

        def rest(method, path, body=None):
            if path == "git/commits" and not done:
                done.append(1)
                act()
            return real(method, path, body)
        store.github.rest = rest

    def test_two_at_the_same_moment(self):
        self.add(1)
        desk = self.store("desk")
        self.collide(desk, lambda: self.store("laptop").claim("SHOP-1", "r1"))
        with self.assertRaises(Refused) as caught:
            desk.claim("SHOP-1", "r2")
        self.assertIn("laptop", str(caught.exception))
        self.assertEqual(self.row("SHOP-1")["claim"]["machine"], "laptop")

    def test_take_over(self):
        number = self.add(1)
        self.store("laptop").claim("SHOP-1", "r1")
        self.store("desk").claim("SHOP-1", "r2", take_over=True)
        self.assertEqual(self.row("SHOP-1")["claim"]["machine"], "desk")
        self.assertEqual(len(self.bodies(number, "claim")), 2)
        self.store("laptop").release("SHOP-1")      # the late one must not free the new one's claim
        self.assertEqual((self.claims(), self.stage("SHOP-1")), (["SHOP-1"], "in-progress"))

    def test_a_claim_for_recording_that_is_taken_over_at_once_is_refused(self):
        for closed in (False, True):
            with self.subTest(closed=closed):
                self.fresh()
                number = self.add(1)
                self.store("laptop").claim("SHOP-1", "r1")
                if closed:
                    self.change(number, state="closed", reason="completed")
                self.around(lambda writes, method, path: method == "PATCH" and "/refs/" in path,
                            lambda: self.store("tower").claim_record("SHOP-1", "r3", take_over=True), after=True)
                with self.assertRaises(Refused) as caught:
                    self.store("desk").claim_record("SHOP-1", "r2", take_over=True)
                self.assertIn("tower", str(caught.exception))
                self.assertEqual(self.row("SHOP-1")["claim"]["machine"], "tower")

    def test_a_ticket_that_stays_closed_gives_up_only_our_own_claim(self):
        for state, labels in (("completed", ["delivered"]), ("not_planned", [])):
            for machine, left in (("desk", []), ("laptop", ["SHOP-1"])):
                with self.subTest(state=state, machine=machine):
                    self.fresh()
                    number = self.add(1)
                    self.store(machine).claim("SHOP-1", "r1")
                    self.change(number, state="closed", reason=state)
                    with self.world.edit() as world:
                        fake_github.set_labels(world, world["issues"][str(number)], labels)
                    got = self.store().move("SHOP-1", "merged", leave_closed=True)
                    self.assertIn("No change", got.message)
                    self.assertEqual((self.claims(), self.world.issue(number)["labels"]), (left, labels))

    def test_two_take_over_at_the_same_moment(self):
        self.add(1)
        self.store("laptop").claim("SHOP-1", "r1")
        desk = self.store("desk")
        self.collide(desk, lambda: self.store("tower").claim("SHOP-1", "r3", take_over=True))
        with self.assertRaises(Refused) as caught:
            desk.claim("SHOP-1", "r2", take_over=True)
        self.assertIn("tower", str(caught.exception))
        self.assertEqual(self.row("SHOP-1")["claim"]["machine"], "tower")

    def moves(self, path_end):
        return lambda writes, method, path: writes and path.endswith(path_end)

    def test_only_the_claim_that_was_seen_is_given_up(self):
        laptop = lambda **more: lambda: self.store("laptop").claim("SHOP-1", "r2", **more)
        acts = (lambda s: s.move("SHOP-1", "ready"), lambda s: s.release("SHOP-1"))
        for act in acts:
            for name, when, lost, theirs in (
                    ("reply lost, then their claim", (self.moves("graphql"), True), 1, laptop()),
                    ("take-over just before", (self.moves("graphql"), False), 0, laptop(take_over=True)),
                    ("claim before the label goes", (self.moves("/labels/in%20progress"), False), 0, laptop())):
                with self.subTest(name):
                    self.fresh()
                    self.add(1)
                    self.store().claim("SHOP-1", "r1")
                    self.world.lose_reply = lost
                    self.around(when[0], theirs, when[1])
                    got = act(self.store())
                    self.assertEqual(self.hooks, [])
                    row = self.row("SHOP-1")
                    self.assertEqual((row["stage"], row["claim"]["machine"]), ("in-progress", "laptop"))
                    self.assertIn("laptop", got.message)
                    if name.startswith("take-over"):    # their label is not even touched
                        self.assertEqual([w for w in self.world.writes if w[0] == "DELETE"], [])

    def test_a_held_claim_does_not_excuse_unaccepted_text(self):
        number = self.add(1)
        self.store().claim("SHOP-1", "r1")
        self.change(number, body="Theirs")
        self.refused(lambda: self.store().claim("SHOP-1", "r1"), "changed")
        self.assertEqual(self.claims(), ["SHOP-1"])

    def test_a_claim_is_checked_after_it_was_made(self):
        for name, theirs, part in (
                ("text", lambda: self.change(1, body="Theirs"), "changed"),
                ("closed", lambda: self.store("laptop").move("SHOP-1", "dropped"), "dropped"),
                ("withdrawn", lambda: self.store("laptop").move("SHOP-1", "to-decide"), "not accepted"),
                ("taken over", lambda: self.store("laptop").claim("SHOP-1", "r2", take_over=True), "laptop")):
            for start, lost in ((lambda s: s.claim("SHOP-1", "r1"), 0), (lambda s: s.claim("SHOP-1", "r1"), 1),
                                (lambda s: s.move("SHOP-1", "in-progress"), 0)):
                with self.subTest(name, lost=lost):
                    self.fresh()
                    self.add(1)
                    self.around(self.moves("/comments"), lambda: (theirs(), setattr(self.world, "lose_reply", lost)))
                    with self.assertRaises(Refused) as caught:
                        start(self.store())
                    self.assertIn(part, str(caught.exception))
                    row = self.row("SHOP-1")
                    if name == "taken over":
                        self.assertEqual((row["claim"]["machine"], row["stage"]), ("laptop", "in-progress"))
                    else:
                        self.assertEqual((self.claims(), self.world.issue(1)["labels"]), ([], []))

    def test_a_refused_claim_leaves_no_label(self):
        """Another window takes the claim away just before this call posts the label."""
        label = lambda writes, method, path: method == "POST" and path.endswith("/labels")
        for name, theirs in (("to-decide", lambda s: s.move("SHOP-1", "to-decide")),
                             ("release", lambda s: s.release("SHOP-1")),
                             ("dropped", lambda s: s.move("SHOP-1", "dropped"))):
            for start in (lambda s: s.claim("SHOP-1", "r1"), lambda s: s.move("SHOP-1", "in-progress")):
                for lost in (0, 1, 2, 3):       # nothing; the label; the claim comment; what cleans up
                    with self.subTest(name, lost=lost):
                        self.fresh()
                        self.add(1)
                        self.around(label, lambda: (theirs(self.store()), setattr(self.world, "lose_reply", lost)))
                        try:
                            start(self.store())
                        except Refused:
                            self.assertEqual((self.claims(), self.world.issue(1)["labels"]), ([], []))
                        else:               # looked again after the lost reply, and claimed it properly
                            self.assertIn((name, lost), (("release", 1), ("release", 2)))
                            self.assertEqual((self.claims(), self.stage("SHOP-1")), (["SHOP-1"], "in-progress"))

    def test_a_refused_claim_leaves_the_label_of_a_newer_one(self):
        for match, theirs in (
                (lambda writes, method, path: method == "POST" and path.endswith("/labels"),
                 lambda s: s.claim("SHOP-1", "r2", take_over=True)),
                (self.moves("/labels/in%20progress"), lambda s: s.claim("SHOP-1", "r2"))):
            self.fresh()
            self.add(1)
            if match("DELETE", "DELETE", "/labels/in%20progress"):
                self.around(lambda writes, method, path: method == "POST" and path.endswith("/labels"),
                            lambda: self.store().release("SHOP-1"))
            self.around(match, lambda: theirs(self.store("laptop")))
            with self.assertRaises(Refused):
                self.store().claim("SHOP-1", "r1")
            self.assertEqual(self.hooks, [])
            row = self.row("SHOP-1")
            self.assertEqual((row["stage"], row["claim"]["machine"]), ("in-progress", "laptop"))

    def test_every_way_a_claim_can_meet_another_window(self):
        """Starting state x what the other window does x when x what is lost. Whatever comes of it: the label
        is there exactly when a claim is and the ticket is open, another machine's claim is only ever replaced
        by taking over, and ok means that the claim is ours, on an open and accepted ticket."""
        def nothing_there():
            pass

        def ours():
            self.store().claim("SHOP-1", "r1")

        def ours_without_label():
            self.alive = 2      # stopped after the reference
            with self.assertRaises(github.Unavailable):
                ours()
            self.alive = None

        def theirs():
            self.store("laptop").claim("SHOP-1", "r2")

        starts = ((nothing_there, False), (ours, False), (ours_without_label, False), (theirs, False), (theirs, True))
        windows = {
            "nothing": lambda: None,
            "release": lambda: self.store().release("SHOP-1"),
            "to-decide": lambda: self.store().move("SHOP-1", "to-decide"),
            "dropped": lambda: self.store().move("SHOP-1", "dropped"),
            "take-over": lambda: self.store("tower").claim("SHOP-1", "r3", take_over=True),
            "text": lambda: self.change(1, body="Theirs")}
        self.add(1)
        clean = self.world.load()
        machine = lambda state, sha: json.loads(state["commits"][sha]["message"])["machine"]
        self.cases = 0
        for prepare, take_over in starts:
            self.world.save(clean)
            prepare()
            start = self.world.load()
            claim = lambda: self.store().claim("SHOP-1", "r1", take_over=take_over)
            writes = 0
            if prepare is not theirs or take_over:
                claim()
                writes = len(self.world.writes) - len(start["writes"])
            moments = [("first look", "")] + [(turn, drop) for turn in range(1, writes + 1)
                                              for drop in ("", "reply", "asked")] + [("last write", "")] * bool(writes)
            for window, act in windows.items():
                for moment, drop in moments:
                    self.cases += 1
                    with self.subTest(start=prepare.__name__, take_over=take_over, window=window, moment=moment,
                                      lost=drop):
                        self.world.save(start)
                        self.hooks, theirs_wrote = [], []

                        def meet():
                            before = len(self.world.writes)
                            act()
                            theirs_wrote.extend(range(before, len(self.world.writes)))
                            self.drop = drop
                        if moment == "first look":
                            self.around(lambda writes, method, path: "matching-refs" in path, meet, after=True)
                        elif moment == "last write":
                            self.around_write(writes, meet, after=True)
                        else:
                            self.around_write(moment, meet)
                        try:
                            ok = claim().ok
                        except Refused:
                            ok = False
                        self.assertEqual(self.hooks, [])
                        state = self.world.load()
                        issue, sha = state["issues"]["1"], state["refs"].get(CLAIMS + "SHOP-1")
                        self.assertEqual("in progress" in issue["labels"], bool(sha) and issue["state"] == "open")
                        for index in range(len(start["writes"]), len(state["writes"])):
                            body = state["writes"][index][2]
                            if index not in theirs_wrote and state["writes"][index][1] == "graphql":
                                self.assertEqual(machine(state, body["variables"]["refs"][0]["beforeOid"]), "desk")
                        if prepare is theirs and not take_over and window in ("nothing", "release", "text"):
                            self.assertEqual(sha, start["refs"][CLAIMS + "SHOP-1"])
                        if ok:
                            self.assertEqual((machine(state, sha), issue["state"], issue["body"],
                                              model.WITHDRAWN in self.bodies(1, "accept")[0]),
                                             ("desk", "open", BODY, False))
                        else:
                            self.assertTrue(not sha or machine(state, sha) != "desk")
                            if window == "nothing":
                                self.assertEqual((prepare, take_over), (theirs, False))
        self.assertEqual(self.cases, 210)

    def test_a_refusal_spares_the_claim_of_another_run_here(self):
        label = lambda writes, method, path: method == "POST" and path.endswith("/labels")
        again = lambda: (self.store().release("SHOP-1"), self.store().claim("SHOP-1", "r1"))
        for first, theirs in (("r9", lambda: None), ("r1", again)):     # another run; a newer claim of this one
            with self.subTest(first):
                self.fresh()
                self.add(1)
                self.store().claim("SHOP-1", first)
                self.change(1, labels=[])
                self.around(label, lambda: (theirs(), self.change(1, body="Theirs")))
                with self.assertRaises(Refused):
                    self.store().claim("SHOP-1", "r1")
                self.assertEqual((self.claims(), self.world.issue(1)["labels"]), (["SHOP-1"], ["in progress"]))

    def test_github_refuses_the_label_of_a_claim(self):
        self.add(1)
        label = lambda writes, method, path: method == "POST" and path.endswith("/labels")
        self.around(label, lambda: self.world.refuse(403, "no"))
        with self.assertRaises(Refused):
            self.store().claim("SHOP-1", "r1")
        self.assertEqual((self.claims(), self.world.issue(1)["labels"]), ([], []))

    def test_a_label_taken_off_by_hand_during_the_claim(self):
        self.add(1)
        self.around(self.moves("/comments"), lambda: self.change(1, labels=[]))
        seen = []
        self.around(lambda writes, method, path: method == "POST" and path.endswith("/labels"), lambda: self.around(
            lambda writes, method, path: method == "POST" and path.endswith("/labels"),
            lambda: seen.append(self.store().release("SHOP-1"))), after=True)
        with self.assertRaises(Refused):
            self.store().claim("SHOP-1", "r1")
        self.assertEqual((len(seen), self.claims(), self.world.issue(1)["labels"]), (1, [], []))

    def test_a_claim_without_its_comment_is_completed(self):
        number = self.add(1)
        self.alive = 2      # the commit and the reference
        with self.assertRaises(github.Unavailable):
            self.store().claim("SHOP-1", "r1")
        self.alive = None
        self.assertEqual((self.claims(), self.bodies(number, "claim")), (["SHOP-1"], []))
        self.store().claim("SHOP-1", "r1")
        self.assertEqual((len(self.bodies(number, "claim")), self.stage("SHOP-1")), (1, "in-progress"))
        self.assertIn("desk", self.bodies(number, "claim")[0])

    def test_release(self):
        self.add(1)
        self.store().claim("SHOP-1", "r1")
        self.assertEqual(self.store().release("SHOP-1").tickets[0]["stage"], "can-start")
        self.assertEqual(self.claims(), [])

    def test_an_unreadable_claim_does_not_break_the_board(self):
        self.add(1)
        with self.world.edit() as state:
            state["commits"]["f" * 40] = {"message": "hello", "tree": "x", "parents": []}
            state["refs"][CLAIMS + "SHOP-1"] = "f" * 40
        self.assertFalse(self.row("SHOP-1")["claim"]["mine"])


class ReadTest(Base):
    def test_calls_and_cache(self):
        self.add(1)
        path = self.root / ".claude/notion-dev/tickets.json"
        self.assertIsNone(self.store().cached())
        board = self.store().load()
        self.assertEqual(len(self.world.calls), 2)
        self.assertEqual({name: board[name] for name in ("version", "repo", "owner", "delivers", "synced")},
                         {"version": 2, "repo": "dana/shop", "owner": "dana", "delivers": True,
                          "synced": "2026-12-31T12:00:00Z"})
        self.assertNotIn(b"\r", path.read_bytes())
        self.alive = 0
        later = Store(self.root, now=lambda: NOW + timedelta(days=2))
        self.assertEqual(later.cached(), board)
        with self.assertRaises(github.Unavailable):
            later.load()
        self.assertEqual(later.cached()["synced"], "2026-12-31T12:00:00Z")
        self.assertEqual([p.name for p in path.parent.iterdir() if p.name.startswith(".runtime")], [])
        path.write_text('{"version": 1, "tickets": {}}', encoding="utf-8")
        self.assertIsNone(self.store().cached())

    def test_a_slow_older_read_does_not_replace_a_newer_list(self):
        self.add(1)
        last = lambda writes, method, path: "matching-refs" in path
        self.around(last, lambda: self.store().hold("SHOP-1", "x"), after=True)
        self.assertEqual(self.store().load()["tickets"][0]["stage"], "can-start")
        self.assertEqual(self.store().cached()["tickets"][0]["stage"], "on-hold")

    def test_on_a_tie_a_plain_look_does_not_replace_a_change(self):
        self.add(1)
        still = lambda: Store(self.root, now=lambda: NOW)
        self.around(lambda writes, method, path: "matching-refs" in path,
                    lambda: still().hold("SHOP-1", "x"), after=True)
        still().load()
        self.assertEqual(self.store().cached()["tickets"][0]["stage"], "on-hold")

    def test_a_look_that_began_during_a_change_does_not_replace_it(self):
        self.add(1)
        slow = self.store()
        self.around_write(1, lambda: (slow._plainly().__enter__(), slow._read(), slow._compose()))
        self.store().hold("SHOP-1", "x")
        self.assertEqual(slow._save(), "")
        self.assertEqual(self.store().cached()["tickets"][0]["stage"], "on-hold")

    def test_a_list_from_a_wrong_clock_is_replaced(self):
        self.add(1)
        Store(self.root, now=lambda: NOW + timedelta(days=400)).load()
        self.assertEqual(self.store().load(), self.store().cached())

    def busy(self):
        """More issues than a change reads back, all updated later than those of the test."""
        for key in range(100, 131):
            self.world.add_issue("[SHOP-%d] Other" % key, updated="2027-06-01T00:00:00Z")

    def test_two_changes_at_once_are_both_in_the_list(self):
        self.busy()
        self.add(1)
        self.add(2)
        self.add(3)
        self.store().hold("SHOP-2", "x")
        for turn in (1, 2):
            for after in (False, True):
                self.store().resume("SHOP-1")
                self.store().block("SHOP-3", "SHOP-2")
                self.around_write(turn, lambda: self.store().unblock("SHOP-3", "SHOP-2"), after)
                self.store().hold("SHOP-1", "x")
                rows = {t["key"]: t for t in self.store().cached()["tickets"]}
                self.assertEqual((rows["SHOP-1"]["stage"], rows["SHOP-3"]["stage"]), ("on-hold", "can-start"))

    def test_what_a_change_means_for_other_tickets_is_in_the_list(self):
        for number in (1, 2):
            self.add(39 + number, labels=["epic"])
        self.add(1, parent=1)
        self.add(2, blocked_by=[3])
        self.busy()
        self.store().edit("SHOP-1", epic="SHOP-41")
        self.assertEqual([epic["order"] for epic in self.store().cached()["epics"]], [[], ["SHOP-1"]])
        self.store().edit("SHOP-1", epic="none")
        self.assertEqual([epic["order"] for epic in self.store().cached()["epics"]], [[], []])
        self.store().move("SHOP-1", "merged")
        rows = {t["key"]: t for t in self.store().cached()["tickets"]}
        self.assertEqual((rows["SHOP-1"]["stage"], rows["SHOP-2"]["stage"]), ("merged", "can-start"))

    def test_a_change_refreshes_the_list(self):
        self.add(1)
        self.store().hold("SHOP-1", "x")
        self.assertEqual(self.store().cached()["tickets"][0]["stage"], "on-hold")

    def test_a_list_that_cannot_be_saved_does_not_hide_the_change(self):
        self.add(1)
        with mock.patch("runtime.atomic_json", side_effect=PermissionError("denied")):
            got = self.store().hold("SHOP-1", "x")
        self.assertEqual(got.tickets[0]["stage"], "on-hold")
        self.assertIn("could not be saved", got.message)

    def test_activity(self):
        self.add(1)
        self.add(12)
        self.store().claim("SHOP-1", "r1")
        self.world.add_branch("ticket/SHOP-1-cart", "2027-01-02T10:00:00Z")
        self.world.add_branch("ticket/SHOP-12-other", "2027-01-05T10:00:00Z")
        ours = self.world.add_pull("[SHOP-1] Cart", "ticket/SHOP-1-cart", updated="2027-01-01T10:00:00Z")
        self.world.add_pull("Not ours", "ticket/SHOP-1-cart", updated="2027-01-06T10:00:00Z", fork=True)
        before = len(self.world.calls)
        got = self.row("SHOP-1")
        self.assertEqual(len(self.world.calls) - before, 4)     # issues, claims, the claim, activity
        self.assertEqual((got["prs"], got["last_activity"]),
                         (["https://github.com/dana/shop/pull/%d" % ours], "2027-01-02T10:00:00Z"))

    def code_apart(self, origin="git@github.com:dana/code.git"):
        """The tickets stay in dana/shop; this is the World of the repository with the code."""
        code = fake_github.World(self.folder / "code.json", repo="dana/code")
        self.world.others = {"dana/code": str(code.path)}
        subprocess.run(["git", "-C", str(self.root), "remote", "add", "origin", origin], check=True)
        return code

    def test_work_in_another_repository_than_the_tickets(self):
        code = self.code_apart()
        self.add(1)
        self.add(2)
        self.store().claim("SHOP-1", "r1")
        named, found = ("https://github.com/dana/code/pull/%d" % n for n in (77, 1))
        self.store().comment("SHOP-1", "pr", "r1", "Pull request: " + named)
        self.store().comment("SHOP-2", "pr", "r1", "https://github.com/dana/other/pull/5")
        code.add_pull("[SHOP-1] Cart", "ticket/SHOP-1-cart", updated="2027-01-01T10:00:00Z")
        code.add_branch("ticket/SHOP-1-cart", "2027-01-02T10:00:00Z")
        self.world.add_branch("ticket/SHOP-1-cart", "2027-01-09T10:00:00Z")
        before = len(self.world.calls), len(code.calls)
        got = self.row("SHOP-1")
        self.assertEqual((got["prs"], got["last_activity"]), ([named, found], "2027-01-02T10:00:00Z"))
        self.assertEqual((len(self.world.calls) - before[0], len(code.calls) - before[1]), (4, 1))
        self.assertEqual(self.row("SHOP-2")["prs"], [])
        merged = code.add_pull("Old", "ticket/SHOP-1-old", merged="a" * 40)
        self.assertEqual((merged, self.store().merged_heads("ticket/SHOP-1-old", "main"), code.writes), (2, ["a" * 40], []))

    def test_no_access_to_the_code_leaves_the_list(self):
        code = self.code_apart()
        self.add(1)
        self.store().claim("SHOP-1", "r1")
        link = "https://github.com/dana/code/pull/77"
        self.store().comment("SHOP-1", "pr", "r1", link)
        code.refuse(403, "Resource not accessible")
        self.assertEqual(self.row("SHOP-1")["prs"], [link])
        code.refuse(404, "Not Found")
        with self.assertRaisesRegex(Refused, "dana/code"):
            self.store().merged_heads("ticket/SHOP-1-cart", "main")
        self.world.others = {}      # GitHub: "Could not resolve to a Repository"
        self.assertEqual((self.row("SHOP-1")["prs"], self.stage("SHOP-1")), ([link], "in-progress"))

    def test_one_repository_is_asked_as_before(self):
        """An origin in other letters, one that is not on GitHub, and the old name of a repository that was renamed."""
        self.add(1)
        self.store().claim("SHOP-1", "r1")
        link = "https://github.com/dana/shop/pull/77"
        self.store().comment("SHOP-1", "pr", "r1", link)
        subprocess.run(["git", "-C", str(self.root), "remote", "add", "origin", "x"], check=True)
        for origin in ("https://github.com/Dana/Shop.git", "../shop.git", "https://github.com/dana/old-shop.git"):
            with self.subTest(origin):
                subprocess.run(["git", "-C", str(self.root), "remote", "set-url", "origin", origin], check=True)
                before = len(self.world.calls)
                self.assertEqual(self.row("SHOP-1")["prs"], [link])
                self.assertEqual(len(self.world.calls) - before, 4)

    def test_activity_of_a_claim_without_the_label(self):
        self.world.page_size = 2
        number = self.add(1)
        self.store().claim("SHOP-1", "r1")
        with self.world.edit() as state:
            state["issues"][str(number)]["labels"] = []
        self.world.add_branch("ticket/SHOP-1-cart", "2027-01-02T10:00:00Z")
        self.world.add_comment(number, "Hello")
        link = "https://github.com/dana/shop/pull/77"
        self.store().comment("SHOP-1", "pr", "r1", link)
        got = self.row("SHOP-1")
        self.assertEqual((got["stage"], got["under_way"], got["prs"], got["last_activity"]),
                         ("can-start", True, [link], "2027-01-02T10:00:00Z"))

    def test_work_beyond_the_first_page_of_comments(self):
        self.world.page_size = 2
        number = self.add(1)
        self.store().claim("SHOP-1", "r1")
        self.world.add_comment(number, "Hello")
        link = "https://github.com/dana/shop/pull/77"
        self.store().comment("SHOP-1", "pr", "r1", link)
        self.assertEqual(self.row("SHOP-1")["prs"], [link])

    def test_show(self):
        number = self.add(1, BODY + "\n\n## On hold\n\nWait", labels=["on hold"])
        self.world.add_comment(number, "Please hurry", user="mila")
        self.store().note("SHOP-1", "Dana called")
        got = self.store().show("SHOP-1")
        self.assertEqual((got["ticket"]["key"], got["text"]["body"]), ("SHOP-1", BODY))
        self.assertEqual(got["text"]["sections"]["Requirements"], "A cart.")
        self.assertEqual([(c["by"], c["kind"], c["text"]) for c in got["text"]["comments"]][1:],
                         [("mila", "", "Please hurry"), ("dana", "note", "Dana called")])

    def test_from_a_worktree(self):
        git = lambda *args: self.real_run(["git", "-C", str(self.root), "-c", "user.name=d", "-c", "user.email=d@example.com",
                                           *args], check=True, capture_output=True)
        git("commit", "-q", "--allow-empty", "-m", "x")
        git("worktree", "add", "-q", str(self.folder / "tree"))
        there = Store(self.folder / "tree", now=lambda: NOW)
        self.assertEqual((there.root, there.me), (self.root, Store(self.root).me))

    def test_a_project_that_was_not_set_up(self):
        (self.root / ".claude/notion-dev.config.json").write_text('{"project": {"key": "SHOP"}}', encoding="utf-8")
        self.refused(self.store, "/notion-dev:setup")

    def test_github_refuses(self):
        self.world.refuse(404, "Not Found", kind="NOT_FOUND")
        with self.assertRaises(Refused) as caught:
            self.store().load()
        self.assertIn("dana/shop", str(caught.exception))

    def test_one_broken_ticket(self):
        self.add(1)
        self.add(2)
        real = model.parse
        def broken(nodes, *rest):
            nodes[0].update(blockedBy=None)
            return real(nodes, *rest)
        with mock.patch.object(model, "parse", broken):
            self.assertEqual(self.store().hold("SHOP-2", "x").tickets[0]["stage"], "on-hold")
            self.refused(lambda: self.store().accept("SHOP-1"), "could not be read")
            self.refused(lambda: self.store().move("SHOP-1", "merged"), "could not be read")


if __name__ == "__main__":
    unittest.main()
