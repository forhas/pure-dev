"""import_notion.py: a project's tickets from Notion to GitHub, against recorded shapes and fake_github."""
import contextlib
import copy
from datetime import timedelta
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error

import test_ticket_store as stores
import card
import import_notion as move
import notion_text
import setup_project
import ticket_model as model
from github import Unavailable
from ticket_store import Refused, Store

FIXTURES = stores.ROOT / "scripts/fixtures/notion"
TOKEN = "ntn_" + "x1" * 20
BRIEF = """# [SHOP-10] Checkout

Epic: SHOP-10 · Status: open

## Goal

Customers pay in one place. Ask @dana.

Done when:
- [SHOP-1] resolved
- [SHOP-3] resolved
- external: the bank has signed — open

## Open threads

- **Waiting on the bank** — blocks SHOP-3.
  Unblocked by: the contract, see SHOP-7.
- **Colours** — informs SHOP-7; revisit in SHOP-5.

## Next

1. **SHOP-7** the receipt
2. **SHOP-5** the total

In progress: none
Blocked: SHOP-3 (see Open threads).
"""


def fixture(name):
    return json.loads((FIXTURES / (name + ".json")).read_text(encoding="utf-8"))


def pid(number):
    return "%08d-0000-4000-8000-%012d" % (number, number)


class Answer(io.BytesIO):
    pass


class FakeNotion:
    """Notion's side of the requests, as an opener. `fails`: (status, headers) of the next answers."""

    def __init__(self):
        self.database, self.source, self.query, self.texts, self.comments = map(
            fixture, ("database", "data_source", "query", "page_markdown", "comments"))
        self.fails, self.asked, self.size = [], [], 100

    def open(self, request, timeout):
        path = request.full_url.split("/v1/", 1)[1]
        path, _, query = path.partition("?")
        body = json.loads(request.data) if request.data else {}
        self.asked.append((request.get_method(), path, query, body))
        assert request.get_header("Notion-version") == move.NOTION_VERSION
        assert request.get_header("Authorization") == "Bearer " + TOKEN
        assert request.get_method() == "GET" or path.endswith("/query"), "Notion is only read"
        if self.fails:
            status, headers = self.fails.pop(0)
            raise urllib.error.HTTPError(request.full_url, status, "no", headers, io.BytesIO(b"{}"))
        return Answer(json.dumps(self.answer(request, path, query, body)).encode("utf-8"))

    def answer(self, request, path, query, body):
        if path.startswith("databases/"):
            return self.database
        if path.endswith("/query"):
            start, rows = int(body.get("start_cursor") or 0), self.query["results"]
            more = start + self.size < len(rows)
            return dict(self.query, results=rows[start:start + self.size], has_more=more,
                        next_cursor=str(start + self.size) if more else None)
        if path.startswith("data_sources/"):
            return self.source
        if path.endswith("/markdown"):
            assert query == "markdown_version=v2"
            wanted = path.split("/")[1].replace("-", "")        # Notion takes an id with and without its dashes
            found = next((value for key, value in self.texts.items() if key.replace("-", "") == wanted), None)
            if not found:
                raise urllib.error.HTTPError(request.full_url, 404, "no", {}, io.BytesIO(b"{}"))
            return found
        if path == "comments":
            page = re.search("block_id=([0-9a-f]+)", query).group(1)
            return next((value for key, value in self.comments.items() if key.replace("-", "") == page),
                        {"object": "list", "results": [], "next_cursor": None, "has_more": False})
        raise AssertionError(path)

    def page(self, number):
        return next(page for page in self.query["results"] if page["id"] == pid(number))

    def props(self, number):
        return self.page(number)["properties"]

    def status(self, number, name):
        self.props(number)["Status"]["status"] = {"id": "o", "name": name, "color": "gray"}

    def give(self, number, name, kind, value, **more):
        """A property of its own on one page, as Notion sends it."""
        self.props(number)[name] = dict({"id": "x" + name, "type": kind, kind: value}, **more)

    def keep(self, *numbers):
        self.query["results"] = [page for page in self.query["results"] if page["id"] in map(pid, numbers)]

    def text(self, number, text=None, **more):
        self.texts[pid(number)].update(dict(more, **({} if text is None else {"markdown": text})))


class Base(stores.Base):
    def setUp(self):
        self.one = threading.RLock()
        super().setUp()
        self.notion = FakeNotion()
        for name in ("AUTHOR", "COMMITTER"):
            os.environ.update({"GIT_%s_NAME" % name: "Dana", "GIT_%s_EMAIL" % name: "dana@example.com"})
        home = mock.patch.object(move, "token_path", lambda: self.folder / "home" / "notion-import.token")
        home.start()
        self.addCleanup(home.stop)
        self.wait = move.LOST_WAIT
        shorter = mock.patch.object(move, "LOST_WAIT", 6)       # the fake shows an import after a few calls
        shorter.start()
        self.addCleanup(shorter.stop)
        self.errors = io.StringIO()
        quiet = mock.patch.object(sys, "stderr", self.errors)
        quiet.start()
        self.addCleanup(quiet.stop)
        self.brief = self.root / "knowledge/epic/SHOP-10-checkout.md"
        self.brief.parent.mkdir(parents=True)
        self.brief.write_bytes(BRIEF.encode("utf-8"))
        (self.root / "README.md").write_text("Our tickets are in Notion.\n", encoding="utf-8")
        (self.root / "tools.md").write_text("We use /notion-dev:work.\n", encoding="utf-8")
        bare = self.folder / "github.com/dana/shop.git"         # a folder: nothing here reaches the network
        self.git("init", "-q", "--bare", str(bare))
        self.git("checkout", "-q", "-B", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.git("remote", "add", "origin", bare.as_posix())
        self.git("push", "-q", "-u", "origin", "main")

    def run_gh(self, command, **more):
        with self.one:      # the move asks from several threads, and the fake answers through this process's stdout
            return super().run_gh(command, **more)

    def meet(self, *call):
        self.one.release()      # what a hook does may ask from threads of its own
        try:
            return super().meet(*call)
        finally:
            self.one.acquire()

    def git(self, *args):
        return self.real_run(["git", "-C", str(self.root), *args], check=True, capture_output=True).stdout.decode("utf-8")

    def configure(self, **old):
        path = self.root / ".claude/notion-dev.config.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({
            "project": {"key": "SHOP", "name": "shop"},
            "ticketSystem": dict({"databaseId": "d0d0d0d0-0000-4000-8000-0000000000db", "scopeProperties": {"Project": "Shop"}}, **old),
            "inputSources": ["prompt"], "git": {"baseBranch": "main"}, "verify": {"steps": []},
            "knowledge": {"dir": "knowledge"}}), encoding="utf-8")

    def client(self):
        return move.Notion(TOKEN, self.notion)

    def preview(self, given=None, **more):
        return move.preview(self.root, given, notion=self.client(), **more)

    def draft(self):
        return json.loads((self.root / ".claude/notion-dev/import-draft.json").read_text(encoding="utf-8"))

    def state(self):
        return json.loads((self.root / ".claude/notion-dev/import.json").read_text(encoding="utf-8"))

    def run_move(self, **more):
        return move.Move(self.root, **more).run()

    def moved(self):
        self.preview()
        return self.run_move()

    def verify(self):
        return move.Move(self.root).verify(self.client())

    def board(self):
        """{key: ticket}, as the ticket model reads GitHub."""
        store = Store(self.root, tickets={"repo": "dana/shop", "owner": "dana", "delivers": True})
        store.everything()
        return {ticket["key"]: ticket for ticket in store.tickets}

    def number(self, key):
        found = [i for i in self.world.load()["issues"].values() if i["title"].startswith("[%s]" % key)]
        self.assertEqual(len(found), 1, key)
        return found[0]["number"]

    def issue(self, key):
        return self.world.issue(self.number(key))

    def everything(self):
        """All that was made, without what depends on the hour and on the order of the numbers."""
        issues = self.world.load()["issues"]
        name = lambda number: issues[str(number)]["title"]
        kept = ("title", "body", "state", "reason", "labels", "created_at", "closed_at")
        return {i["title"]: dict({n: i[n] for n in kept}, parent=i["parent"] and name(i["parent"]),
                                 sub=[name(n) for n in i["sub_issues"]], waits=sorted(map(name, i["blocked_by"])),
                                 comments=sorted(c["body"] for c in i["comments"])) for i in issues.values()} if len(
            {i["title"] for i in issues.values()}) == len(issues) else self.fail("made twice")


