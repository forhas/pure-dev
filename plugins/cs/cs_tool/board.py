"""The Board of each project: the ticket list its provider prints, kept fresh, and the changes sent to it.

cs knows the requests and replies of the provider's `tickets` command, not where the tickets live. The
order, the reasons and the nudges are the provider's; what cs adds are its own sessions and matters.
"""
import json
import re
import threading
import time
from datetime import datetime

from cs_tool import card, issues, judge, projects

LOOK_SECONDS = 60       # looks of the owner ask for the list at most this often
LIST_SECONDS, TEXT_SECONDS = 90, 60
CHANGE_SECONDS = 300    # a delivery of many tickets is one change
RUN_SECONDS = 7200      # without a sign of life for so long, a run counts as ended (notion-dev's LIVE_MINUTES)
CHANGES = ("create", "edit", "accept", "move", "close_epic", "hold", "resume", "block", "unblock", "order", "note", "deliver")
KEY = re.compile(r"(?<![A-Z0-9])[A-Z][A-Z0-9]{1,9}-[0-9]+")
ENDED = ("complete", "dismissed")       # states of a run
OLDER = ("This project's tickets show here once notion-dev 5 is set up in it (/notion-dev:setup). "
         "The rest works as before.")
EMPTY = {"version": 2, "repo": "", "synced": "", "owner": "", "delivers": False, "tickets": [], "epics": [],
         "start_next": [], "nudges": []}
# What cs and its page read of each row; everything else may come and go.
TICKET = {"key": str, "title": str, "type": str, "epic": str, "is_epic": bool, "stage": str, "open": bool, "accepted": str,
          "pinned": bool, "waits_for": list, "hold": str, "questions": list, "release": str, "prs": list,
          "last_activity": str, "url": str, "created": str, "updated": str, "closed": str, "text_sha": str, "problem": str}
EPIC = {"key": str, "title": str, "goal": str, "done_when": list, "order": list, "done": int, "total": int, "active": bool,
        "url": str, "stage": str}
ROWS = {"tickets": TICKET, "epics": EPIC, "start_next": {"key": str, "reason": str},
        "nudges": {"kind": str, "key": str, "text": str, "since": str}}


def state_of(row) -> dict:
    """A ticket without its times, which GitHub also moves by itself, and without the state of the tickets it waits
    for, which alone makes it "blocked"."""
    return {**{k: row[k] for k in TICKET if k not in ("last_activity", "created", "updated", "closed")}, "under_way": under_way(row),
            "claim": {**(row.get("claim") or {}), "at": ""}, "waits_for": [w["key"] for w in row["waits_for"]],
            "stage": ("needs-detail" if row["questions"] else "can-start") if row["stage"] == "blocked" else row["stage"]}


UNREAD = "The ticket list could not be read. Try again when it can."
NEWER = "%s has changed since, so this can no longer be undone."


def as_left(left):
    """A `check` of `Boards.change` that the ticket is still as a change left it, or None without `left`, the row of
    its reply. ValueError if that is no such row."""
    if left is None:
        return None
    try:
        was, number = state_of(left), left["number"]
    except (KeyError, TypeError, AttributeError):
        raise ValueError("no ticket") from None

    def check(tickets):
        if not tickets:
            return UNREAD
        row = next((t for t in tickets["tickets"] if t.get("number") == number), None)
        return "" if row and state_of(row) == was else NEWER % name_of(left)
    return check


def name_of(row) -> str:
    """A ticket's key, or "#31" while it has none."""
    return row["key"] or "#%s" % row.get("number")


def under_way(row) -> bool:
    """Whether work on the ticket has begun. Older lists do not say; there a claim counts also without the label."""
    return bool(row["under_way"] if "under_way" in row else row["open"] and (row["stage"] == "in-progress" or row.get("claim")))


