"""A repository, notion-dev's real facts program, a recorded reply: the page the window gets."""
import json
import os
import subprocess
import sys
import time
import unittest

from cs_tool import facts, pages, projects, review, store
from tests.base import ROOT, HomeCase

PROVIDER = ROOT.parent / "notion-dev" / "scripts" / "facts_card.py"
BRIEF = """---
type: Epic
---
# [SHOP-40] Export timeouts
Epic: https://notion.so/SHOP-40 · Status: open · Updated: 2026-12-26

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


@unittest.skipUnless(PROVIDER.is_file(), "needs the notion-dev plugin beside this one")
class EndToEndTest(HomeCase):
    def setUp(self):
        super().setUp()
        root = self.tmp / "my חנות shop"
        self.write(root / ".claude/notion-dev.config.json", json.dumps({
            "project": {"name": "Shop", "key": "SHOP"},
            "sources": [{"name": "Client mail", "rank": 1, "read": "true", "review": "cat mail.txt"}]}))
        ticket = lambda title, status, **more: dict({"title": title, "status": status}, **more)
        self.write(root / ".claude/notion-dev/tickets.json", json.dumps({"version": 1, "synced": "2026-12-30T09:00:00Z", "tickets": {
            "SHOP-40": ticket("Export timeouts", "In Progress", isEpic=True),
            "SHOP-44": ticket("Watch the timeouts", "In Progress", epic="SHOP-40")}}))
        self.write(root / ".claude/notion-dev/card-provider.json", json.dumps({
            "version": 1, "argv": [sys.executable, str(PROVIDER.with_name("card.py"))], "facts": [sys.executable, str(PROVIDER)]}))
        self.write(root / "knowledge/epic/SHOP-40-export.md", BRIEF)
        self.write(root / "mail.txt", MAIL)
        subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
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
        return {"overview": "One mail to Dana is not sent.", "parked": {}, "matters": [
            matter("new1", "Second provider", "you", step("Send the plan", "read_draft", "src:0:d1"), ["rec:plan", "rec:" + self.note], "src:0:d1"),
            matter("new2", "Export timeouts", "you", step("Ask for more logs", "open_session", "rec:logs"), ["rec:logs", "rec:follow"], "src:0:s1"),
            matter("new3", "Server upgrade", "parked", step(), ["rec:upgrade"], "rec:upgrade")],
            "verdicts": {"rec:plan": verdict("continue", "src:0:d1"), "rec:" + self.note: verdict("close", "src:0:d1"),
                         "rec:logs": verdict("continue", "src:0:s1"), "rec:follow": verdict("merge", "src:0:s1", "rec:logs"),
                         "rec:upgrade": verdict("close", "ticket:SHOP-44")},
            "fixes": [{"kind": "set_ticket_status", "args": {"key": "SHOP-44", "status": "implemented"}, "matter": "new2",
                       "reason": "Its verdict is recorded.", "evidence": ["epic:SHOP-40"]}]}

    def test_the_window_of_a_project(self):
        found = facts.collect(self.project, store.all_records()[0], {}, "2026-12-01T00:00:00Z")
        self.assertEqual([(i["id"], i["state"], i["subject"]) for i in found["items"]],
                         [("src:0:d1", "draft", "Plan — תוכנית"), ("src:0:s1", "sent", "Re: Logs")], found["warnings"])
        now = time.time()
        review.run(self.project, found, now, ask=self.reply, carry_text=lambda *_: ["The filter is level=warn."])
        view = pages.Pages(lambda _: None, lambda: None)
        page = view.view(self.project, {"facts": found, "state": "idle", "since": "2026-12-01T00:00:00Z"}, store.all_records()[0], {})

        matters = {m["title"]: m for m in page["matters"]}
        self.assertEqual(matters["Second provider"]["next"], {"text": "Send the plan", "kind": "read_draft", "target": "src:0:d1"})
        self.assertEqual(page["evidence"]["src:0:d1"]["state"], "draft")
        rows = {r["id"]: r for m in page["matters"] for r in m["members"]}
        self.assertEqual({i: r["verdict"] for i, r in rows.items()},
                         {"plan": "continue", self.note: "close", "logs": "continue", "follow": "merge", "upgrade": "close"})
        self.assertEqual((rows["follow"]["target"], rows["follow"]["carry"]), ("logs", ["The filter is level=warn."]))
        self.assertEqual([(f["kind"], f["args"]) for f in page["fixes"]], [("set_ticket_status", {"key": "SHOP-44", "status": "implemented"})])
        mine = [i for g in page["groups"] if g["move"] == "you" for i in g["matters"]]
        self.assertEqual({m["title"] for m in page["matters"] if m["id"] in mine}, {"Second provider", "Export timeouts"})
        self.assertEqual([(g["key"], [t["key"] for t in g["tickets"]]) for g in page["plan"]], [("SHOP-40", ["SHOP-44"])])
        self.assertEqual((page["with"], page["talk"], page["can_apply"]), (["Client mail"], True, True))
        self.assertNotIn("Below is the plan", "".join(
            f.read_text(encoding="utf-8") for f in (self.tmp / "cs").rglob("*") if f.is_file()))      # mail stays out of cs's files


if __name__ == "__main__":
    unittest.main()
