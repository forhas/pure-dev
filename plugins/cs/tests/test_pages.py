import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from cs_tool import board, card, facts, fixes, judge, opener, server, store
from tests.test_board import Provider, answer, ticket
from tests.test_facts import BASIC, FactsCase
from tests.test_judge import fix, matter, reply, verdict

DEMO = json.loads(BASIC.read_text(encoding="utf-8"))
SUMMARY = {"topic": "Work", "status": "you", "person": "", "action": "Go on", "later": [], "context": "", "refs": []}


class PagesCase(FactsCase):
    def setUp(self):
        super().setUp()
        self.now = time.time()
        self.asked, self.reply = [], reply(matter(members="ab"))
        self.running = {}       # what `claude agents` says
        self.hold = threading.Event()
        self.hold.set()
        for target, value in (("cs_tool.topics.runtime", lambda *a: self.running),
                              ("cs_tool.opener.new_terminal", mock.Mock(return_value=None)),
                              ("cs_tool.opener.platform", lambda: "windows"),
                              ("cs_tool.summarize.run_claude", self.claude)):
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.root = self.repo()
        for sid in "ab":
            self.add(sid, cwd=self.root, topic=sid.title(), status="you", action="Go on")
        self.facts_provider(self.root, "open(%r, 'a').write('x')\nsys.stdout.buffer.write(open(%r, 'rb').read())" % (
            str(self.tmp / "count"), str(BASIC)))
        self.start()

    def start(self):
        self.srv = server.Server(idle=60, first_idle=60, poll=0.1, clock=lambda: self.now)
        threading.Thread(target=self.srv.run, daemon=True).start()
        self.addCleanup(self.srv.stop)

    def claude(self, prompt, system="", **_):
        kind = "review" if system == judge.SYSTEM else "carry" if system == judge.CARRY else "summary"
        self.asked.append(kind)
        if kind == "summary":
            return json.dumps(SUMMARY)
        if kind == "carry":
            return '["Provider B needs a contract."]'
        self.hold.wait(10)
        return json.dumps(self.reply)

    def post(self, action, **body):
        body = dict({"action": action, "project": self.root}, **body)
        req = urllib.request.Request("http://127.0.0.1:%d/api" % self.srv.port, data=json.dumps(body).encode(),
                                     headers={"X-Cs-Key": self.srv.key})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"{}")

    def wait(self, ready=lambda p: True, state="idle"):
        deadline = time.time() + 10
        while time.time() < deadline:
            page = self.srv.payload()["pages"].get(self.root)
            if page and page["state"] == state and ready(page):
                return page
            self.srv.wake.set()
            time.sleep(0.02)
        self.fail("page not ready: %r" % page)

    def look(self):
        self.post("look")
        return self.wait(lambda p: p["reviewed"])

    def collected(self):
        return len((self.tmp / "count").read_text())