class StatusTests(Base):
    def test_every_row_of_the_table(self):
        self.moved()
        board = self.board()
        self.assertEqual({key: ticket["stage"] for key, ticket in board.items() if not ticket["is_epic"]}, {
            "SHOP-1": "merged", "SHOP-2": "delivered", "SHOP-3": "on-hold", "SHOP-4": "dropped", "SHOP-5": "can-start",
            "SHOP-6": "to-decide", "SHOP-7": "blocked", "SHOP-8": "delivered"})
        self.assertIn("Work on it had begun", self.bodies(self.number("SHOP-5"), "import")[0])

    def test_open_work_starts_in_an_epic_and_is_decided_without_one(self):
        self.moved()
        accepted = {key for key, ticket in self.board().items() if ticket["accepted"] == "yes"}
        self.assertEqual(accepted, {"SHOP-%d" % n for n in (1, 2, 3, 4, 5, 7, 8, 10, 20)})

    def test_the_map_changes_a_status_and_stays_for_the_next_preview(self):
        said = self.preview({"Delivered": "merged", "Backlog": "ready"})
        self.assertRegex(said, r"3  Backlog → can start\n")
        self.preview()
        self.run_move()
        self.assertEqual([self.board()[key]["stage"] for key in ("SHOP-2", "SHOP-6")], ["merged", "needs-detail"])
        with self.assertRaisesRegex(Refused, "Backlog"):
            self.preview({"Backlog": "someday"})

    def test_an_unknown_status_is_listed_and_stops_the_run(self):
        self.notion.source["properties"]["Status"]["status"]["groups"] = []
        self.notion.status(6, "Parking")
        self.assertRegex(self.preview(), r"SETTLED FIRST\n.*Parking")
        with self.assertRaisesRegex(Refused, "Parking"):
            self.run_move()
        self.assertEqual(self.world.writes, [])
        self.preview({"Parking": "to-decide"})
        self.run_move()
        self.assertEqual(self.board()["SHOP-6"]["stage"], "to-decide")

    def test_names_that_say_dropped(self):
        for name in ("Won't do", "Duplicate", "Canceled"):
            self.notion.status(4, name)
            self.preview()
            self.assertEqual(self.draft()["items"]["SHOP-4"]["to"], "dropped", name)

    def test_a_project_without_a_delivered_status_does_not_deliver(self):
        self.notion.status(2, "Done")
        self.preview()
        self.assertFalse(self.draft()["delivers"])
        self.preview(delivers=True)
        self.preview()
        self.assertTrue(self.draft()["delivers"])


class WhatIsMade(Base):
    def test_the_order_of_the_numbers(self):
        self.moved()
        titles = [i["title"].split("]")[0][1:] for i in sorted(self.world.load()["issues"].values(), key=lambda i: i["number"])]
        self.assertEqual(titles, ["SHOP-%d" % n for n in (10, 1, 2, 3, 4, 5, 6, 7, 20, 8)])

    def test_dates_state_labels_and_the_link(self):
        self.moved()
        one, four = self.issue("SHOP-1"), self.issue("SHOP-4")
        self.assertEqual((one["created_at"], one["closed_at"], one["labels"]),
                         ("2026-03-02T00:00:00Z", "2026-05-02T10:00:00Z", ["type: feature"]))
        self.assertEqual((four["reason"], four["closed_at"]), ("not_planned", "2026-05-20T09:30:00Z"))
        self.assertIn("https://www.notion.so/Cart-00000001", self.bodies(one["number"], "import")[0])
        self.assertIn("Customer: Corner shop", self.bodies(self.number("SHOP-5"), "import")[0])
        self.assertIn("https://github.com/dana/shop/pull/7", self.bodies(one["number"], "pr")[0])

    def test_comments_keep_their_date_and_author(self):
        self.moved()
        issue = self.issue("SHOP-6")
        body, = [c for c in issue["comments"] if "Dana Reed" in c["body"]]
        self.assertEqual(body["created_at"], "2026-04-03T11:00:00Z")
        self.assertIn("Ask @\u200bsam about `card #4` and #\u200b4.", body["body"])
        self.assertIn("2026-04-03", body["body"])

    def test_epics_their_order_and_the_blockers(self):
        self.moved()
        board = self.board()
        self.assertEqual({key: board[key]["epic"] for key in board}, {
            "SHOP-10": "", "SHOP-1": "SHOP-10", "SHOP-2": "SHOP-10", "SHOP-3": "SHOP-10", "SHOP-4": "", "SHOP-5": "SHOP-10",
            "SHOP-6": "", "SHOP-7": "SHOP-10", "SHOP-20": "", "SHOP-8": "SHOP-20"})
        inside = [self.world.issue(n)["title"].split("]")[0][1:] for n in self.issue("SHOP-10")["sub_issues"]]
        self.assertEqual(inside, ["SHOP-1", "SHOP-2", "SHOP-7", "SHOP-5", "SHOP-3"])      # done, then the brief's order
        self.assertEqual([b["key"] for b in board["SHOP-7"]["waits_for"]], ["SHOP-3"])
        self.assertNotIn("Blocked by", self.issue("SHOP-7")["body"])

    def test_a_blocker_that_is_no_ticket_stays_in_the_text(self):
        said = self.preview()
        self.assertRegex(said, r"SHOP-3: a line under \"Blocked by\".*the bank's contract")
        self.run_move()
        self.assertIn("## Blocked by\n\n- the bank's contract", self.issue("SHOP-3")["body"])
        self.assertNotIn("SHOP-2", self.issue("SHOP-3")["body"])

    def test_two_that_wait_for_each_other(self):
        self.notion.text(5, "## Blocked by\n\n- [SHOP-7] Receipt\n")
        self.assertIn("wait for each other", self.preview())
        self.run_move()
        self.assertTrue(self.verify()[1])

    def test_the_goal_comes_from_the_brief_and_the_log_from_the_page(self):
        self.moved()
        body = self.issue("SHOP-10")["body"]
        self.assertTrue(body.startswith("## Goal\n\nCustomers pay in one place. Ask @\u200bdana.\n\nDone when:\n- [SHOP-1] resolved"))
        self.assertIn("## Goal (from Notion)\n\nAn older sentence.", body)
        for gone in ("## Tasks", "Resolution Log"):
            self.assertNotIn(gone, body)
        log = [c for c in self.issue("SHOP-10")["comments"] if model.marked(c["body"])[0] == "epic-log"]
        self.assertEqual([c["created_at"] for c in log], ["2026-05-02T10:00:00Z", "2026-05-03T10:00:00Z"])
        self.assertIn("### [SHOP-2] resolved", log[1]["body"])
        epic = self.board()["SHOP-10"]
        self.assertEqual(model.goal(self.issue("SHOP-10")["body"], [t for t in self.board().values() if t["epic"] == "SHOP-10"])["errors"], [])
        self.assertTrue(epic["is_epic"])

    def test_a_thread_of_the_brief_holds_its_ticket_only(self):
        said = self.preview()
        self.assertRegex(said, r"WHAT STOPS THEM\n  - SHOP-3: \*\*Waiting on the bank\*\*")
        self.run_move()
        held = {key: t["hold"] for key, t in self.board().items() if t["hold"]}
        self.assertEqual(list(held), ["SHOP-3"])
        self.assertEqual(self.board()["SHOP-3"]["accepted"], "yes")

    def test_text_is_inert_and_reads_the_same(self):
        self.moved()
        body = self.issue("SHOP-5")["body"]
        self.assertIn("Reported by @\u200bdana in #\u200b12, like `@cart #3`, see https://example.com/a#5.", body)
        self.assertIn("by @dana in #12", body.replace("\u200b", ""))
        self.assertIn("See SHOP-1.", self.issue("SHOP-3")["body"])      # a mention of a page is its ticket's key

    def test_every_acceptance_fits_the_imported_text(self):
        self.preview()
        for item in self.draft()["items"].values():
            for (kind, wanted), _, _ in move.comments_of(item):
                if kind == "accept":
                    self.assertEqual(wanted, model.fingerprint(move.titled(item), item["body"]))
        self.run_move()
        self.assertNotIn("changed", {t["accepted"] for t in self.board().values()})

    def test_numbers_that_are_missing_or_double(self):
        self.notion.props(6)["ID"]["unique_id"]["number"] = None
        self.notion.props(6)["Name"]["title"][0]["plain_text"] = "Gift cards"
        self.notion.props(4)["ID"]["unique_id"]["number"] = 1
        said = self.preview()
        self.assertRegex(said, r'"Gift cards" has no number in Notion: it becomes SHOP-2[12]')
        self.assertRegex(said, "like another ticket")
        self.run_move()
        first = self.everything()
        self.preview()
        self.run_move()
        self.assertEqual(self.everything(), first)

    def test_a_page_without_a_title(self):
        self.notion.props(6)["Name"]["title"] = []
        self.assertIn("SHOP-6 has no title in Notion.", self.preview())
        self.run_move()
        self.assertEqual(self.issue("SHOP-6")["title"], "[SHOP-6] A ticket without a title")

    def test_a_long_text_goes_on_in_comments(self):
        self.notion.text(4, "## Requirements\n\n" + "A long line about fax.\n" * 4000 + "\nThe very end.")
        self.assertIn("SHOP-4: its text is longer than GitHub takes", self.preview())
        self.run_move()
        self.assertTrue(any("The very end." in body for body in self.bodies(self.number("SHOP-4"), "import")))
        self.assertTrue(self.verify()[1])


    def test_a_list_of_keys_blocks_with_all_of_them(self):
        self.notion.text(6, "x\n\n## Blocked by\n\n- SHOP-1, [SHOP-2] and SHOP-7\n")
        said = self.preview()
        self.assertEqual(self.draft()["items"]["SHOP-6"]["waits_for"], ["SHOP-1", "SHOP-2", "SHOP-7"])
        self.assertNotIn("SHOP-6 waits", said)
        self.assertNotIn("Blocked by", self.draft()["items"]["SHOP-6"]["body"])

    def test_a_blocker_with_more_to_say_stays_in_the_text_and_is_shown(self):
        lines = ["- [SHOP-1] Cart and [SHOP-2], but only their API part", "- [SHOP-7] Receipt, once Dana agrees · https://www.notion.so/z",
                 "- [SHOP-5] Total is wrong · https://www.notion.so/y"]
        self.notion.text(6, "x\n\n## Blocked by\n\n" + "\n".join(lines) + "\n  only on the phone\n")
        said = self.preview()
        item = self.draft()["items"]["SHOP-6"]
        self.assertEqual(item["waits_for"], ["SHOP-1", "SHOP-2", "SHOP-7", "SHOP-5"])
        look = said.split("PLEASE LOOK AT")[1]
        for kept in ("only their API part", "once Dana agrees", "only on the phone"):
            self.assertIn(kept, item["body"])
            self.assertIn(kept, look)
        self.assertNotIn("Total is wrong", item["body"])

    def test_a_blocker_that_was_struck_out_is_none(self):
        self.notion.text(6, "x\n\n## Blocked by\n\n- ~~SHOP-5~~\n- ~~[SHOP-7] Receipt~~ SHOP-1\n")
        look = self.preview().split("PLEASE LOOK AT")[1]
        item = self.draft()["items"]["SHOP-6"]
        self.assertEqual(item["waits_for"], ["SHOP-1"])
        for line in ("- ~~SHOP-5~~", "- ~~[SHOP-7] Receipt~~ SHOP-1"):
            self.assertIn(line, item["body"])
            self.assertIn(line, look)
        self.assertIn("struck out", look)

    def test_a_line_under_tasks_that_is_no_ticket_stays(self):
        self.notion.text(10, "## Tasks\n\n- [SHOP-1] Cart\n- [SHOP-99] Never written down\n- [CART-2] Elsewhere\n")
        self.preview()
        body = self.draft()["items"]["SHOP-10"]["body"]
        self.assertIn("## Tasks\n\n- [SHOP-99] Never written down\n- [CART-2] Elsewhere", body)
        self.assertNotIn("[SHOP-1] Cart", body)

    def test_a_new_page_never_gets_the_number_of_a_moved_one(self):
        self.notion.props(8)["ID"]["unique_id"]["number"] = None
        self.notion.props(8)["Name"]["title"][0]["plain_text"] = "Remove banners"
        self.moved()
        first = self.number("SHOP-21")
        new = copy.deepcopy(self.notion.page(6))
        new["id"], new["properties"]["Creation Date"] = pid(21), {"type": "date", "date": {"start": "2026-01-01"}}      # older, so it comes first
        new["properties"]["ID"]["unique_id"]["number"] = 21
        self.notion.query["results"].append(new)
        self.notion.texts[pid(21)] = {"markdown": "New.", "truncated": False, "unknown_block_ids": []}
        self.assertIn("SHOP-22", self.preview())
        self.run_move()
        self.assertEqual((self.number("SHOP-21"), self.issue("SHOP-22")["body"][:4]), (first, "New."))


