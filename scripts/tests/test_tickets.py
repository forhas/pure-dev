"""tickets.py: the words of the command line, `rpc` and the launchers, against fake_github."""
import argparse
import contextlib
import io
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import test_ticket_store as stores
import drafts
import ticket_model as model
from ticket_store import Refused, Result, Store
import tickets

PLUGIN = stores.ROOT / "plugins/notion-dev"
BASH = shutil.which("bash") or "bash"       # on Windows a bare "bash" can be the WSL launcher
ROW = {"key": "SHOP-1", "number": 1, "url": "https://github.com/dana/shop/issues/1"}


def run(*argv, stdin=b""):
    """(exit code, stdout, stderr) of the command."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin))), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        try:
            code = tickets.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Shop(stores.Base):
    def setUp(self):
        super().setUp()
        self.at(self.root)

    def at(self, folder):
        patch = mock.patch.object(os, "getcwd", lambda: str(folder))
        patch.start()
        self.addCleanup(patch.stop)

    def json(self, *argv, code=0, **more):
        got, out, err = run(*argv, "--json", **more)
        self.assertEqual((got, err), (code, ""), out)
        return json.loads(out)

    def rpc(self, op, **args):
        code, out, err = run("rpc", stdin=json.dumps({"version": 1, "op": op, "args": args}).encode("utf-8"))
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)


class MappingTests(unittest.TestCase):
    """What each command line hands to the store."""

    def call(self, *argv, stdin=b""):
        with mock.patch.object(tickets, "Store") as made:
            store = made.return_value
            for name in tickets.CHANGES:
                getattr(store, name).return_value = Result(True, "SHOP-1 can start.", [ROW], None)
            code, _, err = run(*argv, stdin=stdin)
        self.assertEqual((code, err), (0, ""))
        (name, args, named), = store.method_calls
        self.assertEqual(args, ())
        return name, named

    def test_each_command(self):
        for line, name, args in (
                ("edit SHOP-1 --title T --type bug --epic none --seen s", "edit",
                 {"title": "T", "type": "bug", "epic": "none", "seen": "s"}),
                ("accept SHOP-1 --epic SHOP-4 --seen s", "accept", {"epic": "SHOP-4", "seen": "s"}),
                ("accept SHOP-1", "accept", {}),
                ("move SHOP-1 ready --reason R --seen s", "move", {"to": "ready", "reason": "R", "seen": "s"}),
                ("close-epic SHOP-1 --open-tickets keep", "close_epic", {"open_tickets": "keep"}),
                ("hold SHOP-1 --reason R", "hold", {"reason": "R"}),
                ("resume SHOP-1", "resume", {}),
                ("block SHOP-1 --by SHOP-2 SHOP-3 --by SHOP-4", "block", {"by": ["SHOP-2", "SHOP-3", "SHOP-4"]}),
                ("unblock SHOP-1 --by SHOP-2", "unblock", {"by": ["SHOP-2"]}),
                ("order SHOP-1 --before SHOP-2", "order", {"before": "SHOP-2"}),
                ("order SHOP-1 --after SHOP-2", "order", {"after": "SHOP-2"}),
                ("order SHOP-1 --pin", "order", {"pin": True}),
                ("order SHOP-1 --unpin", "order", {"pin": False}),
                ("note SHOP-1 --text T", "note", {"text": "T"})):
            with self.subTest(line):
                self.assertEqual(self.call(*line.split()), (name, dict(args, key="SHOP-1")))
        self.assertEqual(self.call("deliver", "SHOP-1", "SHOP-2", "--release", "1.4", "--note", "N"),
                         ("deliver", {"keys": ["SHOP-1", "SHOP-2"], "release": "1.4", "note": "N"}))

    def test_create(self):
        line = ("create", "--title", "/cart", "--type", "bug", "--epic", "SHOP-4", "--waits-for", "SHOP-2", "SHOP-3",
                "--to-decide", "--body-file", "-")
        name, args = self.call(*line, "--once", "abc", stdin=b"text")
        self.assertEqual((name, args), ("create", {
            "title": "/cart", "type": "bug", "epic": "SHOP-4", "waits_for": ["SHOP-2", "SHOP-3"], "to_decide": True,
            "once": "abc", "body": "text"}))
        made = [self.call(*line, stdin=b"text")[1]["once"] for _ in range(2)]
        self.assertRegex(made[0], "^[0-9a-f]{32}$")
        self.assertNotEqual(made[0], made[1])

    def test_stdin_is_utf8_with_plain_line_ends(self):
        for raw in ("עגלה\r\nשורה\n".encode("utf-8"), b"\xef\xbb\xbf" + "עגלה\r\nשורה\r\n".encode("utf-8")):
            self.assertEqual(self.call("edit", "SHOP-1", "--body-file", "-", stdin=raw)[1]["body"], "עגלה\nשורה\n")
            self.assertEqual(self.call("note", "SHOP-1", "--text-file", "-", stdin=raw)[1]["text"], "עגלה\nשורה\n")

    def test_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "my text.md"
            path.write_bytes("עגלה\r\n".encode("utf-8"))
            self.assertEqual(self.call("edit", "SHOP-1", "--body-file", str(path))[1]["body"], "עגלה\n")

    def test_a_path_from_git_bash(self):
        done = subprocess.CompletedProcess([], 0, "C:/Users/dana/a b.md\n", "")
        with mock.patch.object(subprocess, "run", return_value=done) as asked:
            self.assertEqual(tickets.native("/c/Users/dana/a b.md", windows=True), "C:/Users/dana/a b.md")
            self.assertEqual(asked.call_args[0][0], ["cygpath", "-m", "/c/Users/dana/a b.md"])
            self.assertEqual(tickets.native("a b.md", windows=True), "a b.md")
            self.assertEqual(tickets.native("/tmp/a", windows=False), "/tmp/a")
            self.assertEqual(asked.call_count, 1)

    def test_a_wrong_command_line_never_exits_2(self):
        with mock.patch.object(tickets, "Store") as made:
            for argv, part in ((("list", "--stage", "soon"), "soon"), (("order", "SHOP-1"), "--pin"), ((), "<command>"),
                               (("create", "--title", "T", "--type", "bug"), "--body-file"),
                               (("note", "SHOP-1", "--text-file", "/no/such file"), "cannot read"),
                               (("edit", "SHOP-1"), "--title"), (("edit", "SHOP-1", "--seen", "s"), "--title"),
                               (("hold", "SHOP-1"), "--reason"), (("order", "SHOP-1", "--pin", "--unpin"), "not allowed")):
                code, out, err = run(*argv)
                self.assertEqual((code, out), (1, ""), argv)
                self.assertIn(part, err)
            code, _, err = run("note", "SHOP-1", "--text-file", "-", stdin=b"\xff\xfe")
            self.assertEqual((code, "UTF-8" in err), (1, True))
        made.assert_not_called()

    def test_every_help_prints(self):
        actions, = [a for a in tickets.parser()._actions if isinstance(a, argparse._SubParsersAction)]
        for name in actions.choices:
            code, out, _ = run(name, "--help")
            self.assertEqual((code, "usage: tickets " + name in out), (0, True))


class ReadingTests(Shop):
    def test_list_filters_combine(self):
        self.add(40, labels=["epic"])
        for key, more in ((1, {}), (2, {}), (3, {"state": "closed"}), (4, {"state": "closed"})):
            self.add(key, **more)
        for key in ("SHOP-1", "SHOP-3"):
            self.store().edit(key, epic="SHOP-40")
        keys = lambda *argv: [row["key"] for row in self.json("list", *argv)["board"]["tickets"]]
        self.assertEqual(keys(), ["SHOP-1", "SHOP-2", "SHOP-3", "SHOP-4", "SHOP-40"])
        self.assertEqual(keys("--epic", "shop-40"), ["SHOP-1", "SHOP-3"])
        self.assertEqual(keys("--not-delivered"), ["SHOP-3", "SHOP-4"])
        self.assertEqual(keys("--not-delivered", "--epic", "SHOP-40"), ["SHOP-3"])
        self.assertEqual(keys("--stage", "can-start", "--epic", "SHOP-40"), ["SHOP-1"])
        self.assertEqual(keys("--stage", "can-start", "--not-delivered"), [])
        code, out, _ = run("list")
        self.assertEqual((code, [row.split()[0] for row in out.splitlines()]), (0, ["SHOP-1", "SHOP-2", "SHOP-40", "2"]))
        code, out, _ = run("list", "--all")
        self.assertEqual((code, [row.split()[0] for row in out.splitlines()]), (0, keys()))
        self.assertIn("SHOP-3", run("list", "--epic", "SHOP-40")[1])
        self.assertEqual(run("list", "--stage", "blocked")[1].splitlines()[0], "No tickets.")
        # A filtered look saves the whole list.
        self.assertEqual(len(Store(self.root).cached()["tickets"]), 5)

    def test_show_names_what_edit_accept_and_move_take_back(self):
        self.add(1)
        shown = self.store().show("SHOP-1")
        code, out, _ = run("show", "SHOP-1")
        self.assertEqual(code, 0)
        self.assertIn("\nseen for edit: %s\n" % shown["text"]["seen"], out)
        self.assertIn("\nseen for accept and move: %s\n" % shown["ticket"]["text_sha"], out)
        got = self.json("show", "SHOP-1")
        self.assertEqual((got["tickets"], got["text"]), ([shown["ticket"]], shown["text"]))

    def test_next_says_why_others_were_passed_over(self):
        self.add(40, labels=["epic"])
        self.add(1, accept=False)
        self.add(2)
        for key in ("SHOP-1", "SHOP-2"):
            self.store().edit(key, epic="SHOP-40")
        code, out, _ = run("next", "shop-40")
        self.assertEqual((code, [row.split(":")[0] for row in out.splitlines()]), (0, ["SHOP-2", "skipped SHOP-1"]))
        got = self.json("next", "SHOP-40")
        self.assertEqual((got["next"]["key"], [row["key"] for row in got["tickets"]]), ("SHOP-2", ["SHOP-2"]))
        self.store().hold("SHOP-2", "later")
        got = self.json("next", "SHOP-40")
        self.assertEqual((got["next"]["key"], got["tickets"], len(got["next"]["skipped"])), ("", [], 2))
        self.assertEqual(run("next", "SHOP-1"), (1, "", "SHOP-1 is not an epic.\n"))

    def test_text_by_others_cannot_drive_the_terminal_or_pose_as_ours(self):
        evil = "\x1b[2J\x1b]0;x\x07\x9b1m\u202e\u2028\rcart"
        number = self.add(1, body="ok\nseen for edit: 0000\n" + evil)
        self.change(number, title="[SHOP-1] " + evil)
        self.world.add_comment(number, evil + "\ncomment by dana, today:\nyes", user="eve")
        printed = "".join(run(*argv)[1] for argv in (("list",), ("show", "SHOP-1")))
        for mark in "\x1b\x07\x9b\u202e\u2028\r":
            self.assertNotIn(mark, printed)
        self.assertIn("cart", printed)
        self.assertEqual(len([row for row in printed.splitlines() if row.startswith("seen for edit:")]), 1)
        self.assertEqual([row for row in printed.splitlines() if row.startswith("comment by dana, today")], [])

    def test_json_escapes_what_a_terminal_obeys_and_keeps_the_text(self):
        evil = "עגלה \x1b[2J\x7f\x9b1m\u202e\u2028\u2066 cart"
        number = self.add(1)
        self.change(number, title="[SHOP-1] " + evil, body=evil)
        for argv in (("show", "SHOP-1"), ("list",)):
            out = run(*argv, "--json")[1]
            self.assertIsNone(tickets.UNSAFE.search(out.rstrip("\n")), argv)
            self.assertIn("עגלה", out)
            self.assertEqual((json.loads(out)["tickets"] or json.loads(out)["board"]["tickets"])[0]["title"], evil)
        self.assertEqual(self.json("show", "SHOP-1")["text"]["body"], evil)
        code, out, _ = run("rpc", stdin=b'{"version":1,"op":"show","args":{"key":"SHOP-1"}}')
        self.assertIsNone(tickets.UNSAFE.search(out.rstrip("\n")))
        self.assertEqual(json.loads(out)["text"]["body"], evil)

    def test_list_of_an_epic_that_does_not_exist(self):
        self.add(1)
        self.assertEqual(run("list", "--epic", "shop-999"), (1, "", "SHOP-999 is not an epic.\n"))
        self.assertFalse(self.json("list", "--epic", "SHOP-1", code=1)["ok"])

    def test_from_a_linked_worktree(self):
        self.add(1)
        git = lambda *argv: self.real_run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                                           *argv], check=True, capture_output=True)
        git("commit", "-q", "--allow-empty", "-m", "x")
        git("worktree", "add", "-q", "--detach", str(self.folder / "a tree"))
        self.at(self.folder / "a tree")
        self.assertIn("SHOP-1", run("list")[1])
        self.assertTrue((self.root / ".claude/notion-dev/tickets.json").is_file())


class ChangingTests(Shop):
    def test_seen_guards_accept_move_and_edit(self):
        number = self.add(1, accept=False)
        shown = self.json("show", "SHOP-1")
        old, seen = shown["tickets"][0]["text_sha"], shown["text"]["seen"]
        self.change(number, body="Something else")
        for argv in (("accept", "SHOP-1", "--seen", old), ("move", "SHOP-1", "ready", "--seen", old),
                     ("edit", "SHOP-1", "--title", "New", "--seen", seen)):
            code, out, err = run(*argv)
            self.assertEqual((code, out), (1, ""), argv)
            self.assertIn("changed since", err.splitlines()[0])
            self.assertIn("  Something else", err)
            self.assertIn("\nseen for edit: ", err)
        self.assertEqual([w for w in self.world.writes], [])
        self.assertEqual(run("accept", "SHOP-1", "--seen", self.json("show", "SHOP-1")["tickets"][0]["text_sha"])[0], 0)

    def test_a_refusal_is_one_sentence(self):
        self.add(1)
        code, out, err = run("deliver", "SHOP-1", "--release", "1.4")
        self.assertEqual((code, out, err.count("\n")), (1, "", 1))
        self.assertIn("only merged tickets", err)
        got = self.json("deliver", "SHOP-1", "--release", "1.4", code=1)
        self.assertEqual((got["ok"], got["message"] + "\n"), (False, err))

    def test_github_not_available(self):
        self.world.signed_out = True
        code, out, err = run("list")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("gh auth login", err)

    def test_a_project_without_tickets_names_the_move(self):
        (self.root / ".claude/notion-dev.config.json").write_text('{"project": {"key": "SHOP"}}', encoding="utf-8")
        code, _, err = run("list")
        self.assertEqual(code, 1)
        self.assertIn("/notion-dev:setup --from-notion", err)

    def test_a_create_with_an_unknown_outcome_names_the_id_to_repeat_it_with(self):
        line = ("create", "--title", "Cart", "--type", "bug", "--body-file", "-")
        self.alive = 1      # the issue is made, then the connection is gone
        code, _, err = run(*line, stdin=b"text")
        self.assertEqual(code, 2)
        once = stores.re.search(r"--once ([0-9a-f]{32})", err).group(1)
        self.alive = None
        code, out, _ = run(*line, "--once", once, stdin=b"text")
        self.assertEqual((code, len(self.world.load()["issues"])), (0, 1))
        self.assertIn("SHOP-1 can start.\nhttps://github.com/dana/shop/issues/1\n", out)

    def test_a_failure_of_ours_is_no_refusal(self):
        self.add(1)
        broken = mock.patch.object(Store, "load", side_effect=KeyError("x"))
        with broken:
            code, out, err = run("list")
            self.assertEqual((code, out, err), (3, "", tickets.FAILED + "\n"))
            self.assertNotIn("KeyError", out + err)
            got = self.json("list", code=3)
            self.assertEqual((got["ok"], got["message"] + "\n"), (False, err))
            with mock.patch.dict(os.environ, NOTION_DEV_DEBUG="1"):
                self.assertIn("Traceback", run("list")[2])
                self.assertIn("(KeyError: 'x')", run("list")[2])
        with mock.patch.object(tickets, "line_of", side_effect=TypeError("y")):
            self.assertEqual(run("list"), (3, "", tickets.FAILED + "\n"))
        with mock.patch.object(tickets, "launcher", side_effect=TypeError("y")):
            self.assertEqual(run("install-launcher", "--dir", str(self.folder))[0], 3)

    def test_a_create_that_fails_after_it_wrote_names_the_id(self):
        with mock.patch.object(Store, "_settle", side_effect=KeyError("x")):
            code, _, err = run("create", "--title", "Cart", "--type", "bug", "--body-file", "-", stdin=b"text")
        self.assertEqual((code, "--once" in err, len(self.world.load()["issues"])), (3, True, 1))

    def test_a_create_refused_before_it_wrote_names_no_id(self):
        code, _, err = run("create", "--title", "Cart", "--type", "wish", "--body-file", "-", stdin=b"text")
        self.assertEqual((code, "--once" in err), (1, False))


class MakeTests(Shop):
    """`tickets make`: an agreed plan becomes tickets, also when it takes several tries."""

    def plan(self, **changes):
        text = lambda what: "## Requirements\n\n%s\n\n## Acceptance criteria\n\n- [ ] It does" % what
        return {"epic": {"title": "Receipts", "text": "## Goal\n\nA receipt for every sale.\n\n## Context\n\nDana asked.",
                         "done_when": [1, 3, "Dana signs the text"]},
                "tickets": [{"title": "Print \"$(id)\" `x`", "type": "feature", "text": text("Print it.")},
                            {"title": "Try printers", "type": "research", "text": text("Try them."), "waits_for": ["SHOP-1"]},
                            {"title": "Choose one", "type": "research", "text": text("Choose."), "waits_for": [1, 2]}], **changes}

    def make(self, plan, code=0):
        return self.json("make", "--plan", "-", stdin=json.dumps(plan).encode("utf-8"), code=code)

    def waiting(self):
        return self.json("make")["plans"]

    def check_shop(self, epic):
        """Everything of `plan()` is there once and right."""
        issues = self.world.load()["issues"]
        self.assertEqual([issue["title"] for issue in issues.values()], [
            "[SHOP-1] Cart", "[SHOP-2] Receipts", '[SHOP-3] Print "$(id)" `x`', "[SHOP-4] Try printers", "[SHOP-5] Choose one"])
        self.assertEqual(self.world.issue(epic)["sub_issues"], [3, 4, 5])
        self.assertEqual([self.world.issue(n)["blocked_by"] for n in (3, 4, 5)], [[], [1], [3, 4]])
        for number in range(2, 6):
            self.assertEqual([model.marked(c["body"])[0] for c in self.world.issue(number)["comments"]], ["accept"], number)
        body = self.world.issue(epic)["body"]
        self.assertIn("Done when:\n- [SHOP-3] resolved\n- [SHOP-5] verdict recorded\n- external: Dana signs the text — open\n\n## Context", body)
        self.assertEqual({row["accepted"] for row in self.json("list")["board"]["tickets"][1:]}, {"yes"})

    def test_an_epic_with_its_tickets(self):
        self.add(1)
        got = self.make(self.plan())
        self.assertEqual([row["key"] for row in got["tickets"]], ["SHOP-2", "SHOP-3", "SHOP-4", "SHOP-5"])
        self.check_shop(2)
        self.assertEqual(self.waiting(), [])

    def test_a_stop_after_any_write_is_finished_by_a_new_session(self):
        self.add(1)
        self.make(self.plan())
        writes = len(self.world.load()["writes"])
        self.assertGreater(writes, 12)
        for stop in range(1, writes):
            with self.subTest(stop=stop):
                self.fresh()
                self.add(1)
                self.alive = stop
                answered = self.make(self.plan(), code=2)
                self.alive = None
                (plan,) = self.waiting()
                self.assertIn("tickets make --finish " + plan["id"], answered["message"])
                self.assertEqual((plan["title"], plan["of"]), ("Receipts", 4))
                there = {issue["title"].split("]")[0][1:] for issue in self.world.load()["issues"].values()} - {"SHOP-1"}
                self.assertEqual(len(there - set(plan["made"])), bool(plan["maybe"]))      # never a silent one
                self.assertEqual("may be there" in answered["message"], bool(plan["maybe"]))
                got = self.json("make", "--finish", plan["id"])
                self.assertEqual([row["key"] for row in got["tickets"]], ["SHOP-2", "SHOP-3", "SHOP-4", "SHOP-5"])
                self.check_shop(2)
                self.assertEqual(self.waiting(), [])

    def test_the_same_plan_again_makes_nothing_twice(self):
        self.add(1)
        self.make(self.plan())
        before = self.world.load()["writes"]
        self.assertEqual(len(self.make(self.plan())["tickets"]), 4)
        self.assertEqual(self.world.load()["writes"], before)
        self.fresh()
        self.stopped()
        self.json("make", "--finish", self.waiting()[0]["id"])      # finished by another session
        before = self.world.load()["writes"]
        self.make(self.plan())
        self.assertEqual(self.world.load()["writes"], before)
        self.assertEqual(self.waiting(), [])

    def test_without_a_connection_the_plan_is_kept(self):
        self.add(1)
        self.alive = 0
        self.make(self.plan(), code=2)
        (plan,) = self.waiting()
        self.assertEqual(plan["made"], [])
        self.alive = None
        self.json("make", "--finish", plan["id"])
        self.check_shop(2)

    def test_drop(self):
        self.add(1)
        self.alive = 4
        self.make(self.plan(), code=2)
        self.alive = None
        (plan,) = self.waiting()
        self.assertEqual(plan["made"], ["SHOP-2"])
        code, out, _ = run("make")
        self.assertEqual((code, out.count("\n")), (0, 1))
        for part in (plan["id"], "Receipts", "1 of 4", "SHOP-2"): self.assertIn(part, out)
        self.assertIn("SHOP-2", self.json("make", "--drop", plan["id"])["message"])
        self.assertEqual(self.waiting(), [])
        for ident in (plan["id"], "../tickets", ""):
            self.assertIn("no unfinished", self.json("make", "--finish", ident, code=1)["message"])

    def test_tickets_of_an_epic_that_is_there(self):
        epic = self.add(1, labels=["epic"])
        for number in (2, 3):
            self.add(number, parent=epic)
        plan = {"epic": "SHOP-1", "tickets": [dict(ticket, waits_for=[], before="SHOP-3") for ticket in self.plan()["tickets"][:2]]}
        self.make(plan)
        self.assertEqual(self.world.issue(epic)["sub_issues"], [2, 4, 5, 3])
        self.json("order", "SHOP-5", "--after", "SHOP-3")
        self.change(epic, state="closed", state_reason="completed")
        before = self.world.load()["writes"]
        self.assertEqual([row["key"] for row in self.make(plan)["tickets"]], ["SHOP-4", "SHOP-5"])      # finished long ago
        self.assertEqual(self.world.load()["writes"], before)
        self.make({"tickets": [{"title": "Alone", "type": "bug", "text": "It breaks."}]})
        self.assertEqual(self.world.issue(6)["title"], "[SHOP-6] Alone")

    def test_a_plan_with_a_mistake_makes_nothing(self):
        self.add(1)
        self.add(2, labels=["epic"], state="closed")
        self.add(3, labels=["epic"])
        epic, one = self.plan()["epic"], self.plan()["tickets"][0]
        for changes, part in (
                ({"tickets": []}, "at least one"), ({"order": [1]}, "order"), ({"tickets": [dict(one, body="x")]}, "body"),
                ({"tickets": [dict(one, title=" ")]}, "title"), ({"tickets": [dict(one, title="[SHOP-7] A")]}, "number"),
                ({"tickets": [dict(one, type="epic")]}, "epic"), ({"tickets": [dict(one, type="story")]}, "story"),
                ({"tickets": [dict(one, text=" ")]}, "text"), ({"tickets": [dict(one, text="x" * 65530)]}, "65,536"),
                ({"tickets": [dict(one, waits_for=[1])]}, "after"), ({"tickets": [dict(one, waits_for=["SHOP-9"])], "epic": None}, "no ticket SHOP-9"),
                ({"tickets": [dict(one, waits_for="SHOP-1")]}, "waits_for"), ({"tickets": [dict(one, waits_for=[True])]}, "waits_for"),
                ({"tickets": [dict(one, before="SHOP-1")]}, "before"), ({"tickets": [dict(one, before="SHOP-1")], "epic": "SHOP-3"}, "SHOP-1 is not in SHOP-3"),
                ({"tickets": [one], "epic": "SHOP-2"}, "SHOP-2 is done"), ({"tickets": [one], "epic": "SHOP-9"}, "no ticket SHOP-9"),
                ({"epic": dict(epic, done_when=["Dana signs"])}, "done_when"), ({"epic": dict(epic, done_when=[4])}, "done_when"),
                ({"epic": dict(epic, done_when=[1, "a\n- b"])}, "done_when"), ({"epic": dict(epic, text="Sell.")}, "Goal"),
                ({"epic": dict(epic, text="## Goal\n\nX\n\nDone when:\n- [SHOP-1] resolved")}, "done_when"),
                ({"epic": 7}, "epic"), ({"tickets": [one] * 101}, "100")):
            with self.subTest(changes=str(changes)[:80]):
                message = self.make(self.plan(**changes), code=1)["message"]
                self.assertIn(part, message)
                self.assertIn("Nothing was made: correct the plan and run it again.", message)
                self.assertNotIn("--finish", message)
                self.assertEqual(self.waiting(), [])
        code, _, err = run("make", "--plan", "-", stdin=b"{")
        self.assertEqual(code, 1)
        self.assertIn("JSON", err)
        self.assertEqual(self.world.load()["writes"], [])

    def test_what_a_person_changed_meanwhile_stays(self):
        self.add(1)
        self.make(self.plan())
        writes = len(self.world.load()["writes"])
        self.fresh()
        self.add(1)
        self.alive = writes - 3         # the list is not there yet
        self.make(self.plan(), code=2)
        self.alive = None
        self.assertNotIn("Done when:", self.world.issue(2)["body"])
        self.json("edit", "SHOP-2", "--body-file", "-", stdin=b"## Goal\n\nLess.\n\nDone when:\n- [SHOP-3] resolved")
        self.json("make", "--finish", self.waiting()[0]["id"])
        self.assertIn("Less.", self.world.issue(2)["body"])
        self.assertNotIn("SHOP-5", self.world.issue(2)["body"])

    def stopped(self, writes=3):
        """The epic is made, and nothing else."""
        self.add(1)
        self.alive = writes
        self.make(self.plan(), code=2)
        self.alive = None
        return self.waiting()[0]

    def test_a_changed_plan_does_not_start_the_same_work_again(self):
        held = self.stopped()
        self.assertEqual(held["made"], ["SHOP-2"])
        before = self.world.load()["writes"]
        changed = self.plan()
        changed["tickets"][2]["title"] = "Choose a printer"
        for plan in (changed, {"tickets": [dict(self.plan()["tickets"][1], title=" try  PRINTERS")]}):
            message = self.make(plan, code=1)["message"]
            for part in ("Receipts", "SHOP-2", "--finish " + held["id"], "--drop " + held["id"]): self.assertIn(part, message)
        self.assertEqual(self.world.load()["writes"], before)
        self.make({"tickets": [{"title": "Alone", "type": "bug", "text": "It breaks."}]})      # other work goes on
        self.assertEqual([one["id"] for one in self.waiting()], [held["id"]])

    def test_a_new_plan_is_compared_with_every_unfinished_one(self):
        self.stopped()
        self.alive = 1
        self.make({"tickets": [{"title": "Alone", "type": "bug", "text": "It breaks."}]}, code=2)
        self.alive = None
        ids = [one["id"] for one in self.waiting()]
        self.assertEqual(len(ids), 2)
        before = self.world.load()["writes"]
        both = {"tickets": [{"title": title, "type": "bug", "text": "Again."} for title in ("Try printers", "Alone")]}
        message = self.make(both, code=1)["message"]
        for ident in ids: self.assertIn("--finish " + ident, message)
        self.assertEqual(self.world.load()["writes"], before)

    def test_only_one_way_at_a_time(self):
        for ways in (("--finish", "x", "--plan", "-"), ("--drop", "x", "--plan", "-"), ("--finish", "x", "--drop", "x")):
            code, _, err = run("make", *ways, stdin=b"{}")
            self.assertEqual(code, 1)
            self.assertIn("not allowed with", err)

    def test_a_ticket_that_is_refused_halfway(self):
        held = self.stopped()
        self.change(1, title="Cart")        # SHOP-1, which ticket 2 waits for, is gone
        message = self.json("make", "--finish", held["id"], code=1)["message"]
        for part in ('Ticket 2 "Try printers"', "SHOP-1", "Made so far: SHOP-2, SHOP-3.", "--finish", "--drop"): self.assertIn(part, message)
        self.assertNotIn("may be there", message)
        self.json("make", "--drop", held["id"])
        self.make({"epic": "SHOP-2", "tickets": [dict(one, waits_for=[]) for one in self.plan()["tickets"][1:]]})
        self.assertEqual(self.world.issue(2)["sub_issues"], [3, 4, 5])
        # The list, in the form that new.md gives.
        text = (PLUGIN / "commands/new.md").read_text(encoding="utf-8")
        form = re.search(r"```text\n(Done when:\n.*?)```", text, re.S).group(1)
        for value in ("SHOP-3", "SHOP-5"): form = form.replace("<key>", value, 1)
        shown = self.json("show", "SHOP-2")["text"]
        body = model.with_section(shown["body"], "Goal", "A receipt.\n\n" + form.replace("<condition>", "Dana signs"))
        got = self.json("edit", "SHOP-2", "--seen", shown["seen"], "--body-file", "-", stdin=body.encode("utf-8"))
        self.assertNotIn("cannot be read", got["message"])
        items, errors = model.done_when(model.goal_lines(self.world.issue(2)["body"]))
        self.assertEqual(([(i.get("key"), i.get("required"), i.get("condition")) for i in items], errors), ([
            ("SHOP-3", "resolved", None), ("SHOP-5", "verdict recorded", None), (None, None, "Dana signs")], []))

    def test_a_first_write_that_is_refused_leaves_no_plan(self):
        self.add(1)
        self.around_write(1, lambda: self.world.refuse(403, "Must have write access"))
        message = self.make(self.plan(), code=1)["message"]
        self.assertIn("Nothing was made", message)
        self.assertNotIn("--finish", message)
        self.assertEqual(self.waiting(), [])

    def test_a_session_that_dies_while_a_ticket_is_made(self):
        self.add(1)
        with mock.patch.object(Store, "create", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.make(self.plan())
        (held,) = self.waiting()
        self.assertEqual((held["made"], held["maybe"]), ([], 'the epic "Receipts"'))
        self.assertIn("tickets list", run("make")[1])
        self.assertIn("tickets list", self.json("make", "--drop", held["id"])["message"])

    def test_a_plan_file_that_cannot_be_read_is_named(self):
        held = self.stopped()
        for name, text in (("aaaaaaaaaaaa", "{"), ("bbbbbbbbbbbb", '{"plan": {}}')):
            (drafts.folder(self.root) / (name + ".json")).write_text(text, encoding="utf-8")
        got = self.json("make")
        self.assertEqual([one["id"] for one in got["plans"]], [held["id"]])
        for part in ("aaaaaaaaaaaa.json", "bbbbbbbbbbbb.json"): self.assertIn(part, got["message"])
        self.json("make", "--finish", held["id"])
        self.check_shop(2)

    def test_half_a_character_is_refused(self):
        plan = self.plan()
        plan["tickets"][0]["text"] += "\ud83d"
        self.assertIn("character", self.make(plan, code=1)["message"])

    def test_a_ticket_cannot_wait_for_its_epic(self):
        self.add(1, labels=["epic"])
        got = self.make({"epic": "SHOP-1", "tickets": [
            self.plan()["tickets"][0], dict(self.plan()["tickets"][1], waits_for=["shop-1"])]}, code=1)
        self.assertIn('Ticket 2 "Try', got["message"])
        self.assertEqual(self.world.load()["writes"], [])       # seen before the first ticket
        self.assertIn("its own epic", got["message"])

    def test_two_sessions_do_not_make_at_once(self):
        self.add(1)
        with drafts.alone(drafts.folder(self.root)), mock.patch.object(drafts, "WAIT", 0.1):
            self.assertIn("Another session", self.make(self.plan(), code=1)["message"])
        self.assertEqual(len(self.world.load()["issues"]), 1)


class RpcTests(Shop):
    def test_a_malformed_request_is_answered(self):
        with mock.patch.object(tickets, "Store", side_effect=AssertionError("not asked")) as made:
            made.show = Store.show
            for name in tickets.CHANGES:
                setattr(made, name, getattr(Store, name))
            for body in (b"", b"\xff", b"[]", b'{"op":"list"}', b'{"version":2,"op":"list"}', b'{"version":1}',
                         b'{"version":1,"op":["list"]}',
                         b"[" * 200000, b'{"version":1,"op":"list","args":' + b"[" * 200000, b'{"version":1,"op":"claim","args":{"key":"SHOP-1","run":"x"}}',
                         b'{"version":1,"op":"load"}', b'{"version":1,"op":"list","args":[]}',
                         b'{"version":1,"op":"list","args":{"x":""}}', b'{"version":1,"op":"show"}',
                         b'{"version":1,"op":"show","args":{"key":1}}', b'{"version":1,"op":"show","args":{"key":"A","x":""}}',
                         b'{"version":1,"op":"block","args":{"key":"A","by":[1]}}',
                         b'{"version":1,"op":"order","args":{"key":"A","pin":"yes"}}'):
                code, out, err = run("rpc", stdin=body)
                got = json.loads(out)
                self.assertEqual((code, err, got["ok"]), (0, "", False), body)
                self.assertIn("cannot be read", got["message"], body)
                self.assertEqual(set(got), {"version", "ok", "message", "tickets", "board", "text", "undo", "unsure"})

    def test_list_and_show(self):
        self.add(1)
        got = self.rpc("list")
        self.assertEqual((got["ok"], got["board"], got["tickets"]), (True, Store(self.root).cached(), []))
        self.assertEqual(self.rpc("show", key="SHOP-1")["text"], self.store().show("SHOP-1")["text"])

    def test_the_last_list_when_github_is_not_available(self):
        self.add(1)
        board = self.rpc("list")["board"]
        self.world.signed_out = True
        got = self.rpc("list")
        self.assertEqual((got["ok"], got["board"]), (False, board))
        self.assertIn("gh auth login", got["message"])

    def test_a_refusal_carries_the_newer_text(self):
        number = self.add(1)
        seen = self.rpc("show", key="SHOP-1")["text"]["seen"]
        self.change(number, body="Something else")
        got = self.rpc("edit", key="SHOP-1", body="mine", seen=seen)
        self.assertEqual((got["ok"], got["text"]["body"]), (False, "Something else"))

    def test_a_failure_says_whether_the_change_may_have_been_made(self):
        number = self.add(1)
        seen = self.rpc("show", key="SHOP-1")["text"]["seen"]
        move = {"key": "SHOP-1", "to": "dropped"}
        self.alive = 1      # it is made, then the connection is gone
        lost = self.rpc("move", **move)
        self.assertEqual((lost["ok"], lost["unsure"]), (False, True), lost["message"])
        self.alive = 0      # nothing was sent
        self.assertEqual([self.rpc("move", **move)[k] for k in ("ok", "unsure")], [False, False])
        self.alive = None
        self.assertEqual([self.rpc("move", **move)[k] for k in ("ok", "unsure")], [True, False])
        self.change(number, body="Something else")
        self.assertEqual([self.rpc("edit", key="SHOP-1", body="mine", seen=seen)[k] for k in ("ok", "unsure")], [False, False])

    def test_an_undo_goes_back_as_it_came(self):
        self.add(40, labels=["epic"])
        for key in (1, 2):
            self.add(key)
            self.store().edit("SHOP-%d" % key, epic="SHOP-40")
        before = self.rpc("list")["board"]["tickets"]
        still = lambda rows: [{n: v for n, v in row.items() if n not in ("updated", "last_activity")} for row in rows]
        for op, args in (("move", {"key": "SHOP-1", "to": "dropped"}), ("edit", {"key": "SHOP-1", "title": "New"}),
                         ("hold", {"key": "SHOP-1", "reason": "later"}), ("block", {"key": "SHOP-1", "by": ["SHOP-2"]}),
                         ("order", {"key": "SHOP-1", "pin": True}), ("order", {"key": "SHOP-1", "after": "SHOP-2"}),
                         ("move", {"key": "SHOP-1", "to": "to-decide"})):
            with self.subTest(op=op, args=args):
                done = self.rpc(op, **args)
                self.assertTrue(done["ok"], done["message"])
                with mock.patch.object(tickets.Store, done["undo"]["op"], autospec=True,
                                       side_effect=getattr(Store, done["undo"]["op"])) as asked:
                    back = self.rpc(done["undo"]["op"], **done["undo"]["args"])
                self.assertEqual(asked.call_args[1], done["undo"]["args"])
                self.assertTrue(back["ok"], back["message"])
                self.assertEqual(still(self.rpc("list")["board"]["tickets"]), still(before))

    def test_a_create_without_an_id_that_may_repeat(self):
        self.alive = 1
        self.assertIn("--once", self.rpc("create", title="Cart", type="bug", body="text")["message"])
        self.fresh()
        self.alive = 1
        self.assertNotIn("--once", self.rpc("create", title="Cart", type="bug", body="text", once="abc")["message"])

    def test_a_failure_of_ours_is_an_answer_too(self):
        with mock.patch.object(Store, "load", side_effect=KeyError("x")):
            got = self.rpc("list")
        self.assertEqual((got["ok"], got["message"]), (False, tickets.FAILED))


class ListTests(Shop):
    def test_an_epic_whose_list_cannot_be_read(self):
        """The change is made, and the reply says what is wrong with it."""
        self.add(1, labels=["epic"])
        self.add(2)
        goal = "## Goal\n\nSell.\n\n"
        for rows, line in (('Done when:\n- [SHOP-2] resolved\n- "Cart" is resolved', '- "Cart" is resolved'),
                           ("Done when:\n- outside: Dana signs", "- outside: Dana signs"), ("Done when:", "Done when:"),
                           ("**Done when**\n- [SHOP-2] resolved", "**Done when**")):
            for got in (self.json("edit", "SHOP-1", "--body-file", "-", stdin=(goal + rows).encode("utf-8")),
                        self.rpc("create", title="Till", type="epic", body=goal + rows)):
                with self.subTest(rows=rows):
                    self.assertTrue(got["ok"])
                    for part in (line, "cannot be read", "- [<key>] resolved", "- external: <condition> — open"):
                        self.assertIn(part, got["message"])
            self.assertIn(rows.split("\n")[-1], self.world.issue(1)["body"])
        good = goal + "Done when:\n- [SHOP-2] resolved"
        for key, text in (("SHOP-1", good), ("SHOP-1", goal), ("SHOP-2", goal + "Done when:\n- soon")):     # SHOP-2 is no epic
            self.assertNotIn("cannot be read", self.rpc("edit", key=key, body=text)["message"])


class LauncherTests(Shop):
    def bash(self, script, *argv, **more):
        return self.real_run([BASH, Path(script).as_posix(), *argv], capture_output=True, cwd=str(self.root), **more)

    def test_the_plugin_command(self):
        self.add(1)
        title = "/עגלה & \"two\" $HOME"
        done = self.bash(PLUGIN / "bin/tickets", "create", "--title", title, "--type", "bug", "--body-file", "-",
                         input="שורה\r\n".encode("utf-8"))
        self.assertEqual((done.returncode, done.stderr), (0, b""), done)
        self.assertNotIn(b"\r", done.stdout)
        issue = self.world.issue(2)
        self.assertEqual((issue["title"], issue["body"].split("\n")[0]), ("[SHOP-2] " + title, "שורה"))
        self.assertIn(title, self.bash(PLUGIN / "bin/tickets", "list").stdout.decode("utf-8"))
        self.assertEqual(self.bash(PLUGIN / "bin/tickets", "resume", "SHOP-9").returncode, 1)

    def plugin(self, name, says):
        path = self.folder / "plugin cache's/notion-dev" / name / "bin/tickets"
        path.parent.mkdir(parents=True)
        path.write_bytes(('#!/usr/bin/env bash\necho %s "$#" "$1"\n' % says).encode("utf-8"))
        return path.parents[1]

    def said(self, path, *argv):
        done = self.bash(path, *argv)
        self.assertEqual(done.stderr, b"")
        return done.stdout.decode("utf-8").strip()

    def test_the_launcher_finds_the_newest_version(self):
        old = self.plugin("5.0.0", "old")
        folder = self.folder / "my bin"
        message = tickets.install_launcher(str(folder), old)
        self.assertIn("PATH", message)
        launcher = folder / "tickets"
        self.assertTrue(os.access(str(launcher), os.X_OK))
        self.assertNotIn(b"\r", launcher.read_bytes())
        self.assertEqual(self.said(launcher, "a b"), "old 1 a b")
        self.plugin("5.9.0", "nine")
        new = self.plugin("5.10.0", "ten")
        (self.folder / "plugin cache's/notion-dev/5.11.0").mkdir()      # an older plugin has no bin/
        self.plugin("tmp-12", "no")
        self.assertEqual(self.said(launcher, "x"), "ten 1 x")
        (new / ".orphaned_at").write_text("1")
        shutil.rmtree(str(old))
        self.assertEqual(self.said(launcher, "x"), "nine 1 x")
        shutil.rmtree(str(old.parent))
        done = self.bash(launcher, "list")
        self.assertEqual((done.returncode, done.stdout), (1, b""))
        self.assertIn(b"no installed version", done.stderr)

    def test_the_launcher_of_a_checkout(self):
        root = self.plugin("work", "here")
        tickets.install_launcher(str(self.folder / "bin"), root)
        self.assertEqual(self.said(self.folder / "bin/tickets", "x"), "here 1 x")

    def test_only_our_own_launcher_is_replaced(self):
        root, folder = self.plugin("5.0.0", "old"), self.folder / "bin"
        folder.mkdir()
        (folder / "tickets").write_text("#!/bin/sh\necho mine\n")
        code, _, err = run("install-launcher", "--dir", str(folder))
        self.assertEqual((code, "not written by notion-dev" in err), (1, True))
        self.assertEqual((folder / "tickets").read_text(), "#!/bin/sh\necho mine\n")
        (folder / "tickets").unlink()
        (folder / "tickets").mkdir()
        with self.assertRaises(Refused):
            tickets.install_launcher(str(folder), root)
        (folder / "tickets").rmdir()
        with mock.patch.dict(os.environ, PATH=os.pathsep.join(["/x", str(folder)])):
            self.assertNotIn("PATH", tickets.install_launcher(str(folder), self.plugin("work", "w")))
            tickets.install_launcher(str(folder), root)
        self.assertEqual(self.said(folder / "tickets", "x"), "old 1 x")
        self.assertEqual([path.name for path in folder.iterdir()], ["tickets"])


if __name__ == "__main__":
    unittest.main()