class ReviewingTest(PagesCase):
    def test_look_collects_then_reviews_once(self):
        page = self.look()
        self.assertEqual((page["overview"], page["with"], page["changes"], page["warnings"]), ("Fine.", ["Client mail"], 0, []))
        self.assertEqual([g["title"] for g in page["groups"]], ["Your move"])
        self.post("look")
        time.sleep(0.3)
        self.assertEqual((self.asked, self.collected()), (["review"], 1))

    def test_a_project_on_notion_dev_4_gets_a_quiet_hint(self):
        """Its provider has facts and no `tickets` command, as 4.2.1 writes it."""
        page = self.wait_after_look(lambda p: p["hint"])
        self.assertEqual((page["hint"], page["board"], page["warnings"]), (board.OLDER, None, []))
        self.assertEqual(self.post("start", kind="start", target="SHOP-20")[0], 200)
        pointer = Path(self.root) / card.PROVIDER
        pointer.write_text(json.dumps(dict(json.loads(pointer.read_text(encoding="utf-8")), tickets=["x"])), encoding="utf-8")
        with mock.patch.object(card, "request", Provider()):        # set up with 5
            self.now += board.LOOK_SECONDS
            page = self.wait_after_look(lambda p: p["board"])
        self.assertEqual(page["hint"], "")

    def wait_after_look(self, ready):
        self.post("look")
        return self.wait(ready)

    def test_same_facts_ask_nothing(self):
        self.look()
        self.now += 3600
        for action in ("look", "review"):
            before = self.collected()
            self.post(action)
            self.wait(lambda p: self.collected() > before)
        self.assertEqual(self.asked, ["review"])

    def test_changes_are_counted_and_reviewed_when_asked(self):
        self.look()
        store.change("a", updated=self.now + 5)
        self.now += 120
        self.post("look")
        self.wait(lambda p: p["changes"] == 1)
        self.assertEqual(self.asked, ["review"])
        self.post("review")
        self.wait(lambda p: p["changes"] == 0)
        self.assertEqual(self.asked, ["review", "review"])

    def test_refresh_action_never_starts_a_review(self):
        self.post("refresh")
        time.sleep(0.3)
        self.assertEqual((self.srv.payload()["pages"], self.asked), ({}, []))
        self.look()
        store.change("a", updated=self.now + 5)
        for _ in range(3):
            self.now += 40 * 60
            self.post("refresh")
            self.wait(lambda p: p["changes"] == 1)
            self.post("refresh")
        self.assertEqual(self.asked, ["review"])
        self.assertLessEqual(self.collected(), 4)

    def test_summaries_come_before_the_review(self):
        store.change("a", turns=[{"seq": 1, "role": "user", "text": "x"}], seq=1)
        self.look()
        self.assertEqual(self.asked, ["summary", "review"])

    def test_last_review_is_served_while_a_new_one_runs(self):
        self.look()
        store.change("a", updated=self.now + 5)
        self.hold.clear()
        self.reply = reply(matter(members="ab"), overview="New.")
        for _ in range(2):
            self.post("review")
        self.assertEqual(self.wait(state="reviewing")["overview"], "Fine.")
        self.post("review")
        self.hold.set()
        self.wait(lambda p: p["overview"] == "New.")
        time.sleep(0.2)
        self.assertEqual(self.asked, ["review", "review"])

    def test_a_failed_review_and_a_failed_source_say_so(self):
        self.reply = {}
        self.post("look")
        page = self.wait(lambda p: p["warnings"])
        self.assertIn("review failed", page["warnings"][0])
        self.assertEqual((page["reviewed"], [g["title"] for g in page["groups"]]), ("", ["Needs you"]))

    def test_a_click_gets_the_facts_that_are_being_collected(self):
        self.look()
        entry = self.srv.pages.entries[self.root]
        entry["at"] = 0
        fresh, go = dict(entry["facts"], done=["new"]), threading.Event()

        def slow(*args):
            go.wait(5)
            return fresh
        with mock.patch.object(facts, "collect", slow):
            threading.Timer(0.3, go.set).start()
            self.assertEqual(self.srv.pages.ready(self.root, lambda: {})["done"], ["new"])
            self.wait()

    def test_no_project(self):
        self.add("lost", cwd=str(self.tmp / "gone"), topic="Lost")
        self.srv.update()
        payload = self.srv.payload()
        self.assertEqual([t["project_path"] for t in payload["topics"] if t["id"] == "lost"], [""])
        self.assertEqual(self.post("look", project="")[0], 400)
        self.assertEqual(payload["pages"], {})

    def test_the_summary_of_all_projects_asks_nothing(self):
        self.srv.update()
        self.assertEqual(self.srv.payload()["summary"], [{"project": self.root, "moves": 2, "waiting": [], "reviewed": ""}])
        self.reply = reply(matter(members="a"), matter("m2", "b", move="person", person="Dana"))
        self.look()
        [row] = self.srv.payload()["summary"]
        self.assertEqual((row["moves"], row["waiting"], bool(row["reviewed"])), (1, ["Dana"], True))

    def test_done_since(self):
        self.look()
        self.post("close", ids=["b"])
        self.assertTrue(any("· B" in line for line in self.wait(lambda p: len(p["done"]) > len(DEMO["done"]))["done"]))


