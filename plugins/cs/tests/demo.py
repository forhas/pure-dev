"""A project with invented data, reviewed by a canned reply: for the page tests, and to look at the window.

    python3 -m tests.demo        serves the window with it (nothing of the real cs is read or written)
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

from cs_tool import facts, judge, projects, review, server, store
from tests.base import ROOT

FACTS = ROOT / "tests" / "fixtures" / "facts-basic.json"
BOARD = ROOT / "tests" / "fixtures" / "board-basic.json"
DAY = 86400


def _verdict(kind, reason, evidence, target=""):
    return {"verdict": kind, "target": target and "rec:" + target, "reason": reason, "evidence": evidence}


def _matter(ident, title, key, state, move, step, members, evidence, person=""):
    return {"id": ident, "title": title, "key": key, "state": state, "move": move, "person": person,
            "next": dict(zip(("text", "kind", "target"), step)), "members": ["rec:" + m for m in members], "evidence": evidence}


def reply(note):
    return {
        "overview": "Two mails to Dana are written but not sent. The server upgrade is done, and only its recording is left.",
        "matters": [
            _matter("m1", "Export timeouts", "SHOP-40", "The epic's goals are both met. What is left are questions about two short "
                    "outages. Your last mail about them was on Dec 18, and Dana has not answered.", "you",
                    ("Send the follow-up mail to Dana", "read_draft", "src:0:d2"), ["logs", "timeout", "upgrade-logs", "retry"],
                    ["src:0:s1", "src:0:r1", "src:0:d2"]),
            _matter("m2", "Second payment provider", "SHOP-12", "You reviewed the plan and wrote it up. Dana has not received it.", "you",
                    ("Send the plan to Dana", "read_draft", "src:0:d1"), ["pay", note], ["src:0:d1", "epic:SHOP-12"]),
            _matter("m3", "Server upgrade", "SHOP-51", "Both servers run the new version. The run stopped before it wrote down the results.",
                    "you", ("Finish recording the ticket", "finish_run", "run:SHOP-51"), [], ["run:SHOP-51"]),
            _matter("m4", "New shipping rates", "", "You asked Lee for the rate table on Dec 22.", "person",
                    ("Lee sends the rate table", "none", ""), ["rates"], ["rec:rates"], "Lee"),
            _matter("m5", "Lockfile integrity", "", "The draft pull request is held on purpose.", "parked",
                    ("Nothing to do until the next full release", "open_pr", "pr:193"), [], ["pr:193"])],
        "verdicts": {
            "rec:logs": _verdict("continue", "It holds the log analysis, and the open questions belong to it.", ["src:0:s1"]),
            "rec:timeout": _verdict("merge", "The logs it waits for arrived on Dec 16.", ["src:0:r1"], "logs"),
            "rec:upgrade-logs": _verdict("close", "The upgrade finished, and the logs were read.", ["ticket:SHOP-51", "src:0:s1"]),
            "rec:retry": _verdict("keep", "It measures retries, which is not finished.", ["rec:retry"]),
            "rec:pay": _verdict("continue", "The plan was written here.", ["src:0:d1"]),
            "rec:" + note: _verdict("close", "The mailbox has only a draft of this mail, so the note is wrong.", ["src:0:d1"])},
        "fixes": [
            {"kind": "set_ticket_status", "args": {"key": "SHOP-44", "status": "merged"}, "matter": "m1",
             "reason": "Its result was recorded on Dec 26.", "evidence": ["ticket:SHOP-44", "epic:SHOP-40"]},
            {"kind": "clear_run", "args": {"key": "SHOP-31"}, "matter": "", "reason": "Its pull request is merged, and the ticket is done.",
             "evidence": ["run:SHOP-31", "ticket:SHOP-31"]}]}


def build(folder):
    """The project and its review under CS_HOME. Return (project, a server that is not running)."""
    root = Path(folder) / "Demo shop"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
    project, now = projects.main_checkout(str(root)), time.time()

    def add(sid, title, days, **fields):
        base = dict(store.new_record(sid), cwd=project, repo_root=project, topic=title, status="you", updated=now - days * DAY)
        store.update(sid, lambda _: dict(base, **fields))

    add("logs", "Logs from Dana", 3, action="Send the draft", later=["Ask for a second log run"], refs=["SHOP-40"],
        context="The log analysis shows two short outages at night.")
    add("timeout", "SHOP-40 timeout follow-up", 15, action="Wait for the logs", status="other", person="Dana")
    add("upgrade-logs", "Server upgrade and SHOP-44 logs", 10, status="none")
    add("retry", "Measure the retries", 6, action="Count the retries per day")
    add("pay", "Payment provider re-plan", 1, action="Send the email")
    add("rates", "Shipping rates", 9, action="Lee sends the rate table", status="other", person="Lee")
    add("old", "Fix the search index", 12, state="done", closed_at=now - 2 * DAY)
    note = store.add_note("Plan mail to Dana was sent on Dec 15", "", project)["id"]
    store.change(note, updated=now - 14 * DAY)
    with mock.patch.object(facts, "_provided", lambda *_: (json.loads(FACTS.read_text(encoding="utf-8")), "")):
        found = facts.collect(project, store.all_records()[0], {}, projects.visit(project))
    review.run(project, found, now - 240, ask=lambda *_: reply(note),
               carry_text=lambda *_: ["The exact log filter Dana was asked to run is level=warn.", "The outages were in the nights of Dec 9 and 11."])
    srv = server.Server(idle=3600, first_idle=3600)
    srv.asked, srv.states = True, {"pay": {"state": "open"}}
    srv.pages.entries[project] = {"state": "idle", "facts": found, "at": now + 10 ** 6, "asked": False, "judge": False,
                                  "since": projects.visit(project)}
    srv.pages.boards._take(srv.pages.boards._entry(project), Tickets().list(), None)
    srv.pages.boards.entries[project]["at"] = now + 10 ** 6
    return project, srv


class Tickets:
    """The provider's `tickets` command for the demo: takes 3 seconds for a change, and knows only moves."""

    def __init__(self):
        self.board = json.loads(BOARD.read_text(encoding="utf-8"))
        self.board["synced"] = projects._iso(time.time())

    def list(self):
        return self.reply(True, board=json.loads(json.dumps(self.board)))

    @staticmethod
    def reply(ok, message="", tickets=(), board=None, text=None, undo=None):
        return {"version": 1, "ok": ok, "message": message, "tickets": list(tickets), "board": board, "text": text, "undo": undo}

    def __call__(self, root, body, timeout):
        op, args = body["op"], body["args"]
        if op == "list":
            return self.list(), None
        row = next((t for t in self.board["tickets"] if (t["key"] or "#%d" % t["number"]) == args.get("key")), None)
        if op == "show" and row:
            text = "## Requirements\n\n%s.\n\n## Acceptance criteria\n\n- [ ] It works.\n" % row["title"]
            return self.reply(True, tickets=[row], text={"title": row["title"], "body": text, "seen": "demo", "sections": {}, "comments": [
                {"by": "dana", "at": row["updated"], "kind": "", "text": "Thank you."}]}), None
        time.sleep(3)
        if op != "move" or not row:
            return self.reply(False, "The demo cannot do this."), None
        stages = {"ready": "can-start", "to-decide": "to-decide", "in-progress": "in-progress", "merged": "merged", "dropped": "dropped"}
        was = {"can-start": "ready"}.get(row["stage"], row["stage"])
        row.update(stage=stages[args["to"]], open=args["to"] not in ("merged", "dropped"))
        return self.reply(True, "%s is %s." % (args["key"], row["stage"]), [dict(row)],
                          undo={"op": "move", "args": {"key": args["key"], "to": was}} if was in stages else None), None


def payload(folder):
    """What the window gets for it."""
    project, srv = build(folder)
    srv.update()
    srv.http.server_close()
    return project, srv.payload()


def main():
    folder = tempfile.mkdtemp()
    os.environ["CS_HOME"] = os.path.join(folder, "cs")
    _, srv = build(folder)
    with mock.patch("cs_tool.card.request", Tickets()), mock.patch("cs_tool.topics.runtime", lambda *_: {"pay": {"state": "open", "pid": 0, "name": ""}}), \
            mock.patch("cs_tool.opener.new_terminal", lambda rec: print("would open:", rec.get("prompt") or rec["id"])):
        print(srv.url, flush=True)
        srv.run()


if __name__ == "__main__":
    main()
