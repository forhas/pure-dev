"""A project with invented data, reviewed by a canned reply: for the page tests, and to look at the window.

    python3 -m tests.demo [scene]    serves the window with it (nothing of the real cs is read or written)

The scenes are other Boards: shop (the default), small (the one of the tests), empty, big, offline, unread.
In shop the first save of the text of SHOP-46 finds a newer one, and a new ticket called "refuse" is refused.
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
        _ticket(66, "Orders without a customer", "to-decide", problem="This issue could not be read.", text_sha=""),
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
    epics = [epic(40, "Export timeouts", "No customer waits for an export without knowing why.", True, done_when=[
                 {"kind": "ticket", "key": "SHOP-43", "text": "resolved", "met": True}, {"kind": "ticket", "key": "SHOP-46", "text": "resolved", "met": False},
                 {"kind": "external", "key": "", "text": "Dana confirms the time window", "met": False}]),
             epic(12, "Second payment provider", "Payments keep working when one provider is down.", True, done_when=[dana]),
             epic(60, "Checkout redesign", "Checkout fits on one page.", False),
             epic(65, "Delivery prices", "", False, goal_state="invalid", goal_errors=["unparsed Done when item: SHOP-59 looks good"])]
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


TEXT = """## Requirements

When an export fails, it runs **once more** after a minute. The customer hears about it only if the second try fails too, see SHOP-47.

## Acceptance criteria

- [x] A failed export runs again exactly once
- [ ] The log shows both tries
  - with the time of each
  - and the reason
- [ ] The customer gets one message, not two

## Context

