import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from cs_tool import facts, judge, opener, pages, review, server, store
from tests.test_facts import BASIC, FactsCase
from tests.test_judge import fix, matter, reply, verdict

DEMO = json.loads(BASIC.read_text(encoding="utf-8"))
SUMMARY = {"topic": "Work", "status": "you", "person": "", "action": "Go on", "later": [], "context": "", "refs": []}


class PagesCase(FactsCase):
    def setUp(self):
        super().setUp()
        self.now = time.time()
        self.asked, self.reply = [], reply(matter(members="ab"))
        self.hold = threading.Event()
        self.hold.set()
        for target, value in (("cs_tool.topics.runtime", lambda *a: {}),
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
        self.assertTrue(page["plan"])

    def test_plan(self):
        found = json.loads(json.dumps(DEMO))
        found["epics"][0]["open"] = False      # SHOP-12
        plan = pages.plan(found, {"SHOP-45": "until batching is turned on"})
        rows = {g["key"]: {t["key"]: (t["start"], t["why"]) for t in g["tickets"]} for g in plan}
        self.assertEqual(rows, {
            "SHOP-40": {"SHOP-44": (False, "Already started"), "SHOP-45": (False, "until batching is turned on")},
            "": {"SHOP-13": (False, "blocked in the plan of SHOP-12"), "SHOP-20": (True, ""), "SHOP-51": (False, "Already started")}})
        self.assertEqual((plan[-1]["title"], plan[-1]["note"]), ("No open epic", "3 open tickets, 1 can start"))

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
        self.srv.states = {"b": {"state": "running"}}
        store.change("a", updated=time.time() + 60)
        for sid in "ab":
            code, body = self.post("close", ids=[sid], reviewed=True)
            self.assertEqual((code, store.load(sid)["state"]), (400, "open"))
            self.assertIn(sid.upper(), body["message"])
        self.assertEqual(self.post("close", ids=["a"])[0], 200)       # the owner's own Close always works

    def test_a_proposed_close_that_still_holds(self):
        self.reply = reply(matter(members="ab"), verdicts={"rec:a": verdict("close")})
        self.look()
        self.srv.states = {}
        self.assertEqual(self.post("close", ids=["b"], reviewed=True)[0], 400)
        self.assertEqual((self.post("close", ids=["a"], reviewed=True)[0], store.load("a")["state"]), (200, "done"))

    def test_apply_start_and_the_owners_corrections(self):
        self.reply = reply(matter(members="ab"), fixes=[fix("clear_run", key="SHOP-31")])
        [one] = self.look()["fixes"]
        self.assertEqual(self.post("apply", ids=[one["id"]])[1]["ok"], True)
        self.assertTrue(opener.new_terminal.call_args[0][0]["prompt"].startswith("/notion-dev:align cs-"))
        code, body = self.post("start", kind="start", target="SHOP-20")
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertIn("/notion-dev:ticket SHOP-20", body["command"])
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