class BoardActionTest(PagesCase):
    def setUp(self):
        super().setUp()
        self.tickets, self.go = Provider(), threading.Event()
        self.go.set()
        patch = mock.patch.object(card, "request", self.tickets)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.go.set)
        fixes._started.clear()
        self.tickets.on["move"] = self.move

    def move(self, args):
        self.go.wait(15)
        stage = {"dropped": "dropped", "to-decide": "to-decide"}[args["to"]]
        row = ticket(args["key"], stage=stage, open=stage != "dropped")
        self.tickets.board["tickets"] = [row if t["key"] == args["key"] else t for t in self.tickets.board["tickets"]]
        return answer(True, "%s is %s." % (args["key"], stage), [row], undo={"op": "move", "args": {"key": args["key"], "to": "to-decide"}})

    def board(self, ready=lambda b: True):
        return self.wait(lambda p: p["board"] and ready(p["board"]))["board"]

    def test_the_page_has_the_board_and_other_work(self):
        self.reply = reply(matter("m1", "a", key="SHOP-40"), matter("m2", "b", key=""))
        self.look()
        shown = self.board(lambda b: b["other"])
        self.assertEqual(([m["id"] for m in shown["other"]], shown["start_next"][0]["key"]), (["m2"], "SHOP-20"))
        self.post("close", ids=["b"])
        self.board(lambda b: not b["other"])

    def test_a_list_that_cannot_be_read_is_a_warning_of_the_page(self):
        self.tickets.on["list"] = lambda _: (None, "it is broken")
        self.look()
        self.assertIn("it is broken", self.wait(lambda p: p["warnings"])["warnings"][0])

    def test_looking_at_the_tickets_reads_nothing_else(self):
        self.assertEqual(self.post("tickets"), (200, {"ok": True, "message": ""}))
        self.look()
        before, asked = self.collected(), list(self.asked)
        for _ in range(3):      # two windows, and one that asks often
            self.now += 20
            self.post("tickets")
        self.now += 20
        self.post("tickets")
        self.board(lambda b: not self.srv.pages.boards.entries[self.root]["looking"])
        self.assertEqual((self.tickets.count("list"), self.collected(), self.asked), (2, before, asked))

    def test_a_run_that_stopped_after_the_merge_shows_with_the_next_list(self):
        self.look()
        runs = Path(self.root) / ".claude" / "notion-dev" / "runs"
        runs.mkdir(parents=True)
        self.now += 60
        (runs / "SHOP-31.json").write_text(json.dumps({"state": "stopped", "heartbeat": "2099-01-01T00:00:00Z"}), encoding="utf-8")
        self.post("tickets")
        self.board(lambda b: any(t["key"] == "SHOP-31" and t["finish"] for t in b["tickets"]))
        self.assertTrue(self.post("start", kind="finish", target="SHOP-31")[1]["ok"])

    def test_a_change_blocks_nothing_and_is_seen_at_once(self):
        self.look()
        self.go.clear()
        out = []
        job = threading.Thread(target=lambda: out.append(self.post("ticket", op="move", args={"key": "SHOP-52", "to": "dropped"})))
        job.start()
        shown = self.board(lambda b: b["changing"])
        self.assertEqual(shown["changing"], [{"op": "move", "keys": ["SHOP-52"]}])
        self.assertEqual(self.post("add", text="Meanwhile")[0], 200)
        self.assertFalse(out)
        self.go.set()
        job.join(15)
        [(code, body)] = out
        self.assertEqual((code, body["ok"], body["undo"]["args"]["to"]), (200, True, "to-decide"))
        self.board(lambda b: next(t for t in b["tickets"] if t["key"] == "SHOP-52")["group"] == "done" and not b["changing"])

    def test_a_ticket_fix_is_applied_and_undone(self):
        self.reply = reply(matter(members="ab"), fixes=[fix("set_ticket_status", key="SHOP-20", status="dropped")])
        [one] = self.look()["fixes"]
        self.assertEqual(self.post("apply", ids=[one["id"]])[1], {"ok": True, "message": "SHOP-20 is dropped.", "undo": [one["id"]]})
        page = self.wait(lambda p: p["applied"])
        self.assertEqual((page["fixes"], page["applied"][0]["undo"]), ([], True))
        self.assertTrue(self.post("undo_fix", id=one["id"])[1]["ok"])
        self.wait(lambda p: p["fixes"] and not p["applied"])
        self.assertFalse(opener.new_terminal.called)

    def test_a_ticket_fix_waits_for_no_collection(self):
        self.reply = reply(matter(members="ab"), fixes=[fix("set_ticket_status", key="SHOP-20", status="dropped")])
        [one] = self.look()["fixes"]
        self.now += 120
        begun, go, real = threading.Event(), threading.Event(), facts.collect
        self.addCleanup(go.set)
        with mock.patch.object(facts, "collect", lambda *args: (begun.set(), go.wait(60), real(*args))[2]):
            self.post("look")
            self.assertTrue(begun.wait(10))
            self.assertEqual(self.post("apply", ids=[one["id"]])[1]["message"], "SHOP-20 is dropped.")
            self.assertEqual(self.srv.pages.entries[self.root]["state"], "collecting")
            go.set()
            self.wait()

    def test_a_ticket_fix_is_applied_at_once_after_a_failed_collection(self):
        self.reply = reply(matter(members="ab"), fixes=[fix("set_ticket_status", key="SHOP-20", status="dropped")])
        [one] = self.look()["fixes"]
        self.now += 120
        with mock.patch.object(facts, "TIMEOUT", 0.01):
            self.post("look")
            page = self.wait(lambda p: p["warnings"])
        self.assertEqual((page["changes"], [f["id"] for f in page["fixes"]]), (0, [one["id"]]))
        [told] = [w for w in page["warnings"] if "Refresh" in w]
        self.assertIn("tickets, epics, runs, pull requests", told)
        self.assertEqual(self.post("apply", ids=[one["id"]])[1]["message"], "SHOP-20 is dropped.")
        self.assertFalse(opener.new_terminal.called)

    def test_a_ticket_begun_since_the_review_is_not_dropped(self):
        self.reply = reply(matter(members="ab"), fixes=[fix("set_ticket_status", key="SHOP-20", status="dropped")])
        [one] = self.look()["fixes"]
        next(t for t in self.tickets.board["tickets"] if t["key"] == "SHOP-20").update(stage="in-progress")
        self.srv.pages.boards.entries.clear()       # no list yet: one is taken first
        self.assertFalse(self.post("apply", ids=[one["id"]])[1]["ok"])
        self.assertEqual(self.tickets.count("move"), 0)
        self.wait(lambda p: p["fixes"] and "has begun" in p["fixes"][0]["note"])

    def test_the_page_says_when_no_review_starts_by_itself(self):
        real = facts.collect
        told = lambda page: [w for w in page["warnings"] if "Refresh" in w]
        for unread, says in ((["done", "items"], False), (["prs", "done"], True)):
            with mock.patch.object(facts, "collect", lambda *args: dict(real(*args), unread=unread)):
                self.post("review")
                page = self.wait(lambda p: any("did not see" in w for w in p["warnings"]) and bool(told(p)) == says)
            if says:
                self.assertIn("pull requests", told(page)[0])
                self.assertNotIn("finished", told(page)[0])
        self.now += 61
        self.post("refresh")        # no review, and it can all be read again
        self.wait(lambda p: not any("did not see" in w for w in p["warnings"]))

    def test_what_a_review_missed_says_why(self):
        real = facts.collect
        missed = lambda page: [w for w in page["warnings"] if "did not see" in w]
        for warnings, hint in (([], True), (["The tickets could not be read from GitHub (x)."], False)):
            with mock.patch.object(facts, "collect", lambda *args: dict(real(*args), unread=["done"], warnings=warnings)):
                self.post("review")
                page = self.wait(lambda p: missed(p) and p["warnings"][:len(warnings)] == warnings)
            self.assertIn("finished work", missed(page)[0])
            self.assertEqual("git fetch" in missed(page)[0], hint)

    def test_a_fix_that_ended_during_the_collection_is_not_proposed_again(self):
        self.reply = reply(matter(members="ab"), fixes=[fix("set_ticket_status", key="SHOP-20", status="dropped")])
        [one] = self.look()["fixes"]
        store.change("a", updated=self.now + 5)
        real, seen = facts.collect, []

        def slow(*args):
            found = real(*args)
            self.now += 5
            seen.append(self.post("apply", ids=[one["id"]])[1]["ok"])
            self.now += 5
            return found
        with mock.patch.object(facts, "collect", slow):
            self.post("review")
            self.wait(lambda p: self.asked == ["review", "review"])
        page = self.wait()
        self.assertEqual((seen, page["fixes"], len(page["applied"])), ([True], [], 1))

    def test_a_ticket_accepted_a_moment_ago_can_start(self):
        self.look()
        self.tickets.on["accept"] = lambda _: answer(tickets=[ticket("SHOP-52", stage="can-start", accepted="yes")])
        self.go.clear()
        self.tickets.on["list"] = lambda _: self.go.wait(15) and answer(False, "x")
        self.assertFalse(self.post("start", kind="start", target="SHOP-52")[1]["ok"])
        self.post("ticket", op="accept", args={"key": "SHOP-52", "seen": "x"})
        self.assertTrue(self.post("start", kind="start", target="SHOP-52")[1]["ok"])

    def test_a_full_issue_body_fits(self):
        self.look()
        self.tickets.on["edit"] = lambda args: answer(True, str(len(args["body"])))
        args = {"key": "SHOP-20", "body": "ש" * 65536, "seen": "x"}
        req = urllib.request.Request("http://127.0.0.1:%d/api" % self.srv.port, headers={"X-Cs-Key": self.srv.key}, data=json.dumps(
            {"action": "ticket", "project": self.root, "op": "edit", "args": args}, ensure_ascii=False).encode("utf-8"))
        with urllib.request.urlopen(req, timeout=15) as r:
            self.assertEqual(json.loads(r.read())["message"], "65536")

    def test_text_and_write(self):
        text = {"title": "x", "body": "Hi", "seen": "a", "sections": {}, "comments": []}
        self.tickets.on["show"] = lambda args: answer(tickets=[ticket(args["key"])], text=text)
        self.assertEqual(self.post("ticket_text", key="SHOP-20")[1]["text"], text)
        self.assertTrue(self.post("write", text="One\ntwo")[1]["ok"])
        prompt = opener.new_terminal.call_args[0][0]["prompt"]
        self.assertEqual((Path(self.root) / prompt.split()[-1]).read_text(encoding="utf-8"), "One\ntwo")

    def test_bad_changes_reach_nobody(self):
        self.look()
        before = len(self.tickets.calls)
        for action, body in (("ticket", {}), ("ticket", {"op": "rpc", "args": {}}), ("ticket", {"op": "list", "args": {}}), ("ticket", {"op": "move"}),
                             ("ticket", {"op": "accept", "args": {"key": "SHOP-52"}}), ("ticket", {"op": "create", "args": {"title": "x"}}),
                             ("ticket", {"op": "move", "args": {"key": "SHOP-52", "to": "dropped"}, "project": "/x"}), ("ticket_text", {}),
                             ("write", {"text": 3}), ("write", {"text": " \n"}), ("write", {}), ("undo_fix", {})):
            self.assertEqual(self.post(action, **body)[0], 400, (action, body))
        self.assertEqual(len(self.tickets.calls), before)
        self.assertFalse(self.post("undo_fix", id="ghost")[1]["ok"])

    def test_the_server_stays_until_a_change_ends(self):
        self.go.clear()
        srv = server.Server(idle=0, first_idle=0, poll=0.05)
        with mock.patch.object(srv.pages, "views", lambda *_: {}):
            args = {"key": "SHOP-52", "to": "dropped"}
            job = threading.Thread(target=srv.act, args=({"action": "ticket", "project": self.root, "op": "move", "args": args},), daemon=True)
            job.start()
            while not self.tickets.count("move"):
                time.sleep(0.01)
            run = threading.Thread(target=srv.run, daemon=True)
            run.start()
            run.join(0.5)
            self.assertTrue(run.is_alive())
            self.go.set()
            job.join(15)
            run.join(15)
            self.assertFalse(run.is_alive())