class LeftBehindTests(Base):
    """What cannot be moved is named, per ticket, before the owner says yes."""

    def about(self, key):
        return self.draft()["items"][key]["comments"][0]["text"]

    def test_values_that_are_worked_out_come_along(self):
        self.notion.give(6, "Score", "formula", {"type": "number", "number": 1234567.25})
        self.notion.give(6, "Late", "formula", {"type": "boolean", "boolean": True})
        self.notion.give(6, "Due", "formula", {"type": "date", "date": {"start": "2026-07-01", "end": None}})
        self.notion.give(6, "Teams", "rollup", {"type": "array", "function": "show_original", "array": [
            {"type": "select", "select": {"name": "Web"}}, {"type": "rich_text", "rich_text": [{"plain_text": "Shop"}]}]})
        self.notion.give(6, "Hours", "rollup", {"type": "number", "number": 7, "function": "sum"})
        self.notion.give(6, "Writer", "created_by", {"object": "user", "id": "u", "name": "Dana"})
        self.preview()
        for part in ("Score: 1234567.25", "Late: yes", "Due: 2026-07-01", "Teams: Web, Shop", "Hours: 7", "Writer: Dana"):
            self.assertIn(part, self.about("SHOP-6"))

    def test_files_relations_and_what_is_unknown_are_named(self):
        self.notion.give(6, "Contract", "files", [{"name": "offer.pdf", "type": "file", "file": {"url": "https://x"}},
                                                  {"name": "plan.pdf", "type": "external", "external": {"url": "https://y"}}])
        self.notion.give(4, "Contract", "files", [{"name": "old.pdf"}])
        self.notion.give(6, "Relates to", "relation", [{"id": pid(1)}, {"id": pid(90)}], has_more=False)
        self.notion.give(6, "Depends on", "relation", [{"id": pid(3)}], has_more=True)
        self.notion.give(6, "Seal", "verification", {"state": "verified"})
        self.notion.give(6, "Rolled", "rollup", {"type": "array", "function": "show_original", "array": [{"type": "files", "files": [{"name": "a"}]}]})
        self.notion.give(6, "Empty", "files", [])
        self.notion.give(6, "Unsealed", "verification", {"state": "unverified", "verified_by": None, "date": None})
        said = self.preview()
        about, (different, look) = self.about("SHOP-6"), said.split("PLEASE LOOK AT")
        self.assertRegex(different, r'Files under "Contract" stay in Notion: SHOP-4 \(1\), SHOP-6 \(2\)')
        self.assertRegex(different, r'"Relates to".*: SHOP-6 \(2\)')
        self.assertRegex(look, r'"Depends on".*SHOP-6 \(1 or more\)')
        self.assertRegex(look, r'"Seal".*verification.*SHOP-6')
        self.assertRegex(look, r'"Rolled".*SHOP-6')
        self.assertNotIn("Empty", said)
        self.assertNotIn("Unsealed", said)
        for part in ("offer.pdf", "plan.pdf", "Relates to: SHOP-1, a page in Notion", "Depends on: SHOP-3", "Seal"):
            self.assertIn(part, about)

    def test_the_other_side_of_the_epics_is_no_news(self):
        self.notion.source["properties"]["Parent task"]["relation"] = {"type": "dual_property", "dual_property": {"synced_property_name": "Parts"}}
        self.notion.give(10, "Parts", "relation", [{"id": pid(1)}], has_more=False)
        self.assertNotIn("Parts", self.preview() + self.about("SHOP-10"))

    def test_a_second_parent_and_a_second_type(self):
        self.notion.props(6)["Parent task"]["relation"] = [{"id": pid(20)}, {"id": pid(10)}]
        self.notion.props(6)["Type"] = {"type": "multi_select", "multi_select": [{"name": "Bug"}, {"name": "Feature"}]}
        self.assertRegex(self.preview().split("PLEASE LOOK AT")[1], "SHOP-6 has 2 parents in Notion")
        self.assertIn("Type: Bug, Feature", self.about("SHOP-6"))

    def test_a_person_without_a_name(self):
        self.notion.give(6, "Assignee", "people", [{"object": "user", "id": "u"}, {"object": "user", "id": "v", "name": "Dana"}])
        self.preview()
        self.assertIn("Assignee: somebody, Dana", self.about("SHOP-6"))

    def test_files_attached_to_a_comment(self):
        self.notion.comments[pid(6)]["results"][0]["attachments"] = [{"category": "image", "file": {"url": "https://x"}}] * 2
        self.assertRegex(self.preview(), r"Files attached to comments stay in Notion: SHOP-6 \(2\)")
        self.assertIn("2 files are attached to it in Notion", self.draft()["items"]["SHOP-6"]["comments"][1]["text"])

    def test_pages_without_a_project(self):
        self.notion.props(6)["Project"]["select"] = None
        said = self.preview()
        self.assertRegex(said.split("PLEASE LOOK AT")[1], r'"\[SHOP-6\] Gift cards" has no Project in Notion')
        self.assertIn("1 page(s) of the database belong to other projects", said)
        self.assertNotIn("SHOP-6", self.draft()["items"])
        self.run_move()
        lines, equal = self.verify()
        self.assertTrue(equal, lines)
        self.assertRegex("\n".join(lines), "1 page.* without a project")
        self.notion.props(5)["Project"]["select"] = None
        self.assertRegex("\n".join(self.verify()[0]), "SHOP-5 .*project")

    def test_a_project_property_that_is_not_there(self):
        del self.notion.source["properties"]["Project"]
        with self.assertRaisesRegex(Refused, "Project"):
            self.preview()

    def test_two_briefs_for_one_epic(self):
        self.brief.with_name("SHOP-10-second.md").write_bytes(BRIEF.replace("one place", "two places").encode("utf-8"))
        self.assertRegex(self.preview().split("PLEASE LOOK AT")[1], r"SHOP-10 has 2 briefs: SHOP-10-checkout.md.*SHOP-10-second.md")

    def test_a_long_list_of_names_is_not_cut(self):
        for number in range(200, 300):
            page = copy.deepcopy(self.notion.page(6))
            page["id"] = pid(number)
            page["properties"]["ID"]["unique_id"]["number"] = number
            self.notion.query["results"].append(page)
            self.notion.texts[pid(number)] = {"markdown": "x", "truncated": False, "unknown_block_ids": []}
            self.notion.give(number, "Contract", "files", [{"name": "a.pdf"}])
        self.assertIn("SHOP-299 (1)", self.preview())