The worker stops at `export/run.py:88`. [The log of Dec 9](https://example.com/logs/9) shows it:

```
21:04:11 export 5512 failed: timeout after 30 s
21:04:11 mail sent to customer
```

> Dana: "We get the same mail twice a night."
"""
TEXTS = {
    "SHOP-46": TEXT, "SHOP-57": "The server was full on Dec 20, and nobody knew before the exports stopped.\n\nA mail at 90 % is enough.",
    "SHOP-61": "## Requirements\n\nAddress, delivery and payment are on one page.\n\n## Acceptance criteria\n\n- [ ] One page\n- [ ] It works without an account",
    "SHOP-59": "## דרישות\n\nהלקוח רואה את מחיר המשלוח לפני התשלום, גם במסך checkout הקטן.\n\n"
               "## קריטריונים\n\n- [x] המחיר מופיע ליד הכתובת\n- [ ] משלוח חינם מסומן ב-`FREE`\n\n```\nshipping.price(order)\n```",
    "SHOP-52": "\n\n".join("## Part %d\n\n%s\n\n- %s\n- %s" % (n, "The resizer still runs for every picture, although nothing reads its files any more. " * 4, "Remove `resize_%d.py` and its tests" % n, "Look for links to the old names") for n in range(1, 9)),
    "SHOP-40": "## Goal\n\nNo customer waits for an export without knowing why.\n\nDone when:\n- [SHOP-43] resolved\n- [SHOP-46] resolved\n- external: Dana confirms the time window — open\n\n## Context\n\nThe mails of December.",
    "SHOP-65": "## Goal\n\nDone when:\n- SHOP-59 looks good"}
STAGES = {"ready": "can-start", "to-decide": "to-decide", "in-progress": "in-progress", "merged": "merged", "dropped": "dropped"}


class Tickets:
    """The provider's `tickets` command for the demo: takes 3 seconds for a change and one for a text, keeps what is changed, and
    refuses SHOP-58, whose text \u201csomebody\u201d changed."""

    def __init__(self, scene="small", seconds=3):
        self.board, self.seconds, self.texts, self.raced, self.made = SCENES[scene](), seconds, dict(TEXTS), False, {}
        self.offline = "GitHub cannot be reached. Check the connection." if scene in ("offline", "unread") else ""

    def list(self):
        if self.board and not self.offline:
            self.board["synced"] = _days_ago(0)
        return self.reply(not self.offline, self.offline, board=json.loads(json.dumps(self.board)))

    @staticmethod
    def reply(ok, message="", tickets=(), board=None, text=None, undo=None):
        return {"version": 1, "ok": ok, "message": message, "tickets": json.loads(json.dumps(list(tickets))), "board": board, "text": text, "undo": undo}

    def find(self, key):
        return next((t for t in self.board["tickets"] if (t["key"] or "#%d" % t["number"]) == key), None)

    def text(self, row):
        body = self.texts.get(row["key"], "%s.\n\n- [ ] It works" % row["title"])
        said = [("dana", "", "Thank you. Our accountant asks about it every week."), ("example", "implementation", "Built in `export/run.py`.\n\n- one retry\n- one mail"), ("example", "accept", "Accepted.")]
        return {"title": row["title"], "body": body, "seen": str(hash((row["title"], body))), "sections": {}, "comments": [
            {"by": by, "at": _days_ago(8 - n), "kind": kind, "text": text} for n, (by, kind, text) in enumerate(said) if kind != "implementation" or row["prs"] or not row["open"]]}

    def __call__(self, root, body, timeout):
        op, args = body["op"], body["args"]
        if op == "list":
            return self.list(), None
        if self.offline:
            return self.reply(False, self.offline), None
        rows = [self.find(key) for key in args.get("keys") or [args.get("key")]]
        if op == "show" and rows[0]:
            time.sleep(self.seconds / 3)
            return self.reply(True, tickets=rows, text=self.text(rows[0])), None
        time.sleep(self.seconds)
        if op != "create" and not all(rows):
            return self.reply(False, "There is no such ticket."), None
        if args.get("key") == "SHOP-58" or args.get("title") == "refuse":
            return self.reply(False, "The text of SHOP-58 changed since you saw it: read the newer text and accept that."
                              if op != "create" else "The text has 70,000 characters and GitHub takes 65,536: make it shorter."), None
        if rows[0] and not rows[0]["key"] and op != "accept" and not (op == "move" and args["to"] in ("to-decide", "dropped")) and args != {"key": args["key"], "epic": "none"}:
            return self.reply(False, "%s has no ticket number yet: accept it first." % args["key"]), None
        change = getattr(self, "_" + op, None)
        if not change:
            return self.reply(False, "The demo cannot do this."), None
        done = change(args, rows[0], rows)
        if isinstance(done, dict):
            return done, None
        message, undo = done
        for t in rows if rows[0] else ():
            t["updated"] = _days_ago(0)
        ready = [t["key"] for t in self.board["tickets"] if t["stage"] == "can-start"]
        self.board["start_next"] = [e for e in self.board["start_next"] if e["key"] in ready]
        self.board["start_next"] += [{"key": k, "reason": "No epic, nothing waits for it"} for k in ready if k not in [e["key"] for e in self.board["start_next"]]]
        for e in self.board["epics"]:
            inside = [t for t in self.board["tickets"] if t["epic"] == e["key"]]
            e.update(done=sum(t["stage"] in ("merged", "delivered", "done") for t in inside), total=sum(t["stage"] != "dropped" for t in inside))
        return self.reply(True, message, rows if rows[0] else [self.board["tickets"][-1]], undo=undo and {"op": undo[0], "args": dict(undo[1], key=(rows[0] or self.board["tickets"][-1])["key"])}), None

    def _to(self, t, stage, **more):
        t.update(stage=stage, open=stage not in ("merged", "delivered", "dropped", "done"), closed=_days_ago(0), **more)
        t["accepted"] = "no" if stage == "to-decide" else "yes"

    def _next(self):
        return 1 + max(max(t["number"], int((t["key"] or "-0").split("-")[1])) for t in self.board["tickets"])

    def _accept(self, args, row, rows):
        row["key"] = row["key"] or "SHOP-%d" % self._next()
        self._to(row, "can-start", epic=args.get("epic") or row["epic"])
        return row["key"] + " can start.", ("move", {"to": "to-decide"})

    def _move(self, args, row, rows):
        was = {"can-start": "ready", "open": "ready"}.get(row["stage"], row["stage"])
        self._to(row, "open" if row["is_epic"] and args["to"] == "ready" else STAGES[args["to"]])
        return "%s is %s." % (row["key"] or "It", STAGES[args["to"]].replace("-", " ")), ("move", {"to": was, **({"seen": row["text_sha"]} if was == "ready" else {})}) if was in STAGES else None

    def _deliver(self, args, row, rows):
        for t in rows:
            self._to(t, "delivered", release=args["release"])
        return "Delivered in %s: %s." % (args["release"], ", ".join(args["keys"])), None

    def _create(self, args, row, rows):
        number = self.made.get(args["once"])
        if not number:
            number = self.made[args["once"]] = self._next()
            self.board["tickets"].append(_ticket(number, args["title"], "to-decide", days=0, type=args["type"], created=_days_ago(0)))
            self.texts["SHOP-%d" % number] = args["body"]
        return "SHOP-%d is in To decide." % number, ("move", {"to": "dropped"})

    def _edit(self, args, row, rows):
        was = self.text(row)
        if "seen" in args:
            if row["key"] == "SHOP-46" and not self.raced:
                self.raced = True
                self.texts["SHOP-46"] = TEXT.replace("after a minute", "after five minutes").replace("- [ ] The log shows both tries", "- [ ] The log shows both tries\n- [ ] Dana can switch it off")
            if args["seen"] != self.text(row)["seen"]:
                return self.reply(False, "The text of %s changed since you opened it: put your change into the newer text and save again." % row["key"], text=self.text(row))
        row["title"] = args.get("title", row["title"])
        self.texts[row["key"]] = args.get("body", was["body"])
        if "epic" in args:
            row["epic"] = "" if args["epic"] == "none" else args["epic"]
        row["type"] = args.get("type", row["type"])
        for e in self.board["epics"]:
            if e["key"] == row["key"]:
                e["title"] = row["title"]
                for d in e["done_when"]:
                    d["met"] = d["met"] if d["kind"] == "ticket" else "- external: %s — met" % d["text"] in self.texts[row["key"]]
        return args["key"] + " is saved.", ("edit", {"title": was["title"], "body": was["body"], "seen": self.text(row)["seen"]}) if "seen" in args else None

    def _hold(self, args, row, rows):
        row.update(stage="on-hold", hold=args["reason"])
        return "%s is on hold: %s." % (row["key"], args["reason"]), ("resume", {})

    def _resume(self, args, row, rows):
        why = row["hold"]
        row.update(stage="can-start", hold="")
        return row["key"] + " can start.", ("hold", {"reason": why})

    def _block(self, args, row, rows):
        row["waits_for"] += [{"key": k, "title": self.find(k)["title"], "open": True, "dropped": False} for k in args["by"]]
        row["stage"] = "blocked" if row["stage"] == "can-start" else row["stage"]
        return "%s waits for %s." % (row["key"], ", ".join(args["by"])), ("unblock", {"by": args["by"]})

    def _unblock(self, args, row, rows):
        row["waits_for"] = [w for w in row["waits_for"] if w["key"] not in args["by"]]
        row["stage"] = "can-start" if row["stage"] == "blocked" and not row["waits_for"] else row["stage"]
        return row["key"] + " can start.", ("block", {"by": args["by"]})

    def _order(self, args, row, rows):
        if "pin" in args:
            row["pinned"] = args["pin"]
            return "%s is %s." % (row["key"], "pinned" if args["pin"] else "not pinned"), ("order", {"pin": not args["pin"]})
        line = next(e for e in self.board["epics"] if e["key"] == row["epic"])["order"]
        line.remove(row["key"])
        line.insert(line.index(args["before"]), row["key"])
        return "%s comes right before %s." % (row["key"], args["before"]), None

    def _close_epic(self, args, row, rows):
        inside = [t for t in self.board["tickets"] if t["epic"] == row["key"] and t["open"]]
        if inside and not args.get("open_tickets"):
            return self.reply(False, "It still has open tickets.")
        for t in inside:
            if args["open_tickets"] == "keep":
                t["epic"] = ""
            else:
                self._to(t, "dropped")
        self._to(row, "done")
        next(e for e in self.board["epics"] if e["key"] == row["key"])["stage"] = "done"
        rows += inside
        return row["key"] + " is done.", None if inside else ("move", {"to": "ready"})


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