class ActionTest(PagesCase):
    def test_draft_returns_text_only_for_a_known_draft(self):
        self.look()
        code, body = self.post("draft", id="src:0:d1")
        self.assertEqual((code, body["text"], body["link"]), (200, "Hi Dana,\n\nBelow is the plan.", "https://mail.example.com/d1"))
        for ident in ("src:0:s1", "src:0:zz", "ticket:SHOP-20"):
            self.assertEqual(self.post("draft", id=ident)[0], 400)
        self.srv.stop()
        self.start()
        self.assertEqual(self.post("draft", id="src:0:d1")[1]["text"], body["text"])
        self.assertEqual(self.collected(), 2)

    def test_copy_and_close_with_undo(self):
        self.reply = reply(matter(members="ab"), verdicts={"rec:a": verdict("merge", "b")})
        self.look()
        self.assertEqual(self.post("close", ids=["b"], into="a")[0], 400)
        self.assertEqual(self.post("close", ids=["a"], into="b")[0], 200)
        self.assertEqual((store.load("a")["state"], store.load("b")["carry"][0]["facts"]), ("done", ["Provider B needs a contract."]))
        self.post("reopen", ids=["a"])
        self.assertEqual((store.load("a")["state"], store.load("b")["carry"]), ("open", []))

    def test_copy_and_close_refuses_a_session_that_changed(self):
        self.reply = reply(matter(members="ab"), verdicts={"rec:a": verdict("merge", "b")})
        self.look()
        store.change("a", updated=time.time() + 60)
        self.assertEqual(self.post("close", ids=["a"], into="b")[0], 400)
        self.assertEqual((store.load("a")["state"], store.load("b")["carry"]), ("open", []))

    def test_a_proposed_close_refuses_a_session_that_went_on(self):
        self.reply = reply(matter(members="ab"), verdicts={"rec:a": verdict("close"), "rec:b": verdict("close")})
        self.look()
        # The watcher still knows of no running session, as in the seconds after b went on.
        old = mock.patch.object(server.Server, "states", property(lambda _: {}, lambda *_: None), create=True)
        old.start()
        self.addCleanup(old.stop)
        self.running = {"b": {"state": "running"}}
        store.change("a", updated=time.time() + 60)
        for sid in "ab":
            code, body = self.post("close", ids=[sid], reviewed=True)
            self.assertEqual((code, store.load(sid)["state"]), (400, "open"))
            self.assertIn(sid.upper(), body["message"])
        self.assertEqual(self.post("close", ids=["a"])[0], 200)       # the owner's own Close always works

    def test_a_proposed_close_sees_what_happens_while_it_asks_what_runs(self):
        self.reply = reply(matter(members="ab"), verdicts={"rec:a": verdict("close")})
        self.look()
        me = threading.current_thread()

        def runtime(*_):
            if threading.current_thread() is me:
                store.change("a", updated=time.time() + 60)
            return {}
        with mock.patch("cs_tool.topics.runtime", runtime), self.assertRaises(server.BadRequest):
            self.srv.act({"action": "close", "project": self.root, "ids": ["a"], "reviewed": True})
        self.assertEqual(store.load("a")["state"], "open")

    def test_a_proposed_close_says_when_the_running_sessions_are_unknown(self):
        note = store.add_note("Old", None, self.root)["id"]
        self.reply = reply(matter(members=("a", "b", note)), verdicts={"rec:a": verdict("close"), "rec:" + note: verdict("close")})
        self.look()
        self.running = None
        code, body = self.post("close", ids=["a"], reviewed=True)
        self.assertEqual((code, store.load("a")["state"]), (400, "open"))
        self.assertIn("which sessions are running", body["message"])
        self.assertEqual(self.post("close", ids=[note], reviewed=True)[0], 200)

    def test_a_proposed_close_that_still_holds(self):
        self.reply = reply(matter(members="ab"), verdicts={"rec:a": verdict("close")})
        self.look()
        self.assertEqual(self.post("close", ids=["b"], reviewed=True)[0], 400)
        self.assertEqual((self.post("close", ids=["a"], reviewed=True)[0], store.load("a")["state"]), (200, "done"))

    def test_apply_start_and_the_owners_corrections(self):
        self.reply = reply(matter(members="ab"), fixes=[fix("clear_run", key="SHOP-31")])
        [one] = self.look()["fixes"]
        self.assertEqual(self.post("apply", ids=[one["id"]])[1]["ok"], True)
        self.assertTrue(opener.new_terminal.call_args[0][0]["prompt"].startswith("/notion-dev:align cs-"))
        code, body = self.post("start", kind="start", target="SHOP-20")
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertIn("/notion-dev:work SHOP-20", body["command"])
        self.post("dismiss", id=one["id"])
        self.assertEqual(self.wait(lambda p: p["dismissed"])["fixes"], [])
        self.post("dismiss", id=one["id"], back=True)
        self.wait(lambda p: p["fixes"])
        self.post("type", matter="m1", next="Call Dana", move="person", person="Dana")
        self.wait(lambda p: p["groups"][0]["title"] == "Waiting for Dana")
        self.assertEqual(self.post("add", text="Ask Lee", due="", matter="m1")[0], 200)
        asked = next(r["id"] for r in store.all_records()[0] if r["first_prompt"] == "Ask Lee")
        self.wait(lambda p: asked in [r["id"] for r in p["matters"][0]["members"]])
        self.post("close", ids=[asked])
        self.wait(lambda p: len(p["matters"][0]["members"]) == 2)
        note = store.add_note("Old", None, self.root)["id"]
        self.post("move", id=note, matter="m1")
        self.wait(lambda p: len(p["matters"][0]["members"]) == 3)
        self.assertEqual(self.post("edit_note", id=note, text="New", due="2099-01-01")[0], 200)
        self.assertEqual((store.load(note)["first_prompt"], store.load(note)["due"]), ("New", "2099-01-01"))

    def test_every_action_rejects_bad_input(self):
        self.look()
        self.add("other", cwd=self.repo("other"))
        before = {p.name: p.read_bytes() for p in store.home().rglob("*.json") if p.name != "projects.json"}
        for action, body in (("look", {"project": str(self.tmp)}), ("look", {"project": 4}), ("review", {"project": None}),
                             ("refresh", {"project": "/x"}), ("close", {"ids": []}), ("close", {"ids": "a"}), ("close", {"ids": ["ghost"]}),
                             ("close", {"ids": ["other"]}), ("close", {"ids": ["a"], "into": "b"}), ("close", {"ids": ["a"], "into": 3}),
                             ("reopen", {"ids": ["ghost"]}), ("reopen", {}), ("apply", {"ids": []}), ("apply", {"ids": [3]}),
                             ("dismiss", {"id": "ghost"}), ("dismiss", {}), ("move", {"id": "a", "matter": "m9"}),
                             ("move", {"id": "other", "matter": "m1"}), ("move", {"id": "ghost", "matter": "m1"}),
                             ("type", {"matter": "m9", "next": "x"}), ("type", {"matter": "m1", "next": "x", "move": "z"}),
                             ("type", {"matter": "m1", "next": 3}), ("start", {"kind": 3, "target": "SHOP-20"}), ("draft", {}),
                             ("edit_note", {"id": "a", "text": "x"}), ("edit_note", {"id": "ghost", "text": "x"}),
                             ("card", {}), ("seen", {}), ("card_action", {"index": 0}), ("done", {"id": "a"}),
                             ("add", {"text": "x", "due": "soon"}), ("add", {"text": "x", "matter": "m9"}), ("add", {"text": "x", "matter": 3}), ("add", {"text": "x", "matter": "m1", "due": "soon"}), ("add", {"text": "x", "project": str(self.tmp)})):
            self.assertEqual(self.post(action, **body)[0], 400, (action, body))
        for action, body in (("apply", {"ids": ["ghost"]}), ("start", {"kind": "start", "target": "SHOP-44"})):
            self.assertFalse(self.post(action, **body)[1]["ok"])
        after = {p.name: p.read_bytes() for p in store.home().rglob("*.json") if p.name != "projects.json"}
        self.assertEqual(before, after)
        self.assertFalse(opener.new_terminal.called)

    def test_add_note_with_due_and_project(self):
        self.assertEqual(self.post("add", text="later", due="2099-01-01")[0], 200)
        rec = next(r for r in store.all_records()[0] if r["kind"] == "note")
        self.assertEqual((rec["due"], rec["project"]), ("2099-01-01", self.root))

    def test_a_project_with_only_closed_topics_stays_in_the_selector(self):
        self.post("close", ids=["a", "b"])
        self.srv.update()
        self.assertEqual(self.srv.payload()["projects"], [{"id": self.root, "name": "demo"}])
        self.assertEqual([t["closed"] for t in self.srv.payload()["topics"]], [True, True])
