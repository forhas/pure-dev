"""A repository, notion-dev's real programs, a recorded reply: the page the window gets.

GitHub is a file here: every process below gets the fake `gh` of notion-dev's tests."""
import importlib.util
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from cs_tool import board, facts, fixes, pages, projects, review, store
from tests import demo
from tests.base import ROOT, HomeCase
from tests.test_page import NODE, PageCase

PROVIDER = ROOT.parent / "notion-dev" / "scripts" / "facts_card.py"
FAKES = ROOT.parent.parent / "scripts" / "tests"
# `gh api` is answered by fake_github.py, the rest by fake_gh.py.
GH = """import runpy, sys
sys.argv[0] = %r if sys.argv[1] == "api" else %r
runpy.run_path(sys.argv[0], run_name="__main__")
"""
# What the window's server does with one change of the page, in a process of its own.
CHANGE = """import json, sys
from cs_tool import board
body, boards = json.load(sys.stdin), board.Boards(lambda: None)
epic = {"tickets": [{"key": "SHOP-40", "number": 1, "accepted": "", "is_epic": True}]}
print(json.dumps(boards.change(body["project"], body["op"], board.checked(body["op"], body["args"], epic), board.as_left(body.get("left")))))
"""
BRIEF = """---
type: Epic
---
# [SHOP-40] Export timeouts
Epic: https://github.com/dana/shop/issues/1 · Status: open · Updated: 2026-12-26

## Next
In progress: [SHOP-44] Watch the timeouts, verdict recorded 2026-12-26
"""
MAIL = """== s1 · sent · 2026-12-18 14:14Z · me -> dana@example.com · Re: Logs
  The logs look good. == not · draft · a header
== d1 · draft · 2026-12-30 15:31Z · me -> dana@example.com · Plan — תוכנית
link: https://mail.example.com/d1
  Hi Dana,

  Below is the plan.
"""