class Boards:
    """One entry per project the owner looked at. Of the provider's answers, only those are kept that began after
    the last change ended: an older list would take the change back."""

    def __init__(self, wake, clock=time.time):
        self.wake, self.clock = wake, clock
        self.lock, self.entries = threading.Condition(), {}

    def _entry(self, project):
        return self.entries.setdefault(project, {
            "known": False,         # the project has a `tickets` command
            "older": False,         # its provider prints facts, but has no such command: notion-dev 4
            "board": None, "offline": "", "warning": "", "at": None, "looking": False, "again": False,
            "ended": 0,             # changes that ended
            "runs": {},             # notion-dev's marks of its runs here, read with the list
            "read": (0, 0),         # when the reading of `board` began, and `ended` then
            "queue": []})           # changes under way: one at a time, in the order of the clicks

    # ---- the list

    def look(self, project):
        with self.lock:
            entry = self._entry(project)
            if not entry["looking"] and (entry["at"] is None or self.clock() - entry["at"] >= LOOK_SECONDS):
                self._refresh(project, entry)

    def _refresh(self, project, entry):
        """Under the lock."""
        if entry["looking"]:
            entry["again"] = True
            return
        entry.update(looking=True, at=self.clock())
        threading.Thread(target=self._read, args=(project, entry), daemon=True).start()

    def _read(self, project, entry):
        try:
            again = True
            while again:
                with self.lock:
                    entry["again"], entry["at"], ended = False, self.clock(), entry["ended"]
                reply, problem = _ask(project, "list", {}, LIST_SECONDS)
                runs = card.runs(project)
                older = not (reply or problem) and card.has_provider(project) and bool(card.command(project, "facts")[0])
                with self.lock:
                    entry.update(older=older, runs=runs)
                    if entry["ended"] == ended:
                        self._take(entry, reply, problem)
                        if reply and reply["ok"]:
                            entry["read"] = entry["at"], ended
                    again = entry["again"]
                    entry["looking"] = again
                    self.lock.notify_all()
                self.wake()
        except Exception as error:
            issues.crash("window-board", error, "the ticket list was not refreshed")
            with self.lock:
                entry["looking"] = False
                self.lock.notify_all()

    @staticmethod
    def _take(entry, reply, problem):
        entry["known"] = bool(reply or problem)
        entry["warning"] = "The tickets could not be read: %s" % problem if problem else ""
        entry["offline"] = entry["warning"] if problem else reply["message"] if reply and not reply["ok"] else ""
        found, last = reply and reply["board"], entry["board"]
        if not entry["known"]:
            entry["board"] = None
        elif found and (reply["ok"] or not last or found["synced"] > last["synced"]):
            entry["board"] = found

    # ---- changes

    def change(self, project, op, args, check=None, since=None) -> dict:
        """The provider's reply; waits for it. Not ok, it is `unsure` if the change may have been made all the same.
        Its `ended` is that of the first list (see `view`) that has the change. A change equal to one that waits or runs joins it, unless a change
        clicked between the two touches a ticket of it.

        `check(list)` says why the change must not be sent, or "". It gets a list that was asked for after `since`,
        the time of the click, and after the changes before this one ended; None if it cannot be read."""
        name = json.dumps([op, args], sort_keys=True)
        with self.lock:
            entry = self._entry(project)
            queue = entry["queue"]
            for job in reversed(queue):
                if job["name"] == name and (check or not job["checked"]):       # the owner's own word needs no check
                    self.lock.wait_for(lambda: job["reply"])
                    return job["reply"]
                if _meet(op, args, job["op"], job["args"]):
                    break
            job = {"name": name, "op": op, "args": args, "checked": bool(check), "reply": None}
            since = self.clock() if since is None else since
            queue.append(job)
        self.wake()
        reply = None
        try:
            with self.lock:
                self.lock.wait_for(lambda: queue[0] is job)
                why = check(self._fresh(project, entry, since)) if check else ""
            reply, problem = (_refusal(why), None) if why else _ask(project, op, args, CHANGE_SECONDS)
            if not reply:
                reply = _refusal("This project has no command that changes tickets." if not problem else
                                 "It is not known whether the change was made: %s. Look at the ticket; doing it again "
                                 "is safe." % problem.rstrip("."), unsure=bool(problem))
        except Exception as error:
            issues.crash("window-board", error, "a change of a ticket was not made, or its result is not known")
        finally:
            with self.lock:
                entry["ended"] += 1
                job["reply"] = reply = dict(reply or _refusal("The change failed in cs. Look at the ticket before you do it again.", unsure=True),
                                            ended=entry["ended"])
                queue.pop(0)
                if entry["board"]:
                    entry["board"] = _with(entry["board"], reply["tickets"])
                if not queue:       # epics, order and nudges follow from the list
                    self._refresh(project, entry)
                self.lock.notify_all()
            self.wake()
        return reply

    def _fresh(self, project, entry, since):
        """Under the lock, which waiting gives up: a list whose reading began at `since` or later and that no change
        has ended after, or None."""
        fresh = lambda: not entry["looking"] and entry["read"][0] >= since and entry["read"][1] == entry["ended"]
        self.lock.wait_for(lambda: not entry["looking"], LIST_SECONDS)
        if not (fresh() or entry["looking"]):
            self._refresh(project, entry)
            self.lock.wait_for(lambda: not entry["looking"], LIST_SECONDS)
        return entry["board"] if fresh() else None

    def text(self, project, key) -> dict:
        """The reply to `show`: the ticket with its text and comments."""
        reply, problem = _ask(project, "show", {"key": key}, TEXT_SECONDS)
        return reply or _refusal("The ticket could not be read: %s" % (problem or "this project has no tickets command."))

    # ---- showing

    def last(self, project):
        """The last list, or None."""
        with self.lock:
            entry = self.entries.get(project)
            return entry and entry["board"]

    def warning(self, project) -> str:
        with self.lock:
            return self.entries[project]["warning"] if project in self.entries else ""

    def hint(self, project) -> str:
        """Why there is no Board, where nothing is wrong: a project may stay on notion-dev 4."""
        with self.lock:
            return OLDER if project in self.entries and self.entries[project]["older"] else ""

    def finish(self, project, facts) -> set:
        """The keys of the runs that stopped after the merge, before they recorded it. `facts` of the project may be
        old: what happened to a run since is known from its mark and the list."""
        if not facts:
            return set()
        with self.lock:
            entry = self._entry(project)
            runs, tickets = entry["runs"], (entry["board"] or EMPTY)["tickets"]
        keys = {r["key"] for r in facts["runs"] if judge.unfinished(r)}
        if not any(name.startswith("coordinator-") and run["state"] not in ENDED for name, run in runs.items()):
            merged = {row["key"] for row in tickets if not row["open"] and row["stage"] != "dropped"}
            was_live = {r["key"] for r in facts["runs"] if r["live"]}
            keys |= {key for key in merged & runs.keys() if key in was_live or _seconds(runs[key]["seen"]) > _seconds(facts["generated"])}
        return {key for key in keys if key not in runs or runs[key]["state"] not in ENDED and not self._alive(runs[key])}

    def _stopped(self, entry) -> tuple:
        """Under the lock: ticket -> why its run stopped, and the same for the epics whose run through all tickets
        stopped. Not where there is nothing left to go on with, or something goes on with it already."""
        runs, rows = entry["runs"], (entry["board"] or EMPTY)["tickets"]
        of_epic = {name[len("coordinator-"):]: run for name, run in runs.items() if name.startswith("coordinator-")}
        left = {row["epic"] for row in rows if row["open"]}
        return ({row["key"]: runs[row["key"]]["cause"] for row in rows if row["open"] and under_way(row)
                 and runs.get(row["key"], {}).get("state") == "stopped" and (row.get("claim") or {}).get("mine")
                 and not (row["epic"] in of_epic and self._alive(of_epic[row["epic"]]))},
                {key: run["cause"] for key, run in of_epic.items() if run["state"] == "stopped" and key in left})

    def stopped_epics(self, project) -> set:
        with self.lock:
            return set(self._stopped(self._entry(project))[1])

    def _alive(self, run) -> bool:
        return run["state"] == "running" and self.clock() - _seconds(run["seen"]) < RUN_SECONDS

    def view(self, project, records, matters=(), unfinished=()):
        """The Board as the window shows it, or None: this project has none, or its first list is still being read.

        `synced` is empty if no list was ever read. `age` is in minutes, so that it does not redraw the window all
        the time. `ended`: how many changes ended before this list. `changing` names the tickets of each change under way. Each ticket is in one `group`: start-next,
        in-progress, to-decide, merged, blocked, needs-detail or done. `finish`: its key is in `unfinished`, see
        `finish`. `seen`: the last sign of life of a session here that works on it, or "". `stopped`: its run here
        stopped before the merge, or that of the epic did, and `cause` says why, if that is known.
        `other` is the work without an open ticket. What goes on after its ticket closed is there too."""
        with self.lock:
            entry = self.entries.get(project)
            if not entry or not entry["known"]:
                return None
            board, offline, ended = entry["board"], entry["offline"], entry["ended"]
            seen = {key: run["seen"] for key, run in entry["runs"].items() if self._alive(run)}
            stopped, stopped_epics = self._stopped(entry)
            changing = [{"op": job["op"], "keys": job["args"].get("keys") or [job["args"].get("key", "")]} for job in entry["queue"]]
        sessions, newest = _sessions(project, records)
        shown = board or EMPTY
        starts = {e["key"] for e in shown["start_next"]}
        group = lambda row: _group(row, starts, unfinished)
        ended_ones = {name_of(row) for row in shown["tickets"] if group(row) == "done"}
        names = {name_of(row) for row in shown["tickets"]} - ended_ones
        under = {ident: key for key in [*ended_ones, *names] for ident in sessions.get(key, [])}     # an open one counts more

        def elsewhere(m):
            """Whether the Board does not show this matter with a ticket."""
            alone = m["id"].startswith("rec:")      # not reviewed: one session or note
            key = under.get(m["id"][len("rec:"):], "") if alone else m["key"]
            if m["id"] == judge.UNSORTED or key in names or not shown["synced"] and KEY.fullmatch(key):
                return False
            return key not in ended_ones or bool(m["next"]["text"]) and not (alone and m["move"] == "parked")
        ready = {row["key"] for row in shown["tickets"] if group(row) == "start-next"}
        begun = {row["epic"] for row in shown["tickets"] if under_way(row)}
        synced = _seconds(shown["synced"])
        return {**shown,
                "tickets": [dict(row, sessions=sessions.get(row["key"], []), group="" if row["is_epic"] else group(row),
                                 finish=row["key"] in unfinished, seen=seen.get(row["key"], ""),
                                 stopped=row["key"] in stopped and row["key"] not in unfinished, cause=stopped.get(row["key"], ""))
                            for row in shown["tickets"]],
                "epics": [dict(e, goal_state=e.get("goal_state") or "", closable=e["stage"] == "open" and e.get("goal_state") != "invalid",
                               active=e["active"] or e["key"] in begun or e["key"] in stopped_epics, stopped=e["key"] in stopped_epics, cause=stopped_epics.get(e["key"], ""))
                          for e in shown["epics"]],
                "start_next": [e for e in shown["start_next"] if e["key"] in ready],
                "nudges": [n for n in shown["nudges"] if n["kind"] != "stale" or newest.get(n["key"], 0) <= _seconds(n["since"])],
                "age": max(0, int((self.clock() - synced) // 60)) if synced else 0,
                "offline": offline, "changing": changing, "ended": ended,
                "other": [{k: m[k] for k in ("id", "title", "state", "move", "person", "next")} for m in matters if elsewhere(m)]}


def _meet(op, args, other, more) -> bool:
    """Whether two changes may touch the same ticket. Closing an epic can change every ticket in it."""
    def names(given):
        values = [given.get(k) for k in ("key", "keys", "by", "epic", "waits_for", "before", "after")]
        return {str(v).strip().upper() for value in values for v in (value if isinstance(value, list) else [value]) if v}
    return "close_epic" in (op, other) or bool(names(args) & names(more))


def _refusal(message, unsure=False) -> dict:
    """`unsure`: the change may have been made all the same."""
    return {"version": 1, "ok": False, "message": message, "tickets": [], "board": None, "text": None, "undo": None, "unsure": unsure}


def _ask(project, op, args, timeout):
    """(a reply of the right shape, problem); (None, None): there is no command to ask."""
    reply, problem = card.request(project, {"version": 1, "op": op, "args": args}, timeout)
    if reply is None or _fits(op, reply):
        return reply, problem
    issues.record("tickets:invalid-reply", "failed", "tickets command of the provider", "a reply", "another shape",
                  "the ticket list or a change of it is not known")
    return None, "it printed something else than a reply"


def _fits(op, reply) -> bool:
    if not (isinstance(reply, dict) and reply.get("version") == 1 and isinstance(reply.get("ok"), bool)
            and isinstance(reply.get("message"), str) and _rows(reply.get("tickets"), TICKET)):
        return False
    board, text, undo = (reply.get(k) for k in ("board", "text", "undo"))
    return ((board is None and not (op == "list" and reply["ok"]) or isinstance(board, dict) and board.get("version") == 2
             and isinstance(board.get("synced"), str) and all(_rows(board.get(k), shape) for k, shape in ROWS.items()))
            and (text is None and not (op == "show" and reply["ok"]) or isinstance(text, dict))
            and (undo is None or isinstance(undo, dict) and undo.get("op") in CHANGES and isinstance(undo.get("args"), dict)))


def _rows(value, shape) -> bool:
    return isinstance(value, list) and all(
        isinstance(row, dict) and all(isinstance(row.get(k), kind) for k, kind in shape.items()) for row in value)


def _with(board, rows) -> dict:
    """The list with the tickets a change printed, until the next list knows the rest as well."""
    if not rows:
        return board
    new = {row.get("number"): row for row in rows}
    ready = {row["key"] for row in rows if row["stage"] == "can-start" and not row["problem"] and not under_way(row)}
    start = [e for e in board["start_next"] if e["key"] in ready or e["key"] not in {r["key"] for r in rows}]
    start += [{"key": key, "reason": ""} for key in sorted(ready - {e["key"] for e in start})]
    return dict(board, start_next=start, tickets=[new.pop(t.get("number"), t) for t in board["tickets"]] + list(new.values()))


def _sessions(project, records):
    """(ticket key -> ids of the project's sessions that name it, newest first; key -> when the newest went on)"""
    ids, newest = {}, {}
    for rec in sorted(records, key=lambda r: r["updated"], reverse=True):
        if rec["kind"] == "session" and projects.of(rec) == project:
            for key in dict.fromkeys(KEY.findall(" ".join([*map(str, rec["refs"]), rec["branch"]]).upper())):
                ids.setdefault(key, []).append(rec["id"])
                newest.setdefault(key, rec["updated"])
    return ids, newest


def _group(row, starts, unfinished) -> str:
    """The one group of the Board that shows this ticket, so that none is shown twice or nowhere. A run to finish
    never hides among the done."""
    if not row["open"]:
        return "merged" if row["stage"] == "merged" else "in-progress" if row["key"] in unfinished else "done"
    if under_way(row):
        return "in-progress"
    if row["stage"] in ("to-decide", "needs-detail"):
        return row["stage"]
    return "start-next" if row["stage"] == "can-start" and not row["problem"] and row["key"] in starts else "blocked"


def _seconds(stamp) -> float:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def checked(op, args, board) -> dict:
    """The arguments of a change the window asks for, without those it left empty. ValueError if it could not be
    repeated safely, or would accept text the owner did not see."""
    if op not in CHANGES or not isinstance(args, dict):
        raise ValueError("no such change")
    args = {k: v for k, v in args.items() if v is not None}
    if op == "create" and not args.get("once"):
        raise ValueError("a new ticket needs `once`")
    row = next((t for t in board["tickets"] if name_of(t) == args.get("key")), None) if board else None
    accepts = op == "accept" or op == "move" and args.get("to") == "ready" and not (row and (row["accepted"] == "yes" or row["is_epic"]))
    if (accepts or op == "edit" and {"title", "body"} & args.keys()) and not args.get("seen"):
        raise ValueError("this change needs `seen`")
    return args
