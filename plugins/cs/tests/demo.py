"""A project with invented data, reviewed by a canned reply: for the page tests, and to look at the window.

    python3 -m tests.demo [scene]    serves the window with it (nothing of the real cs is read or written)

The scenes are other Boards: shop (the default), small (the one of the tests), empty, big, offline, unread.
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


def build(folder, tickets=None):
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
    srv.pages.boards._take(srv.pages.boards._entry(project), (tickets or Tickets()).list(), None)
    srv.pages.boards.entries[project]["at"] = now + 10 ** 6
    return project, srv


def _days_ago(days):
    return projects._iso(time.time() - days * DAY)


def _ticket(number, title, stage, epic="", days=5, **more):
    row = json.loads(BOARD.read_text(encoding="utf-8"))["tickets"][2]
    row.update(key="SHOP-%d" % number, number=number, title=title, type="feature", epic=epic, stage=stage, url="https://github.com/example/shop/issues/%d" % number,
               open=stage not in ("merged", "delivered", "done", "dropped"), accepted="no" if stage == "to-decide" else "yes",
               created=_days_ago(days + 9), updated=_days_ago(days), text_sha="sha-%d" % number)
    row["closed"] = "" if row["open"] else row["updated"]
    row["waits_for"] = [{"key": "SHOP-%d" % n, "title": "", "open": n > 0, "dropped": False} for n in more.pop("waits", ())]
    return dict(row, **more)


def shop():
    """A Board with something in every group."""
    here = {"machine": "laptop", "at": _days_ago(1), "mine": True}
    pull = ["https://github.com/example/shop/pull/188"]
    rows = [
        _ticket(46, "Retry a failed export once before reporting it", "can-start", "SHOP-40"),
        _ticket(14, "Send refunds to the provider that took the payment", "can-start", "SHOP-12"),
        _ticket(59, "להציג את מחיר המשלוח לפני התשלום (checkout)", "can-start", "SHOP-65"),
        _ticket(52, "Remove the old image resizer", "can-start"),
        _ticket(13, "Charge cards through the second provider", "in-progress", "SHOP-12", 0, claim=here, prs=pull),
        _ticket(51, "Upgrade both servers", "in-progress", days=3, prs=["https://github.com/example/shop/pull/216"]),
        _ticket(17, "Check the currency before charging", "can-start", "SHOP-12", 1, claim=dict(here, machine="office-pc", mine=False), under_way=True),
        _ticket(47, "Show export progress to the customer", "blocked", "SHOP-40", waits=[46]),
        _ticket(45, "Turn on export batching", "on-hold", "SHOP-40", hold="Dana confirms the time window first"),
        _ticket(15, "Pick the provider by country", "blocked", "SHOP-12", waits=[13, 14]),
        _ticket(62, "Remember the delivery address", "needs-detail", "SHOP-60", questions=["For guests too?", "For how long?"]),
        _ticket(61, "One-page checkout form", "to-decide", "SHOP-60", accepted="changed"),
        _ticket(57, "Warn when the disk is almost full", "to-decide", days=2),
        _ticket(58, "Ask before deleting old exports", "to-decide", days=1),
        _ticket(31, "Export button does nothing on a phone", "to-decide", key="", type=""),
        _ticket(66, "Orders without a customer", "to-decide", problem="This issue could not be read (KeyError)."),
        _ticket(43, "Show the customer when an export will be ready", "merged", "SHOP-40", 3),
        _ticket(44, "Log the reason when an export times out", "merged", "SHOP-40", 5),
        _ticket(41, "Measure how long exports take", "delivered", "SHOP-40", 19, release="3.4.8"),
        _ticket(16, "Store which provider took a payment", "delivered", "SHOP-12", 24, release="3.4.7"),
        _ticket(18, "Print invoices in colour", "dropped", days=30)]
    dana = {"kind": "external", "key": "", "text": "Dana signs the contract", "met": False}

    def epic(number, title, goal, active, **more):
        inside = [t for t in rows if t["epic"] == "SHOP-%d" % number]
        rows.append(_ticket(number, title, "open", is_epic=True))
        return dict({"key": "SHOP-%d" % number, "title": title, "goal": goal, "done_when": [], "order": [t["key"] for t in inside], "goal_state": "open", "goal_errors": [],
                     "done": sum(not t["open"] for t in inside), "total": len(inside), "active": active, "url": rows[-1]["url"], "stage": "open"}, **more)
    epics = [epic(40, "Export timeouts", "No customer waits for an export without knowing why.", True),
             epic(12, "Second payment provider", "Payments keep working when one provider is down.", True, done_when=[dana]),
             epic(60, "Checkout redesign", "Checkout fits on one page.", False),
             epic(65, "Delivery prices", "", False, goal_state="invalid", goal_errors=["\u201cSHOP-59 looks good\u201d names no state"])]
    return {"version": 2, "repo": "example/shop", "synced": _days_ago(0), "owner": "example", "delivers": True, "tickets": rows, "epics": epics,
            "start_next": [{"key": "SHOP-46", "reason": "1 ticket waits for it"}, {"key": "SHOP-14", "reason": "1 ticket waits for it"},
                           {"key": "SHOP-59", "reason": "Next in SHOP-65, which has 1 ticket left"}, {"key": "SHOP-52", "reason": "No epic, nothing waits for it"}],
            "nudges": [{"kind": "stale", "key": "SHOP-51", "text": "SHOP-51 is in progress, but nothing has happened for 3 days.", "since": _days_ago(3)}]}


def big():
    board, stages = shop(), ("can-start", "can-start", "blocked", "to-decide", "merged", "delivered", "needs-detail", "delivered", "delivered", "dropped")
    rows = [_ticket(n, "Invented ticket number %d, with a title of the usual length" % n, stages[n % 10], ("", "SHOP-40", "SHOP-12")[n % 3], n % 90, waits=[100] if n % 10 == 2 else [])
            for n in range(100, 380)]
    board["tickets"] += rows
    board["start_next"] += [{"key": t["key"], "reason": "No epic, nothing waits for it"} for t in rows if t["stage"] == "can-start"]
    return board


def small():
    return dict(json.loads(BOARD.read_text(encoding="utf-8")), synced=_days_ago(0))


def empty():
    return dict(small(), tickets=[], epics=[], start_next=[], nudges=[])


SCENES = {"shop": shop, "small": small, "empty": empty, "big": big, "offline": lambda: dict(shop(), synced=_days_ago(.13)), "unread": lambda: None}


class Tickets:
    """The provider's `tickets` command for the demo: takes 3 seconds for a change, knows the changes of the Board, and
    refuses SHOP-58, whose text \u201csomebody\u201d changed."""

    def __init__(self, scene="small", seconds=3):
        self.board, self.seconds = SCENES[scene](), seconds
        self.offline = "GitHub cannot be reached. Check the connection." if scene in ("offline", "unread") else ""

    def list(self):
        if self.board and not self.offline:
            self.board["synced"] = _days_ago(0)
        return self.reply(not self.offline, self.offline, board=json.loads(json.dumps(self.board)))

    @staticmethod
    def reply(ok, message="", tickets=(), board=None, text=None, undo=None):
        return {"version": 1, "ok": ok, "message": message, "tickets": list(tickets), "board": board, "text": text, "undo": undo}

    def find(self, key):
        return next((t for t in self.board["tickets"] if (t["key"] or "#%d" % t["number"]) == key), None)

    def __call__(self, root, body, timeout):
        op, args = body["op"], body["args"]
        if op == "list":
            return self.list(), None
        rows = [self.find(key) for key in args.get("keys") or [args.get("key")]]
        if op == "show" and rows[0]:
            text = "## Requirements\n\n%s.\n\n## Acceptance criteria\n\n- [ ] It works.\n" % rows[0]["title"]
            return self.reply(True, tickets=rows, text={"title": rows[0]["title"], "body": text, "seen": "demo", "sections": {}, "comments": [
                {"by": "dana", "at": rows[0]["updated"], "kind": "", "text": "Thank you."}]}), None
        time.sleep(self.seconds)
        if op not in ("move", "accept", "deliver") or not all(rows):
            return self.reply(False, "The demo cannot do this."), None
        if args.get("key") == "SHOP-58":
            return self.reply(False, "The text of SHOP-58 changed since you saw it: read the newer text and accept that."), None
        stages, row = {"ready": "can-start", "to-decide": "to-decide", "in-progress": "in-progress", "merged": "merged", "dropped": "dropped"}, rows[0]
        undo = {"can-start": "ready"}.get(row["stage"], row["stage"])
        for t in rows:
            t["stage"] = "delivered" if op == "deliver" else "can-start" if op == "accept" else stages[args["to"]]
            t.update(open=t["stage"] not in ("merged", "dropped", "delivered"), release=args.get("release", ""), closed=_days_ago(0),
                     accepted="no" if t["stage"] == "to-decide" else "yes", key=t["key"] or "SHOP-67", epic=args.get("epic") or t["epic"])
        ready = [t["key"] for t in self.board["tickets"] if t["stage"] == "can-start"]
        self.board["start_next"] = [e for e in self.board["start_next"] if e["key"] in ready]
        self.board["start_next"] += [{"key": k, "reason": "No epic, nothing waits for it"} for k in ready if k not in [e["key"] for e in self.board["start_next"]]]
        said = "Delivered in %s: %s." % (args["release"], ", ".join(args["keys"])) if op == "deliver" else "%s %s." % (
            row["key"], {"can-start": "can start", "to-decide": "is in To decide"}.get(row["stage"], "is " + row["stage"]))
        back = {"op": "move", "args": {"key": row["key"], "to": undo, **({"seen": row["text_sha"]} if undo == "ready" else {})}}
        return self.reply(True, said, json.loads(json.dumps(rows)), undo=back if op != "deliver" and undo in stages else None), None


def payload(folder):
    """What the window gets for it."""
    project, srv = build(folder)
    srv.update()
    srv.http.server_close()
    return project, srv.payload()


def main(scene="shop"):
    folder, tickets = tempfile.mkdtemp(), Tickets(scene)
    os.environ["CS_HOME"] = os.path.join(folder, "cs")
    _, srv = build(folder, tickets)
    with mock.patch("cs_tool.card.request", tickets), mock.patch("cs_tool.topics.runtime", lambda *_: {"pay": {"state": "open", "pid": 0, "name": ""}}), \
            mock.patch("cs_tool.opener.new_terminal", lambda rec: print("would open:", rec.get("prompt") or rec["id"])):
        print(srv.url, flush=True)
        srv.run()


if __name__ == "__main__":
    main(*sys.argv[1:2])