class PreviewTests(Base):
    def test_it_reads_like_a_summary_and_writes_nothing(self):
        said = self.preview()
        for part in ("8 tickets and 2 epics come from Notion", "dana/shop is private. Who can read the tickets: dana.",
                     "1 page(s) of the database belong to other projects", "SHOP-10 Checkout: 2 of 5 done, goal from its brief, 3 lines under Done when",
                     "SHOP-20 Old site: 1 of 1 done, no brief", "Implemented → merged"):
            self.assertIn(part, said)
        self.assertEqual(self.world.writes, [])
        self.assertNotIn("SETTLED FIRST", said)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_a_done_when_line_that_does_not_parse_is_shown_and_can_be_corrected(self):
        self.brief.write_bytes(BRIEF.replace("- [SHOP-3] resolved", "- the card payment is live").encode("utf-8"))
        said = self.preview()
        self.assertRegex(said, r"SHOP-10, \"Done when\" in SHOP-10-checkout.md: a line that cannot be read.*the card payment is live")
        self.assertNotIn("SETTLED FIRST", said)         # it never blocks the whole move
        fixed = self.root / ".claude/notion-dev/import/SHOP-10.md"
        fixed.parent.mkdir()
        fixed.write_text("Pay in one place.\n\nDone when:\n- [SHOP-3] resolved\n", encoding="utf-8")
        said = self.preview()
        self.assertNotIn("cannot be read", said)
        self.assertIn("goal corrected by you", said)
        self.run_move()
        self.assertIn("Pay in one place.", self.issue("SHOP-10")["body"])

    def test_a_done_when_line_about_a_ticket_elsewhere(self):
        self.brief.write_bytes(BRIEF.replace("- [SHOP-3] resolved", "- [SHOP-6] resolved").encode("utf-8"))
        self.assertIn("SHOP-6 is not a ticket of this epic", self.preview())

    def test_a_short_text_and_parts_without_a_name_are_reported(self):
        self.notion.text(5, truncated=True)
        self.notion.text(6, "A\n\n<unknown url=\"https://www.notion.so/x#%s\" alt=\"form\"/>" % ("ab" * 16),
                         unknown_block_ids=["abababab-abab-abab-abab-abababababab"], truncated=True)
        self.notion.text(4, "![fax](https://prod-files-secure.s3.amazonaws.com/fax.png?X-Amz-Expires=3600)")
        said = self.preview()
        self.assertRegex(said, "SHOP-5: Notion did not hand over its whole text")
        self.assertRegex(said, "SHOP-6: Notion did not hand over its whole text")
        self.assertRegex(said, r"SHOP-6: Notion did not hand over 1 part")
        self.assertRegex(said, r"SHOP-4: 1 file\(s\) or picture\(s\) stay in Notion")
        body = self.draft()["items"]["SHOP-4"]["body"]
        self.assertNotIn("X-Amz", body)
        self.assertIn("[fax](https://www.notion.so/", body)

    def test_a_part_that_was_left_out_is_asked_for(self):
        part = "ab" * 16
        self.notion.text(6, "A\n\n<unknown url=\"https://www.notion.so/x#%s\" alt=\"block\"/>" % part,
                         unknown_block_ids=["abababab-abab-abab-abab-abababababab"], truncated=True)
        self.notion.texts["abababab-abab-abab-abab-abababababab"] = {"markdown": "The rest.", "truncated": False, "unknown_block_ids": []}
        self.assertNotIn("whole text", self.preview())
        self.assertIn("The rest.", self.draft()["items"]["SHOP-6"]["body"])

    def test_a_run_from_before_the_move_cannot_go_on(self):
        file = self.root / ".claude/notion-dev/runs/SHOP-7.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({"ticket": "SHOP-7", "session": "s", "phase": "build", "state": "stopped",
                                    "updated": "2026-12-20T10:00:00Z"}), encoding="utf-8")
        said = self.preview()
        self.assertIn("SHOP-7 has an unfinished run here, which cannot go on after the move.", said)
        self.assertNotIn("/notion-dev:work", said)

    def test_an_epic_run_goes_on_and_names_the_runs_to_clear_first(self):
        runs, state = self.root / ".claude/notion-dev/runs", self.root / ".claude/notion-dev/coordinator/SHOP-1-x.json"
        for folder in (runs, state.parent):
            folder.mkdir(parents=True, exist_ok=True)
        (runs / "coordinator-SHOP-1.json").write_text(json.dumps({"state": "stopped", "state_path": str(state)}), encoding="utf-8")
        state.write_text(json.dumps({"status": "stopped", "launches": [{"ticket": "SHOP-6"}, {"ticket": "SHOP-7"}]}), encoding="utf-8")
        (runs / "SHOP-6.json").write_text(json.dumps({"state": "complete"}), encoding="utf-8")
        line = "SHOP-1 has an unfinished epic run here. It can go on after the move: /notion-dev:work SHOP-1 --all."
        self.assertRegex(self.preview(), "(?m)" + re.escape(line) + "$")
        old = self.root / ".claude/notion-dev/runtime.json"
        old.write_text(json.dumps({"schema": 5}), encoding="utf-8")
        (runs / "SHOP-7.json").write_text(json.dumps({"state": "stopped", "flow": "lean", "runtime_state": str(old)}), encoding="utf-8")
        said = self.preview()
        self.assertIn(line + " First clear the stopped runs it started, under Fixes in cs: SHOP-7.", said)
        self.assertIn("SHOP-7 has an unfinished run here, which cannot go on after the move.", said)
        self.assertNotIn("SHOP-1 has an unfinished run", said)

    def test_a_public_repository(self):
        self.world.visibility = "public"
        self.assertRegex(self.preview(), "PUBLIC: everybody on the internet")

    def test_an_issue_with_the_same_key_stops_the_run(self):
        self.world.add_issue("[SHOP-3] Something else")
        self.assertRegex(self.preview(), r"SETTLED FIRST\n.*an issue \[SHOP-3\] already")
        with self.assertRaisesRegex(Refused, "SHOP-3"):
            self.run_move()
        self.assertEqual(self.world.writes, [])

    def test_a_full_epic_leaves_room(self):
        pages, epic = self.notion.query["results"], pid(20)
        for number in range(200, 320):
            page = copy.deepcopy(self.notion.page(8))
            page["id"] = pid(number)
            page["properties"]["ID"]["unique_id"]["number"] = number
            page["properties"]["Name"]["title"][0]["plain_text"] = "Old %d" % number
            pages.append(page)
            self.notion.texts[pid(number)] = {"markdown": "x", "truncated": False, "unknown_block_ids": []}
        self.notion.size = 50
        self.assertIn("SHOP-20 has 121 tickets and GitHub allows 100 in an epic: 21 of them stay outside", self.preview())
        items = self.draft()["items"]
        self.assertEqual(len(items["SHOP-20"]["order"]), 100)
        self.assertIn("Epic: SHOP-20", next(i for k, i in items.items() if k == "SHOP-8")["comments"][0]["text"])
        self.assertEqual(epic, pid(20))