@unittest.skipUnless(PROVIDER.is_file() and FAKES.is_dir(), "needs the notion-dev plugin beside this one")
class EndToEndTest(HomeCase):
    def setUp(self):
        super().setUp()
        root = self.tmp / "my חנות shop"
        self.write(root / ".claude/notion-dev.config.json", json.dumps({
            "project": {"name": "Shop", "key": "SHOP"}, "tickets": {"repo": "dana/shop", "owner": "dana", "delivers": False},
            "sources": [{"name": "Client mail", "rank": 1, "read": "true", "review": "cat mail.txt"}]}))
        spec = importlib.util.spec_from_file_location("fake_github", FAKES / "fake_github.py")
        fake = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fake)
        self.github = fake.World(self.tmp / "github.json", repo="dana/shop")
        self.write(self.tmp / "gh.py", GH % (str(FAKES / "fake_github.py"), str(FAKES / "fake_gh.py")))
        self.write(self.tmp / "gh.json", "{}")
        env = mock.patch.dict(os.environ, dict(self.github.env(), NOTION_DEV_GH_FAKE=str(self.tmp / "gh.py"),
                                               NOTION_DEV_FAKE_GH_WORLD=str(self.tmp / "gh.json")))
        env.start()
        self.addCleanup(env.stop)
        epic = self.github.add_issue("[SHOP-40] Export timeouts", "## Goal\nNo timeouts.\n\nDone when:\n- [SHOP-44] resolved\n", labels=["epic"])
        self.watch = self.github.add_issue("[SHOP-44] Watch the timeouts", "Look at the logs.", labels=["in progress"], parent=epic)
        self.retry = self.github.add_issue("[SHOP-45] Retry the export", "Try three times.", parent=epic)
        self.write(root / ".claude/notion-dev/card-provider.json", json.dumps({
            "version": 1, "argv": [sys.executable, str(PROVIDER.with_name("card.py"))], "facts": [sys.executable, str(PROVIDER)],
            "tickets": [sys.executable, str(PROVIDER.with_name("tickets.py")), "rpc"]}))
        self.write(root / "knowledge/epic/SHOP-40-export.md", BRIEF)
        self.write(root / "mail.txt", MAIL)
        for args in (["init", "-q", "--bare", str(self.tmp / "origin.git")], ["init", "-q", str(root)],
                     ["-C", str(root), "remote", "add", "origin", str(self.tmp / "origin.git")],
                     ["-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "init"],
                     ["-C", str(root), "push", "-q", "origin", "HEAD:refs/heads/main"]):
            subprocess.run(["git", *args], check=True, capture_output=True)
        self.project = projects.main_checkout(str(root))
        for sid, title, hours in (("logs", "Logs from Dana", 1), ("follow", "Timeout follow-up", 30), ("upgrade", "Server upgrade", 50),
                                  ("plan", "Provider plan", 2)):
            store.update(sid, lambda _: dict(store.new_record(sid), cwd=self.project, repo_root=self.project, topic=title, status="you",
                                             action="Go on", updated=time.time() - hours * 3600))
        self.note = store.add_note("The plan was sent to Dana", "", self.project)["id"]

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def reply(self, *_):
        step = lambda text="", kind="none", target="": {"text": text, "kind": kind, "target": target}
        verdict = lambda kind, evidence, target="": {"verdict": kind, "target": target, "reason": "Because.", "evidence": [evidence]}
        matter = lambda ident, title, move, nxt, members, evidence: {
            "id": ident, "title": title, "key": "", "state": "x", "move": move, "person": "", "next": nxt, "members": members, "evidence": [evidence]}
        return {"overview": "One mail to Dana is not sent.", "matters": [
            matter("new1", "Second provider", "you", step("Send the plan", "read_draft", "src:0:d1"), ["rec:plan", "rec:" + self.note], "src:0:d1"),
            matter("new2", "Export timeouts", "you", step("Ask for more logs", "open_session", "rec:logs"), ["rec:logs", "rec:follow"], "src:0:s1"),
            matter("new3", "Server upgrade", "parked", step(), ["rec:upgrade"], "rec:upgrade")],
            "verdicts": {"rec:plan": verdict("continue", "src:0:d1"), "rec:" + self.note: verdict("close", "src:0:d1"),
                         "rec:logs": verdict("continue", "src:0:s1"), "rec:follow": verdict("merge", "src:0:s1", "rec:logs"),
                         "rec:upgrade": verdict("close", "ticket:SHOP-44")},
            "fixes": [{"kind": "set_ticket_status", "args": {"key": "SHOP-44", "status": "merged"}, "matter": "new2",
                       "reason": "Its verdict is recorded.", "evidence": ["epic:SHOP-40"]}]}

    def look(self, boards):
        boards.look(self.project)
        end = time.monotonic() + 60
        while any(e["looking"] or e["queue"] for e in boards.entries.values()):
            self.assertLess(time.monotonic(), end)
            time.sleep(0.02)
        return boards.view(self.project, store.all_records()[0])

    def test_changes_of_tickets(self):
        boards = board.Boards(lambda: None, time.time)
        stage = lambda key: next(t for t in self.look(boards)["tickets"] if t["key"] == key)["stage"]
        change = lambda op, **args: boards.change(self.project, op, board.checked(op, args, boards.last(self.project)))
        self.assertEqual(stage("SHOP-45"), "to-decide")
        text = boards.text(self.project, "SHOP-45")
        self.assertIn("Try three times.", text["text"]["body"])
        done = change("accept", key="SHOP-45", seen=text["tickets"][0]["text_sha"])
        self.assertTrue(done["ok"], done["message"])
        self.assertEqual(stage("SHOP-45"), "can-start")
        done = change("hold", key="SHOP-45", reason="Dana is away — עד יום א'")
        self.assertTrue(done["ok"], done["message"])
        self.assertEqual(stage("SHOP-45"), "on-hold")
        refused = change("close_epic", key="SHOP-40")
        self.assertFalse(refused["ok"])
        self.assertTrue(refused["message"])
        made = change("create", title="Print the report", type="feature", body="Print it.", once="click-1")
        self.assertTrue(made["ok"], made["message"])

    @unittest.skipUnless(NODE, "needs node")
    def test_the_page_closes_an_epic_with_every_kind_of_open_ticket(self):
        add = lambda title, **more: self.github.add_issue(title, "Words.", parent=1, **more)
        bare, twins = add("Without a key"), [add("[SHOP-46] Twin"), add("[SHOP-46] Twin")]
        shown = self.look(board.Boards(lambda: None, time.time))
        (self.tmp / "demo").mkdir()
        demo_project, data = demo.payload(self.tmp / "demo")
        name = lambda path: json.dumps(path)[1:-1]
        data = json.loads(json.dumps(data).replace(name(demo_project), name(self.project)))
        data["pages"][self.project]["board"] = shown
        check = """answers.ticket = b => { const p = require("child_process").spawnSync(%s, ["-c", %s], {cwd: %s, input: JSON.stringify(b), encoding: "utf-8", env: {...process.env, PYTHONIOENCODING: "utf-8"}}); if (p.status) throw new Error(p.stderr); return JSON.parse(p.stdout); };
const field = name => all(pane(), e => e.dataset.k === name)[0], wait = () => new Promise(r => setImmediate(r));
pick(P); show("ticket:SHOP-40"); await press("Close epic\u2026"); for (const k of ["drop#%d", "dropSHOP-45"]) { const e = field(k); e.checked = true; e.on.change(); }
await all(pane(), e => e.attrs.class === "ask")[0].on.submit({preventDefault() {}}); for (let i = 0; i < 20 || underway.size; i++) await wait();
out.sent = sent.filter(b => b.action === "ticket").map(b => [b.op, b.args.key]); out.refused = [...refused.values()].map(x => x.text);""" % (
            json.dumps(sys.executable), json.dumps(CHANGE), json.dumps(str(ROOT)), twins[1])
        out = PageCase.run_page(self, check, data)
        self.assertEqual(out["refused"], [])
        self.assertEqual(sorted(out["sent"][:-1]), sorted([["edit", "SHOP-44"], ["move", "SHOP-45"], ["edit", "#%d" % bare],
                                                           ["edit", "#%d" % twins[0]], ["move", "#%d" % twins[1]]]))
        issues = self.github.load()["issues"]
        self.assertEqual({n: (i["state"], i["reason"] or "") for n, i in issues.items()}, {
            "1": ("closed", "completed"), str(self.watch): ("open", ""), str(self.retry): ("closed", "not_planned"),
            str(bare): ("open", ""), str(twins[0]): ("open", ""), str(twins[1]): ("closed", "not_planned")})
        self.assertEqual(issues["1"]["sub_issues"], [self.retry, twins[1]])

    @unittest.skipUnless(NODE, "needs node")
    def test_undo_leaves_what_another_computer_did_since(self):
        boards, claim = board.Boards(lambda: None, time.time), "refs/notion-dev/claims/%s"
        with self.github.edit() as world:       # a branch and a pull request of the ticket whose work has begun
            world["issues"][str(self.retry)]["labels"].append("in progress")
        self.github.add_pull("Retry", head="ticket/SHOP-45-retry")
        late = self.github.add_issue("[SHOP-46] Count the exports", "Words.", parent=1)
        shown = self.look(boards)
        (self.tmp / "demo").mkdir()
        demo_project, data = demo.payload(self.tmp / "demo")
        name = lambda path: json.dumps(path)[1:-1]
        data = json.loads(json.dumps(data).replace(name(demo_project), name(self.project)))
        data["pages"][self.project]["board"] = shown
        before = next(t for t in shown["tickets"] if t["key"] == "SHOP-45")["accepted"]
        # Somebody takes SHOP-46 on the other computer after the window read the tickets.
        take = """import json, sys
p = sys.argv[1]; w = json.load(open(p, encoding="utf-8")); sha = "c" * 40
w["commits"][sha] = {"message": json.dumps({"machine": "laptop", "checkout": "/x", "run": "r", "at": "2027-01-01T00:00:00Z"}), "tree": "", "parents": [], "committed": "2027-01-01T00:00:00Z"}
w["refs"][sys.argv[2]] = sha; json.dump(w, open(p, "w", encoding="utf-8"))"""
        check = """const run = (code, args, input) => { const p = require("child_process").spawnSync(%s, ["-c", code, ...args], {cwd: %s, input, encoding: "utf-8", env: {...process.env, PYTHONIOENCODING: "utf-8"}}); if (p.status) throw new Error(p.stderr); return p.stdout; };
answers.ticket = b => { const r = JSON.parse(run(%s, [], JSON.stringify(b))); for (const t of r.tickets) Object.assign(ticketOf(nameOf(t)), t); return r; };
const change = async (op, args) => { await sendTicket(op, args, "x"); const said = $("toast").firstElementChild.textContent, offer = !$("toast").lastElementChild.hidden; return [said, offer]; }, back = async () => { await $("toast").lastElementChild.on.click(); for (let i = 0; i < 20 || underway.size; i++) await new Promise(r => setImmediate(r)); return [$("toast").firstElementChild.textContent, !$("toast").lastElementChild.hidden]; };
pick(P); const seen = k => ticketOf(k).text_sha; out.good = [await change("accept", {key: "SHOP-45", seen: seen("SHOP-45")}), await back(), await change("hold", {key: "SHOP-45", reason: "Dana is away"}), await back()];
out.late = [await change("accept", {key: "SHOP-46", seen: seen("SHOP-46")})]; run(%s, [%s, %s]); out.late.push(await back());""" % (
            json.dumps(sys.executable), json.dumps(str(ROOT)), json.dumps(CHANGE), json.dumps(take), json.dumps(str(self.tmp / "github.json")), json.dumps(claim % "SHOP-46"))
        out = PageCase.run_page(self, check, data)
        self.assertEqual([offer for _, offer in out["good"]], [True, False, True, False], out)
        self.assertEqual(out["late"][1], ["SHOP-46 has changed since, so this can no longer be undone.", False])
        rows = {t["key"]: t for t in self.look(board.Boards(lambda: None, time.time))["tickets"]}
        self.assertEqual((rows["SHOP-45"]["accepted"], rows["SHOP-45"]["hold"]), (before, ""), out)
        self.assertEqual((rows["SHOP-46"]["accepted"], rows["SHOP-46"]["claim"]["machine"]), ("yes", "laptop"))

    @unittest.skipUnless(NODE, "needs node")
    def test_undo_of_a_closing_takes_back_all_of_it(self):
        add = lambda title, **more: self.github.add_issue(title, "Words.", parent=1, **more)
        late, last, kept = add("[SHOP-46] Count the exports"), add("[SHOP-47] Say how long it takes"), add("[SHOP-48] Keep the file")
        boards = board.Boards(lambda: None, time.time)
        self.look(boards)
        for key in ("SHOP-45", "SHOP-46", "SHOP-47", "SHOP-48"):
            self.assertTrue(boards.change(self.project, "accept", {"key": key, "seen": boards.text(self.project, key)["tickets"][0]["text_sha"]})["ok"])
        order = self.github.load()["issues"]["1"]["sub_issues"]
        shown = self.look(boards)
        (self.tmp / "demo").mkdir()
        demo_project, data = demo.payload(self.tmp / "demo")
        name = lambda path: json.dumps(path)[1:-1]
        data = json.loads(json.dumps(data).replace(name(demo_project), name(self.project)))
        data["pages"][self.project]["board"] = shown
        # SHOP-45 and SHOP-47 are dropped, the rest stays; then somebody changes SHOP-46 on GitHub.
        change = "import json,sys; p=sys.argv[1]; w=json.load(open(p,encoding='utf-8')); w['issues'][sys.argv[2]]['title']='[SHOP-46] Count them all'; json.dump(w,open(p,'w',encoding='utf-8'))"
        check = """const run = (code, args, input) => { const p = require("child_process").spawnSync(%s, ["-c", code, ...args], {cwd: %s, input, encoding: "utf-8", env: {...process.env, PYTHONIOENCODING: "utf-8"}}); if (p.status) throw new Error(p.stderr); return p.stdout; };
answers.ticket = b => { const r = JSON.parse(run(%s, [], JSON.stringify(b))); for (const t of r.tickets) { const old = DATA.pages[P].board.tickets.find(x => x.number === t.number); Object.assign(old, t); } return r; };
const field = name => all(pane(), e => e.dataset.k === name)[0], done = async () => { for (let i = 0; i < 40 || underway.size; i++) await new Promise(r => setImmediate(r)); };
pick(P); show("ticket:SHOP-40"); await press("Close epic\u2026"); for (const k of ["dropSHOP-45", "dropSHOP-47"]) { const e = field(k); e.checked = true; e.on.change(); }
await all(pane(), e => e.attrs.class === "ask")[0].on.submit({preventDefault() {}}); await done();
run(%s, [%s, %s]); sent.length = 0; await $("toast").lastElementChild.on.click(); await done(); out.said = $("toast").firstElementChild.textContent; out.sent = sent.filter(b => b.action === "ticket").map(b => [b.op, b.args.key]);""" % (
            json.dumps(sys.executable), json.dumps(str(ROOT)), json.dumps(CHANGE), json.dumps(change), json.dumps(str(self.tmp / "github.json")), json.dumps(str(late)))
        out = PageCase.run_page(self, check, data)
        issues = self.github.load()["issues"]
        self.assertEqual(out["sent"][0], ["move", "SHOP-40"])
        self.assertEqual({n: i["state"] for n, i in issues.items() if n in ("1", *map(str, order))}, dict.fromkeys(["1", *map(str, order)], "open"))
        self.assertEqual(issues["1"]["sub_issues"], [n for n in order if n != late])       # each at its place
        self.assertEqual(out["said"], "SHOP-40 is open again, and SHOP-44, SHOP-45, SHOP-47 and SHOP-48 are back. Not put back: SHOP-46 has changed since, so this can no longer be undone.")

    def test_a_fix_of_a_ticket_reaches_github_and_comes_back(self):
        found = facts.collect(self.project, store.all_records()[0], {}, "2026-12-01T00:00:00Z")
        now = time.time()
        review.run(self.project, found, now, ask=self.reply, carry_text=lambda *_: [])
        boards = board.Boards(lambda: None, time.time)
        change = lambda op, args, check=None: boards.change(self.project, op, args, check)
        seen = boards.text(self.project, "SHOP-44")["tickets"][0]["text_sha"]
        self.assertTrue(change("accept", {"key": "SHOP-44", "seen": seen})["ok"])     # only an accepted one can be taken again
        [fix] = review.load(self.project)["review"]["fixes"]
        state = lambda: self.github.load()["issues"][str(self.watch)]["state"]
        self.assertEqual(state(), "open")
        ok, message = fixes.apply(self.project, [fix["id"]], found, now + 1, boards)
        self.assertTrue(ok, message)
        self.assertEqual(state(), "closed")
        ok, message = fixes.undo(self.project, fix["id"], change)
        self.assertTrue(ok, message)
        self.assertEqual(state(), "open")

    def test_the_window_of_a_project(self):
        found = facts.collect(self.project, store.all_records()[0], {}, "2026-12-01T00:00:00Z")
        self.assertEqual([(i["id"], i["state"], i["subject"]) for i in found["items"]],
                         [("src:0:d1", "draft", "Plan — תוכנית"), ("src:0:s1", "sent", "Re: Logs")], found["warnings"])
        now = time.time()
        review.run(self.project, found, now, ask=self.reply, carry_text=lambda *_: ["The filter is level=warn."])
        view = pages.Pages(lambda _: None, lambda: None)
        self.look(view.boards)
        page = view.view(self.project, {"facts": found, "state": "idle", "since": "2026-12-01T00:00:00Z"}, store.all_records()[0], {})

        matters = {m["title"]: m for m in page["matters"]}
        self.assertEqual(matters["Second provider"]["next"], {"text": "Send the plan", "kind": "read_draft", "target": "src:0:d1"})
        self.assertEqual(page["evidence"]["src:0:d1"]["state"], "draft")
        rows = {r["id"]: r for m in page["matters"] for r in m["members"]}
        self.assertEqual({i: r["verdict"] for i, r in rows.items()},
                         {"plan": "continue", self.note: "close", "logs": "continue", "follow": "merge", "upgrade": "close"})
        self.assertEqual((rows["follow"]["target"], rows["follow"]["carry"]), ("logs", ["The filter is level=warn."]))
        self.assertEqual([(f["kind"], f["args"]) for f in page["fixes"]], [("set_ticket_status", {"key": "SHOP-44", "status": "merged"})])
        mine = [i for g in page["groups"] if g["move"] == "you" for i in g["matters"]]
        self.assertEqual({m["title"] for m in page["matters"] if m["id"] in mine}, {"Second provider", "Export timeouts"})
        self.assertEqual({t["key"]: t["group"] for t in page["board"]["tickets"]},
                         {"SHOP-40": "", "SHOP-44": "in-progress", "SHOP-45": "to-decide"})
        self.assertEqual((page["board"]["offline"], page["warnings"]), ("", []))
        self.assertEqual((page["with"], page["talk"]), (["Client mail"], True))
        self.assertNotIn("Below is the plan", "".join(
            f.read_text(encoding="utf-8") for f in (self.tmp / "cs").rglob("*") if f.is_file()))      # mail stays out of cs's files


if __name__ == "__main__":
    unittest.main()