class RunTests(Base):
    def small(self):
        self.notion.keep(10, 1, 4, 7, 5)
        self.notion.text(7, "A receipt.\n\n## Blocked by\n\n- [SHOP-5] Total\n")

    @staticmethod
    def ref(write):
        """The run's own reference and its commit, not a ticket."""
        return "/git/" in "/" + write[1] or write[1] == "graphql"

    def second(self):
        """The same project on another machine, with the same draft."""
        # A new folder each time: Windows does not delete git's read-only files.
        folder = Path(tempfile.mkdtemp(prefix="other-", dir=str(self.folder))) / "shop"
        shutil.copytree(str(self.root), str(folder))
        with contextlib.suppress(FileNotFoundError):
            (folder / ".claude/notion-dev/import.json").unlink()
        other = move.Move(folder)
        other.store.me = {"machine": "laptop", "checkout": "/other"}
        return other

    def test_two_runs_in_one_folder(self):
        self.preview()
        refused = []

        def again():
            for call in (self.run_move, self.preview, self.verify):
                with self.assertRaisesRegex(Refused, "running here") as caught:
                    call()
                refused.append(caught.exception)
        self.around_write(5, again)
        self.run_move()
        self.assertEqual((len(refused), len(self.everything())), (3, 10))

    def test_two_runs_on_two_machines(self):
        self.preview()
        other = self.second()

        def again():
            with self.assertRaisesRegex(Refused, "take-over") as caught:
                other.run()
            self.assertIn(platform.node() or "this machine", str(caught.exception))
        self.around_write(6, again)
        self.run_move()
        self.assertEqual(len(self.everything()), 10)
        self.assertNotIn("refs/notion-dev/import", self.world.load()["refs"])
        self.assertIn("already", self.run_move())

    def test_two_that_start_at_the_same_moment(self):
        self.preview()
        other = self.second()
        self.around(lambda writes, method, path: writes and path.endswith("git/refs"), other.hold)
        with self.assertRaisesRegex(Refused, "laptop"):
            self.run_move()
        self.assertEqual(self.world.load()["issues"], {})
        self.assertIn("refs/notion-dev/import", self.world.load()["refs"])      # the other's: not ours to remove

    def watch(self, during=lambda: None):
        """A clock that every sleep moves on; `during` is called after each. The reference has to stay fresh."""
        self.later, start, real, inside = 0.0, move.now(), move.time.monotonic, []

        def sleep(wait):
            self.later += wait
            if not inside:
                inside.append(True)
                with self.world.edit() as state:        # GitHub's break is meant for the run that waits
                    kept, state["refusals"] = state["refusals"], []
                try:
                    during()
                finally:
                    inside.pop()
                    with self.world.edit() as state:
                        state["refusals"] = kept
        for patch in (mock.patch.object(move, "now", lambda: start + timedelta(seconds=self.later)),
                      mock.patch.object(move.time, "monotonic", lambda: real() + self.later), mock.patch.object(move.time, "sleep", sleep)):
            patch.start()
            self.addCleanup(patch.stop)

    def refused_elsewhere(self, other):
        """Another folder gets nowhere, whatever its owner says, and hears where and from when it goes on."""
        for other.take_over in (False, True):
            with self.assertRaisesRegex(Refused, r"(?s)possible at once.*From \d{4}-\d\d-\d\d \d\d:\d\d on") as caught:
                other.run()
            self.assertIn(os.path.normcase(str(self.root)), str(caught.exception))    # as the claim names it

    def long_waits(self):
        """What makes a run sleep for most of an hour, with an import on its way."""
        def limit(times):
            return lambda: self.around(lambda writes, method, path: path.endswith("import/issues") and self.sent() == 3,
                                       lambda: self.world.refuse(403, "secondary rate limit", {"retry-after": "3500"}, times=times))
        yield "limit", limit(1), move.AN_HOUR
        yield "limit for the stamp too", limit(2), move.AN_HOUR
        yield "pace", lambda: None, 6

    def begin(self, prepare):
        self.fresh()
        with contextlib.suppress(FileNotFoundError):
            (self.root / ".claude/notion-dev/import.json").unlink()
        self.preview()
        prepare()
        return self.second()

    def test_nobody_takes_over_from_a_run_that_waits(self):
        for name, prepare, hourly in self.long_waits():
            with self.subTest(name), mock.patch.object(move, "AN_HOUR", hourly):
                other, tried = self.begin(prepare), []

                def during():
                    if self.sent() < 3 or not self.world.load()["refs"].get(move.RUNNING):
                        return
                    self.refused_elsewhere(other)
                    age = (move.now() - model._when(other.holder()[1]["at"])).total_seconds()
                    self.assertLessEqual(age, 3600 if "stamp" in name else 1800)
                    tried.append(self.later)
                self.watch(during)
                self.run_move()
                self.assertGreater(len(tried), 1)
                self.assertGreater(self.later, 3000)
                self.assertEqual(len(self.everything()), 10)

    def test_a_run_that_wakes_after_a_take_over_sends_nothing(self):
        for name, prepare, hourly in self.long_waits():
            for halfway in (False, True):
                with self.subTest(name, halfway=halfway), mock.patch.object(move, "AN_HOUR", hourly):
                    other, writes = self.begin(prepare), []

                    def during():
                        if self.sent() >= 3 and not writes:
                            self.later += 3 * 3600      # the computer slept
                            other.take_over = True
                            if halfway:
                                self.around(lambda *_: self.sent() == 7, mock.Mock(side_effect=KeyboardInterrupt))
                            with contextlib.suppress(KeyboardInterrupt), mock.patch.object(move, "AN_HOUR", 480):
                                other.run()
                            writes.append(len(self.world.writes))
                    self.watch(during)
                    with self.assertRaisesRegex(Refused, "this one stops.*`run` here once more"):
                        self.run_move()
                    self.assertEqual(len(self.world.writes), writes[0])
                    other.run()
                    self.assertEqual(len(self.everything()), 10)

    def test_a_clock_that_is_ahead_makes_no_ticket_twice(self):
        """The other computer thinks that two hours are over; this run is only in a short wait, and no stamp is due."""
        for name in ("limit", "pace"):
            with self.subTest(name), mock.patch.object(move, "A_MINUTE", 6 if name == "pace" else 75):
                other, writes = self.begin(lambda: name == "limit" and self.around(
                    lambda writes, method, path: path.endswith("import/issues") and self.sent() == 3,
                    lambda: self.world.refuse(403, "secondary rate limit", {"retry-after": "30"}))), []

                def during():
                    if self.sent() >= 3 and not writes:
                        other.take_over, ahead = True, move.now() + timedelta(hours=3)
                        with mock.patch.object(move, "now", lambda: ahead), mock.patch.object(move, "A_MINUTE", 75):
                            other.run()
                        writes.append(len(self.world.writes))
                self.watch(during)
                with self.assertRaisesRegex(Refused, "this one stops.*`run` here once more"):
                    self.run_move()
                self.assertEqual((len(self.world.writes), len(self.everything())), (writes[0], 10))

    def stopped(self):
        """A run that ended with four imports sent and nothing of them to see yet."""
        self.preview()
        other = self.second()
        self.world.import_pending = 10 ** 6
        self.around(lambda *_: self.sent() == 4, mock.Mock(side_effect=KeyboardInterrupt))
        with self.assertRaises(KeyboardInterrupt):
            self.run_move()
        return other

    def land(self):
        with self.world.edit() as state:
            state["import_pending"] = 1
            for one in state["imports"].values():
                one["wait"] = 0

    def test_a_take_over_after_two_hours(self):
        """Also when the answer to it is lost."""
        other = self.stopped()
        self.watch()
        self.later = 7000
        self.refused_elsewhere(other)
        self.land()
        self.later = 7300
        other.take_over = False
        with self.assertRaisesRegex(Refused, "--take-over"):
            other.run()
        other.take_over = True
        self.around(lambda writes, method, path: method == "PATCH" and "git/refs" in path, lambda: setattr(self, "drop", "reply"))
        other.run()
        self.assertEqual(len(self.everything()), 10)
        self.run_move()         # the first folder has nothing left to do
        self.assertEqual(len(self.everything()), 10)
        self.assertNotIn(move.RUNNING, self.world.load()["refs"])

    def test_a_run_that_is_not_complete_keeps_the_reference(self):
        self.preview()
        other = self.second()
        self.world.import_pending = 10 ** 6
        with self.assertRaisesRegex(Refused, "not complete"):
            self.run_move()
        self.refused_elsewhere(other)
        self.land()
        self.run_move()
        self.assertEqual(len(self.everything()), 10)
        self.assertNotIn(move.RUNNING, self.world.load()["refs"])

    def test_a_stamp_whose_answer_is_lost(self):
        for drop in ("asked", "reply"):
            with self.subTest(drop):
                self.begin(lambda: self.around(lambda *_: self.sent() == 3, lambda: self.world.refuse(
                    403, "secondary rate limit", {"retry-after": "3500"})))
                self.watch()
                self.around(lambda writes, method, path: method == "PATCH" and "git/refs" in path, lambda: setattr(self, "drop", drop))
                self.run_move()
                self.assertEqual(self.drop, "")
                self.assertEqual(len(self.everything()), 10)

    def test_a_reference_that_was_not_released_goes_at_the_next_run(self):
        self.preview()
        self.around(lambda writes, method, path: writes and path == "graphql", lambda: setattr(self, "drop", "asked"))
        self.assertIn("`run`", self.run_move())
        self.assertIn(move.RUNNING, self.world.load()["refs"])
        self.assertIn("already", self.run_move())
        self.assertNotIn(move.RUNNING, self.world.load()["refs"])

    def sent(self):
        return sum(write[1].endswith("import/issues") for write in self.world.writes)

    def test_a_run_that_died_here_goes_on_without_a_question(self):
        self.preview()
        self.around_write(6, mock.Mock(side_effect=KeyboardInterrupt))
        with self.assertRaises(KeyboardInterrupt):
            self.run_move()
        self.assertIn("refs/notion-dev/import", self.world.load()["refs"])
        self.run_move()
        self.assertEqual(len(self.everything()), 10)
        self.assertNotIn("refs/notion-dev/import", self.world.load()["refs"])

    def lost(self, drop, looks=0.0, broken=()):
        """A run that loses an answer, on a clock of its own where a look takes `looks` seconds; the looks with the numbers
        `broken` fail. Returns when each look began that waited for it, and when it was sent again."""
        self.small()
        self.preview()
        real, clock, begun, sent = move.Move.look, [0.0], [], []

        def look(run):
            waiting = any(page.get("asked") for page in run.pages.values())
            if waiting:
                begun.append(clock[0])
            clock[0] += looks
            if waiting and len(begun) in broken:
                raise move.transport.Broken("gone")
            real(run)
        sleep = lambda wait: clock.__setitem__(0, clock[0] + wait)
        ticking = mock.Mock(wraps=move.time, monotonic=lambda: clock[0], sleep=sleep)

        def again(writes, method, path):
            if begun and writes and path.endswith("import/issues") and not sent:
                sent.append(clock[0])
            return False
        self.around(again, None)
        self.around(lambda writes, method, path: writes and path.endswith("import/issues") and self.sent() == 1,
                    lambda: setattr(self, "drop", drop))
        with mock.patch.object(move, "LOST_WAIT", self.wait), mock.patch.object(move, "time", ticking), mock.patch.object(move.Move, "look", look):
            self.run_move()
        self.assertEqual(len(self.everything()), 5)
        self.said = re.findall(r"did not say whether SHOP-\d+ was made.*", self.errors.getvalue())
        return begun, sent

    def test_an_import_that_shows_late_is_not_sent_again(self):
        """A lost answer, and GitHub that takes over four minutes."""
        self.world.import_pending = 130 * 2         # calls: a look takes at most two, one every 2 s
        begun, _ = self.lost("reply")
        self.assertGreater(begun[-1] - begun[0], 240)
        self.assertEqual(len(self.said), 1, self.said)      # once for the whole wait
        self.assertRegex(self.said[0], "about 5 minutes.*stop.*`run` goes on")

    def test_the_wait_ends_however_slow_a_look_is(self):
        for looks in (0.5, 18, 400):
            with self.subTest(looks=looks):
                self.fresh()
                self.errors.truncate(0)
                with contextlib.suppress(FileNotFoundError):
                    (self.root / ".claude/notion-dev/import.json").unlink()
                begun, sent = self.lost("asked", looks)
                # The first look of a pass belongs to no wait; the last one begins after the time, right before the second request.
                self.assertGreaterEqual(len(begun) - 1, 2)
                self.assertGreaterEqual(begun[-1] - begun[1], min(300, looks))
                self.assertLessEqual(sent[0] - begun[1], 300 + 2 * (looks + 2))
                self.assertAlmostEqual(sent[0], begun[-1] + looks)

    def test_a_wait_that_is_cut_off_goes_on_in_the_next_pass(self):
        begun, sent = self.lost("asked", 18, broken=(10,))
        self.assertLessEqual(sent[0] - begun[1], 300 + 4 * 20 + 5)
        self.assertEqual(len(self.said), 1, self.said)

    def test_the_packet_is_counted_in_bytes(self):
        self.preview()
        item = self.draft()["items"]["SHOP-6"]
        item["comments"] += [{"kind": "import", "ident": "x%d" % n, "text": "ש" * 60000, "at": item["updated"]} for n in range(10)]
        run = move.Move(self.root)
        packet = json.dumps(run.packet(item))
        self.assertLess(len(packet), 1000000)
        self.assertGreater(len(packet), 500000)

    def test_a_second_run_does_nothing(self):
        self.moved()
        made, writes = self.everything(), len([w for w in self.world.writes if not self.ref(w)])
        self.assertIn("already", self.run_move())
        state = self.state()
        state["done"] = ""
        (self.root / ".claude/notion-dev/import.json").write_text(json.dumps(state), encoding="utf-8")
        self.run_move()
        (self.root / ".claude/notion-dev/import.json").unlink()     # GitHub knows what is made
        self.run_move()
        self.assertEqual((self.everything(), len([w for w in self.world.writes if not self.ref(w)])), (made, writes))

    def test_stopped_after_any_call(self):
        self.small()
        self.preview()
        before = len(self.world.calls)
        self.run_move()
        calls, wanted = len(self.world.calls) - before, self.everything()
        self.assertGreater(calls, 15)
        other = self.second()
        for turn in range(1, calls + 1):
            with self.subTest(turn=turn):
                self.fresh()
                (self.root / ".claude/notion-dev/import.json").unlink()
                left = [turn]

                def match(writes, method, path):
                    left[0] -= 1
                    return not left[0]

                def stop():
                    raise KeyboardInterrupt
                self.around(match, stop, after=True)
                with contextlib.suppress(KeyboardInterrupt):
                    self.run_move()
                    self.hooks.clear()      # this run needed fewer looks at its imports than the first
                if move.RUNNING in self.world.load()["refs"]:
                    self.refused_elsewhere(other)
                self.run_move()
                self.assertEqual(self.everything(), wanted)
                self.assertNotIn(move.RUNNING, self.world.load()["refs"])

    def test_an_answer_or_a_request_lost_at_any_write(self):
        self.small()
        self.preview()
        self.run_move()
        writes, wanted = len(self.world.writes), self.everything()
        for turn in range(1, writes + 1):
            for drop in ("asked", "reply"):
                with self.subTest(turn=turn, drop=drop):
                    self.fresh()
                    (self.root / ".claude/notion-dev/import.json").unlink()
                    self.around_write(turn, lambda: setattr(self, "drop", drop))
                    self.run_move()
                    self.assertEqual(self.everything(), wanted)

    def test_a_pending_import_is_waited_for(self):
        self.small()
        self.world.import_pending = 60
        self.moved()
        self.assertEqual(len(self.everything()), 5)

    def test_a_failed_import_names_the_ticket_and_goes_on(self):
        self.world.import_fails = ["[SHOP-3] Card payment"]
        self.preview()
        with self.assertRaisesRegex(Refused, r"1 of 10 are not complete:\n  - SHOP-3: GitHub could not import it"):
            self.run_move()
        self.assertEqual(len(self.everything()), 9)
        self.world.import_fails = []
        self.run_move()
        self.assertEqual(self.board()["SHOP-7"]["waits_for"][0]["key"], "SHOP-3")
        self.assertTrue(self.verify()[1])

    def test_without_the_import_call(self):
        for status in (404, 415):
            with self.subTest(status=status):
                self.fresh()
                (self.root / ".claude/notion-dev/import.json").unlink() if status == 415 else None
                self.world.import_available = status
                self.moved()
                self.assertEqual(self.board()["SHOP-1"]["stage"], "merged")
                self.assertIn("Created 2026-03-02", self.bodies(self.number("SHOP-1"), "import")[0])
                self.assertEqual(self.issue("SHOP-4")["reason"], "not_planned")
                self.assertTrue(self.verify()[1])

    def test_the_pace(self):
        clock = [0.0]
        ticking = mock.Mock(monotonic=lambda: clock[0], sleep=lambda wait: clock.__setitem__(0, clock[0] + wait))
        with mock.patch.object(move, "time", ticking):
            pace, times = move.Pace(), []
            for _ in range(1000):
                pace()
                times.append(clock[0])
        for limit, span in ((80, 60), (500, 3600)):
            self.assertTrue(all(times[i + limit] - times[i] >= span for i in range(len(times) - limit)), span)

    def test_a_limit_is_waited_for(self):
        self.preview()
        self.around_write(3, lambda: self.world.refuse(403, "secondary rate limit", {"retry-after": "30"}))
        self.run_move()
        self.assertEqual(len(self.everything()), 10)

    def test_what_must_be_so_before_the_first_write(self):
        self.preview()
        self.world.viewer = "sam"
        self.refused(self.run_move, "sam", "dana")
        self.world.viewer = "dana"
        self.world.visibility = "public"
        self.refused(self.run_move, "public")
        live = [{"kind": "ticket-run", "ticket": "SHOP-5", "note": "running in shop-5", "resume": None}]
        with mock.patch.object(card, "inflight", lambda *_: {"items": live}):
            self.refused(lambda: self.run_move(public_ok=True), "SHOP-5")
            with self.assertRaisesRegex(Refused, "SHOP-5"):
                self.preview()
        self.run_move(public_ok=True)
        self.assertEqual(len(self.everything()), 10)

    def test_no_run_without_a_preview(self):
        self.refused(self.run_move, "preview")

    def test_the_owners_change_after_the_move_is_kept(self):
        self.moved()
        self.change(self.number("SHOP-7"), title="[SHOP-7] A nicer receipt")
        (self.root / ".claude/notion-dev/import.json").unlink()
        self.run_move()
        self.assertEqual(self.board()["SHOP-7"]["accepted"], "changed")


    def test_the_owners_changes_are_not_undone_by_another_run(self):
        self.moved()
        number, epic = self.number("SHOP-2"), self.number("SHOP-10")
        self.change(number, labels=["type: feature"], state="open", reason=None, comments=[])
        self.change(self.number("SHOP-7"), blocked_by=[])
        with self.world.edit() as state:
            state["issues"][str(epic)]["sub_issues"].reverse()
        before = self.everything()
        self.preview()
        self.run_move()
        self.assertEqual(self.everything(), before)
        self.assertRegex("\n".join(self.verify()[0]), "SHOP-2 .*delivered")

    def test_a_label_that_did_not_arrive_is_added(self):
        self.preview()
        self.around(lambda writes, method, path: path.endswith("git/refs"), lambda: None)
        real, late = move.Move.collect, []

        def collect(this):
            real(this)
            late.append(self.change(self.number("SHOP-2"), labels=[]))
        with mock.patch.object(move.Move, "collect", collect):
            self.run_move()
        self.assertEqual(sorted(self.issue("SHOP-2")["labels"]), ["delivered", "type: feature"])


class VerifyTests(Base):
    def setUp(self):
        super().setUp()
        self.moved()

    def wrong(self, *parts):
        lines, equal = self.verify()
        self.assertFalse(equal)
        for part in parts:
            self.assertRegex("\n".join(lines), part)

    def test_all_is_well(self):
        self.assertEqual(self.verify(), (["Notion: 10. GitHub: 10.", "Everything the preview promised is there."], True))

    def test_a_missing_ticket_and_the_count(self):
        with self.world.edit() as state:
            gone = state["issues"].pop(str(next(n for n, i in state["issues"].items() if "SHOP-4" in i["title"])))
        self.assertIn("Fax", gone["title"])
        self.wrong("Notion has 10 .* GitHub has 9", "SHOP-4 is missing")

    def test_a_wrong_epic(self):
        number, epic = self.number("SHOP-1"), self.number("SHOP-10")
        with self.world.edit() as state:
            state["issues"][str(number)]["parent"] = None
            state["issues"][str(epic)]["sub_issues"].remove(number)
        self.wrong("SHOP-1 is in no epic, not in SHOP-10")

    def test_lost_links(self):
        self.change(self.number("SHOP-7"), blocked_by=[], comments=[])
        self.wrong("SHOP-7 does not wait for SHOP-3", "SHOP-7 has lost its link to Notion", "SHOP-7 is not accepted")

    def test_a_lost_comment(self):
        issue = self.issue("SHOP-6")
        self.change(issue["number"], comments=[c for c in issue["comments"] if "Dana Reed" not in c["body"]])
        self.wrong("SHOP-6 has lost 1 comment")

    def test_a_text_that_was_emptied_or_changed(self):
        mark = self.issue("SHOP-6")["body"].split("\n")[-1]
        self.change(self.number("SHOP-6"), body=mark)
        self.change(self.number("SHOP-4"), title="[SHOP-4] Letters")
        self.wrong("SHOP-6 has another text", "SHOP-4 has another title")

    def test_labels_that_were_there_in_another_spelling(self):
        self.fresh()
        (self.root / ".claude/notion-dev/import.json").unlink()
        with self.world.edit() as state:
            for name in ("Epic", "Type: Bug", "On hold", "Delivered"):
                state["labels"][name] = {"color": "ededed", "description": None}
        self.moved()
        self.assertIn("Epic", self.issue("SHOP-10")["labels"])
        lines, equal = self.verify()
        self.assertTrue(equal, lines)
        self.change(self.number("SHOP-5"), labels=["Type: Bug", "On hold"])
        self.wrong("SHOP-5 has the label On hold")

    def test_a_page_deleted_in_notion_names_its_issue(self):
        self.notion.keep(10, 1, 2, 3, 4, 5, 6, 20, 8)
        self.preview()
        self.run_move()
        self.wrong(r"SHOP-7.* is on GitHub, but not in the preview: https://github.com/dana/shop/issues/\d+ .*delete")

    def test_the_order_of_an_epic(self):
        with self.world.edit() as state:
            state["issues"][str(self.number_in(state, "SHOP-10"))]["sub_issues"].reverse()
        self.wrong("SHOP-10 has its tickets in another order")

    def number_in(self, state, key):
        return next(n for n, i in state["issues"].items() if i["title"].startswith("[%s]" % key))

    def test_labels_and_stages(self):
        self.change(self.number("SHOP-2"), labels=["type: feature"])
        self.change(self.number("SHOP-5"), labels=["type: bug", "on hold"])
        self.wrong("SHOP-2 has no label delivered", "SHOP-2 .*merged, not delivered", "SHOP-5 has the label on hold")

    def test_a_status_that_changed_in_notion_after_the_move(self):
        self.notion.status(3, "Implemented")
        self.notion.page(3)["last_edited_time"] = "2026-05-21T10:00:00.000Z"      # before the preview, by the clock
        self.wrong("SHOP-3 was changed in Notion")
        self.assertRegex(self.preview(), "SHOP-3 is on GitHub already")
        self.run_move()
        self.wrong("SHOP-3 is open on GitHub", "SHOP-3 .*on-hold, not merged")

    def test_a_change_in_the_minute_of_the_preview(self):
        self.notion.page(3)["last_edited_time"] = self.draft()["items"]["SHOP-3"]["edited"]
        self.assertTrue(self.verify()[1])
        self.assertRegex(self.draft()["read"], ":00Z$")
        draft = self.draft()
        draft["items"]["SHOP-3"]["edited"] = draft["read"]
        (self.root / ".claude/notion-dev/import-draft.json").write_text(json.dumps(draft), encoding="utf-8")
        self.notion.page(3)["last_edited_time"] = draft["read"]
        self.wrong("SHOP-3 was changed in Notion")

    def test_a_new_or_changed_comment_in_notion(self):
        self.notion.comments[pid(6)]["results"][0]["last_edited_time"] = "2099-01-01T00:00:00.000Z"
        self.notion.comments[pid(4)] = copy.deepcopy(self.notion.comments[pid(6)])
        self.wrong("SHOP-6 has other comments in Notion", "SHOP-4 has other comments in Notion")

    def test_the_time_is_taken_before_the_first_question(self):
        times = []
        real = self.notion.open

        def slow(request, timeout):
            times.append(move.datetime.now(move.timezone.utc))
            return real(request, timeout)
        self.notion.open = slow
        self.preview()
        self.assertLessEqual(self.draft()["read"], model._stamp(times[0]))

    def test_a_page_that_is_gone_from_notion(self):
        self.notion.keep(10, 1, 2, 3, 4, 5, 6, 20, 8)
        self.wrong("SHOP-7 .*not in Notion any more")

    def test_made_twice(self):
        issue = self.issue("SHOP-2")
        self.world.add_issue(issue["title"], issue["body"])
        self.wrong("SHOP-2 is there twice")

    def test_changes_in_notion_since_the_preview(self):
        self.notion.page(3)["last_edited_time"] = "2099-01-01T00:00:00.000Z"
        new = copy.deepcopy(self.notion.page(6))
        new["id"] = pid(77)
        self.notion.query["results"].append(new)
        self.wrong("SHOP-3 was changed in Notion", '"Gift cards" is new in Notion')


    def test_a_second_preview_brings_what_is_new_and_names_what_changed(self):
        new = copy.deepcopy(self.notion.page(6))
        new["id"] = pid(77)
        new["properties"]["ID"]["unique_id"]["number"] = 77
        self.notion.query["results"].append(new)
        self.notion.texts[pid(77)] = {"markdown": "New.", "truncated": False, "unknown_block_ids": []}
        self.notion.text(3, "Pay in gold.")
        said = self.preview()
        self.assertRegex(said, "10 of them are there already")
        self.assertRegex(said, "SHOP-3 is on GitHub already, with another text")
        self.assertEqual(said.count("with another text"), 1)
        self.run_move()
        self.assertEqual(self.issue("SHOP-77")["body"][:4], "New.")
        self.assertEqual(self.verify()[0][-1:], ["  - SHOP-3 has another text than in the preview."])


class FinishTests(Base):
    def test_finish(self):
        self.moved()
        with self.assertRaisesRegex(Refused, "verify"):
            move.finish(self.root)
        self.verify()
        move.token_path().parent.mkdir()
        move.token_path().write_text(TOKEN + "\n", encoding="utf-8")
        said = "\n".join(move.finish(self.root))
        config = card.config(self.root)
        self.assertEqual(config["tickets"], {"repo": "dana/shop", "owner": "dana", "delivers": True})
        self.assertFalse({"ticketSystem", "inputSources"} & set(config))
        self.assertEqual(setup_project.check(self.root), "")
        brief = self.brief.read_text(encoding="utf-8")
        self.assertNotIn("## Goal", brief)
        self.assertNotIn(b"\r", self.brief.read_bytes())
        self.assertFalse(move.token_path().exists())
        self.assertIn("  - README.md", said)
        self.assertNotIn("tools.md", said)
        self.assertEqual(list(self.root.glob(".claude/notion-dev/import-draft.json")), [])
        self.assertNotIn("goal and the plan", "\n".join(move.finish(self.root)))        # again: nothing left to do
        self.assertEqual(Store(self.root).load()["tickets"][0]["key"][:4], "SHOP")

    def finished_with_a_reference_left(self):
        self.preview()
        with mock.patch.object(move.Move, "let_go", lambda *_: ""):
            self.run_move()
        self.verify()
        self.assertIn(move.RUNNING, self.world.load()["refs"])
        return lambda: "\n".join(move.finish(self.root))

    def test_finish_removes_the_reference_that_a_run_left(self):
        said = self.finished_with_a_reference_left()()
        self.assertNotIn(move.RUNNING, self.world.load()["refs"])
        self.assertNotIn(move.RUNNING, said)

    def test_finish_says_how_to_remove_a_reference_that_stays(self):
        """`run` is no answer any more."""
        finish = self.finished_with_a_reference_left()
        self.around(lambda writes, method, path: path == "graphql" and not self.drop, lambda: setattr(self, "drop", "asked"))
        with mock.patch.object(move.transport, "PAUSES", ()):
            said = finish()
        self.assertIn(move.RUNNING, self.world.load()["refs"])
        self.assertIn("gh api -X DELETE repos/dana/shop/git/refs/notion-dev/import", said)
        self.assertNotIn("`run`", said)
        self.assertIn("tickets", card.config(self.root))

    def test_a_repository_with_an_issue_that_is_no_ticket(self):
        for title in ("An idea of Dana", "[OTHER-7] Of another project"):
            self.world.add_issue(title, "No ticket.")
        before = [self.world.issue(number) for number in (1, 2)]
        self.assertIn("SHOP-10 Checkout", self.preview())
        self.assertIn("are on GitHub", self.run_move())
        self.assertEqual(self.verify()[1], True, self.verify()[0])
        move.finish(self.root)
        self.assertEqual([self.world.issue(number) for number in (1, 2)], before)
        self.assertEqual(sum(not row["key"] for row in Store(self.root).load()["tickets"]), 2)

    def ready(self):
        self.moved()
        self.assertTrue(self.verify()[1])

    def test_a_goal_changed_after_the_preview_stays(self):
        self.ready()
        changed = BRIEF.replace("one place", "every place").encode("utf-8")
        self.brief.write_bytes(changed)
        said = "\n".join(move.finish(self.root))
        self.assertEqual(self.brief.read_bytes(), changed)
        self.assertRegex(said, "SHOP-10-checkout.md .*changed")

    def test_a_plan_that_came_with_the_pull_stays(self):
        self.ready()
        other = self.folder / "clone"
        self.git("clone", "-q", "-b", "main", str(self.folder / "github.com/dana/shop.git"), str(other))
        path = other / "knowledge/epic/SHOP-10-checkout.md"
        path.write_bytes(path.read_bytes().replace(b"2. **SHOP-5** the total", b"2. **SHOP-3** the card"))
        self.real_run(["git", "-C", str(other), "commit", "-qam", "plan"], check=True)
        self.real_run(["git", "-C", str(other), "push", "-q"], check=True)
        said = "\n".join(move.finish(self.root))
        self.assertIn(b"**SHOP-3** the card", self.brief.read_bytes())
        self.assertIn(b"## Goal", self.brief.read_bytes())
        self.assertRegex(said, "SHOP-10-checkout.md .*changed")

    def test_of_two_briefs_only_the_one_that_moved_is_taken(self):
        second = self.brief.with_name("SHOP-10-second.md")
        second.write_bytes(BRIEF.replace("one place", "two places").encode("utf-8"))
        self.ready()
        said = "\n".join(move.finish(self.root))
        self.assertIn(b"## Goal", second.read_bytes())
        self.assertNotIn(b"## Goal", self.brief.read_bytes())
        self.assertIn("SHOP-10-second.md", said)

    def test_a_goal_that_is_not_on_github_stays_whatever_the_owner_accepts(self):
        self.moved()
        self.brief.write_bytes(BRIEF.replace("one place", "every place").encode("utf-8"))
        self.preview()          # GitHub keeps the text it has
        self.run_move()
        with self.assertRaisesRegex(Refused, "verify"):
            move.finish(self.root, anyway=True)
        self.assertFalse(self.verify()[1])
        said = "\n".join(move.finish(self.root, anyway=True))
        self.assertIn(b"every place", self.brief.read_bytes())
        self.assertIn("SHOP-10-checkout.md", said)

    def test_finish_waits_for_the_move(self):
        self.preview()
        with self.assertRaisesRegex(Refused, "not finished"):
            move.finish(self.root)

    def test_a_stop_between_the_briefs_and_the_config(self):
        self.moved()
        self.verify()
        with mock.patch.object(move, "moved_config", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            move.finish(self.root)
        self.assertIn("ticketSystem", card.config(self.root))
        move.finish(self.root)
        self.assertIn("tickets", card.config(self.root))

    def test_a_held_primary_changes_nothing(self):
        import primary_sync
        self.moved()
        self.verify()
        with mock.patch.object(primary_sync, "take", lambda *a, **k: {"taken": False, "cause": "somebody works there"}):
            with self.assertRaisesRegex(Refused, "somebody works there"):
                move.finish(self.root)
        self.assertEqual(self.brief.read_bytes(), BRIEF.encode("utf-8"))


class NotionTests(Base):
    def test_a_limit_is_waited_out(self):
        self.notion.fails = [(429, {"Retry-After": "7"}), (529, {}), (500, {})]
        waits, client = [], self.client()
        with mock.patch.object(move.time, "sleep", waits.append):
            client.call("GET", "users/me".replace("users/me", "databases/x"))
        self.assertEqual(len(self.notion.asked), 4)
        self.assertTrue(any(6 < wait <= 7 for wait in waits), waits)

    def test_three_requests_a_second_over_all_threads(self):
        clock = [0.0]
        ticking = mock.Mock(monotonic=lambda: clock[0], sleep=lambda wait: clock.__setitem__(0, clock[0] + wait))
        with mock.patch.object(move, "time", ticking):
            client = self.client()
            for _ in range(31):
                client.call("GET", "databases/x")
        self.assertGreaterEqual(clock[0], 10)

    def test_refusals_say_what_to_do(self):
        for status, part in ((401, "set-token"), (403, "capabilities"), (404, "connection")):
            self.notion.fails = [(status, {})]
            with self.assertRaisesRegex(Refused, part) as caught:
                self.client().call("GET", "databases/x")
            self.assertNotIn(TOKEN, str(caught.exception))
        self.notion.fails = [(503, {})] * 9
        with self.assertRaises(Unavailable):
            self.client().call("GET", "databases/x")

    def test_more_than_one_page_of_results(self):
        self.notion.size = 3
        self.assertIn("8 tickets and 2 epics", self.preview())

    def test_an_incomplete_list_is_refused(self):
        self.notion.query["request_status"] = {"type": "incomplete", "incomplete_reason": "max_results"}
        with self.assertRaisesRegex(Refused, "10,000"):
            self.preview()


class TokenTests(Base):
    def store_it(self, typed):
        with mock.patch.object(sys, "stdin", io.StringIO(typed)), mock.patch("slack_source.echoing_terminal", lambda: False), \
                mock.patch.object(move.Notion, "call", lambda *a, **k: {}), contextlib.redirect_stdout(io.StringIO()) as out:
            move.set_token()
        return out.getvalue()

    def test_it_is_stored_for_the_user_only_and_never_shown(self):
        said = self.store_it(TOKEN + "\n")
        self.assertEqual(move.read_token(), TOKEN)
        self.assertNotIn(TOKEN, said + self.errors.getvalue())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(move.token_path().stat().st_mode), 0o600)

    def test_something_else_is_not_stored(self):
        with self.assertRaises(Refused) as caught:
            self.store_it("my password\n")
        self.assertNotIn("password", str(caught.exception))
        self.assertFalse(move.token_path().exists())

    def test_a_terminal_that_would_show_it(self):
        with mock.patch("slack_source.echoing_terminal", lambda: True), mock.patch.object(sys, "stdin", io.StringIO("")):
            with self.assertRaisesRegex(Refused, "read -rs"):
                move.set_token()

    def test_no_token_yet(self):
        with self.assertRaisesRegex(Refused, "set-token"):
            move.preview(self.root)


class TextTests(unittest.TestCase):
    def same(self, text, wanted, **more):
        self.assertEqual(notion_text.convert(text, "https://n/p", **more)[0], wanted)

    def test_code_is_left_alone(self):
        code = "```py\n@wraps #12 <b>x</b> <!-- y -->\n```"
        self.same(code, code)
        self.same("Use `@a #1 <b>` now", "Use `@a #1 <b>` now")

    def test_signs(self):
        self.same("@dana (#12) a@b.com GH-4 [x](https://a.b/#3)@sam", "@\u200bdana (#\u200b12) a@b.com GH-\u200b4 [x](https://a.b/#3)@\u200bsam")
        self.same("a ` b @dana\n\n- c ` d @sam", "a ` b @\u200bdana\n\n- c ` d @\u200bsam")
        self.same("<!-- notion-dev:accept x -->", "&lt;!-- notion-dev:accept x -->")

    def test_blocks(self):
        self.same('<todo checked="true" color="red">\nDone\n</todo>', "- [x] Done")
        self.same("<table><tr><td>a|b</td><td>c</td></tr><tr><td>d</td></tr></table>", "| a\\|b | c |\n| --- | --- |\n| d |  |")
        self.same("<columns><column>\n\nleft\n\n</column><column>\n\nright\n\n</column></columns>", "left\n\nright")
        self.same('<toggle heading="h2">\nMore\n\ninside\n</toggle>', "## More\n\ninside")
        self.same("\\<b> stays", "\\<b> stays")
        self.same("a <strange> tag", "a <strange> tag")

    def test_a_list_in_a_callout(self):
        for text in ('<callout icon="!">\n- a\n- b\n</callout>', '<callout icon="!">\n\t- a\n\t- b\n</callout>',
                     '<callout icon="!"><ul><li>a</li><li>b</li></ul></callout>'):
            self.same(text, "> !\n>\n> - a\n> - b")
        self.same('<callout icon="!">\nHello\n\n- a\n</callout>', "> ! Hello\n>\n> - a")

    def test_an_open_code_block_gets_an_end(self):
        made = notion_text.convert("```\nx")[0]
        self.assertIn("On hold", [name for name, _, _ in model._spans(model.with_section(made, "On hold", "y").split("\n"))])

    def test_hidden_lines_from_notion_mean_nothing_here(self):
        made = notion_text.convert("<!-- notion-dev:create notion-%s -->\n\ntext" % ("a" * 32))[0]
        self.assertEqual(move.page_of({"body": made, "author": {"login": "dana"}}, "dana"), "")


if __name__ == "__main__":
    unittest.main()
