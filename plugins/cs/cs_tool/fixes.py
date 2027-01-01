"""Apply the fixes the owner approved, and start work.

A change of a ticket goes to the provider at once and can be undone; the other fixes go to a Claude session in
a file, and what became of them is read from it."""
import hashlib
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from cs_tool import board as board_of
from cs_tool import card, issues, judge, opener, review, store

SAME_SECONDS = 120
WRITING_SECONDS = 120       # a file that is not there yet may still be being written
AT_ONCE_SECONDS = 900        # a change that is under way for so long ended with its server
KEEP_SECONDS = 7 * 86400    # a session reads its text at its start; then the file is of no use
# The kinds that need no session, as the provider's changes.
AT_ONCE = {"set_ticket_status": lambda args: ("move", {"key": args["key"], "to": args["status"]}),
           "close_epic": lambda args: ("close_epic", {"key": args["key"]})}
_started, _starting = {}, threading.Lock()  # (project, kind, target) -> when its terminal opened


def _folder(project, name):
    """The folder the provider names for fix files. ValueError unless it is a plain folder in the project."""
    parts = name.replace("\\", "/").split("/") if isinstance(name, str) else []
    if not parts or any(p in ("", ".", "..") or ":" in p for p in parts):
        raise ValueError("the project names no usable folder for fixes")
    for n in range(1, len(parts) + 1):
        if os.path.islink(os.path.join(project, *parts[:n])):
            raise ValueError("the project's folder for fixes is a link")
    return Path(project, *parts)


def _prompt(template, **values):
    """The template with its values, or "" if it could not go on a command line."""
    if not isinstance(template, str):
        return ""
    for key, value in values.items():
        template = template.replace("{%s}" % key, str(value))
    return template if card.PROMPT.fullmatch(template) else ""


def apply(project, ids, facts, now, boards=None):
    """Apply the fixes; those of tickets through `boards`. Return (ok, message)."""
    direct = facts["apply"].get("direct") if boards else None
    direct = [k for k in direct if k in AT_ONCE] if isinstance(direct, list) else []
    at_once = [f["id"] for f in (review.load(project)["review"] or {"fixes": []})["fixes"] if f["id"] in ids and f["kind"] in direct]
    rest = [i for i in ids if i not in at_once]
    outcomes = [_by_session(project, rest, facts, now)] if rest or not at_once else []
    outcomes += _by_provider(project, at_once, now, boards) if at_once else []
    return all(ok for ok, _ in outcomes), " ".join(dict.fromkeys(message for _, message in outcomes))


def _claim(project, ids, file, now):
    """(the fixes among ids that are still open, what the window knows). Of two clicks, one gets them."""
    chosen, known = [], {}

    def claim(entry):       # under the lock
        fixes = {f["id"]: f for f in (entry["review"] or {"fixes": []})["fixes"]}
        for ident in dict.fromkeys(ids):
            busy, done = entry["applying"].get(ident), entry["done"].get(ident)
            if (ident in fixes and not review._dismissed(entry, ident) and not (done and done["at"] >= entry["at"])
                    and not (busy and now - busy["at"] < review.APPLY_SECONDS)):
                chosen.append(fixes[ident])
                entry["applying"][ident] = {"file": file, "at": now}
                entry["failed"].pop(ident, None)
        known.update(entry["known"])

    review.change(project, claim)
    return chosen, known


TAKEN = "These fixes are already being applied, or are no longer proposed."


def _moved_on(fix, was, tickets) -> str:
    """What the owner reads if the fix no longer fits the ticket list, or ""."""
    if not tickets:
        return board_of.UNREAD
    why = _changed(fix, was, tickets)
    return why and why + " Refresh reviews it again."


def _changed(fix, was, tickets) -> str:
    """Why the fix no longer fits the ticket list, or "". `was`: its ticket or epic at the review, empty if that is
    not known. The provider would close also a ticket somebody works on now."""
    key = fix["args"]["key"]
    row = next((t for t in tickets["tickets"] if board_of.name_of(t) == key), None)
    if not row:
        return "%s is not in the ticket list any more." % key
    if not row["open"]:
        return "%s is %s already." % (key, row["stage"])
    if fix["kind"] == "set_ticket_status":
        stage, words = was.get("stage") or row["stage"], lambda s: s.replace("-", " ")
        if board_of.under_way(row) and not was.get("begun"):
            return "Work on %s has begun since the review." % key
        if was.get("text_sha") and was["text_sha"] != row["text_sha"]:
            return "The text of %s changed since the review." % key
        return "" if row["stage"] == stage else "%s changed since the review: it was %s and is %s now." % (key, words(stage), words(row["stage"]))
    inside = [t for t in tickets["tickets"] if t["epic"] == key]
    still = [board_of.name_of(t) for t in inside if t["open"]]
    if still:
        return "%s has open tickets: %s." % (key, ", ".join(still))
    new = [t["key"] for t in inside if t["key"] and not t["is_epic"] and t["key"] not in was.get("tickets", [t["key"]])]
    if new:
        return "The tickets of %s changed since the review: %s is new." % (key, ", ".join(new))
    plan = next((e for e in tickets["epics"] if e["key"] == key), {"done_when": []})
    goal, left = plan.get("goal_state"), [str(i.get("text")) for i in plan["done_when"] if not i.get("met")]
    if goal not in ("met", "undefined") if goal else left:
        return "The goal of %s is not reached, or its list cannot be read." % key
    if was.get("goal_state") and goal and was["goal_state"] != goal:
        return "The goal of %s changed since the review." % key
    added = [text for text in left if text not in was.get("open", text)]
    return "The goal of %s changed since the review: \u201c%s\u201d is new." % (key, ", ".join(added)) if added else ""


def _by_provider(project, ids, now, boards) -> list:
    clicked = boards.clock()
    chosen, known = _claim(project, ids, "", now)
    based = review.load(project)["based"]
    outcomes, began, lists = [] if chosen else [(False, TAKEN)], time.monotonic(), []
    for fix in chosen:
        was = based.get(fix["id"], {})
        op, args = AT_ONCE[fix["kind"]](fix["args"])
        if was.get("text_sha"):
            args["seen"] = was["text_sha"]      # for an edit after the list was read
        if lists and not lists[-1]:     # each of the rest would wait as long again
            reply = {"ok": False, "message": board_of.UNREAD}
        else:
            reply = boards.change(project, op, args, lambda tickets: lists.append(tickets) or _moved_on(fix, was, tickets), clicked)

        def end(entry):
            entry["applying"].pop(fix["id"], None)
            if reply["ok"]:
                left = next((board_of.state_of(t) for t in reply["tickets"] if board_of.name_of(t) == fix["args"]["key"]), None)
                entry["done"].pop(fix["id"], None)      # its place in `done` is the order of applying, see `undone`
                entry["done"][fix["id"]] = {"text": review._fix_text(fix, known), "undo": reply["undo"], "left": left,
                                            "at": now + time.monotonic() - began}
            else:
                entry["failed"][fix["id"]] = {"unsure": reply["message"]} if reply.get("unsure") else reply["message"]

        review.change(project, end)
        outcomes.append((reply["ok"], reply["message"] if reply["ok"] or reply.get("unsure") else "Not applied: " + reply["message"]))
    return outcomes


def undone(project, ids, since) -> list:
    """Those of the fixes that were applied since then and can be undone, in the order to undo them: the last first.
    `done` is in the order of applying, also when it is read again. The clock cannot tell: Windows' ticks every 16 ms."""
    done = review.load(project)["done"]
    return [i for i in reversed(done) if i in ids and done[i]["undo"] and done[i]["at"] >= since]


def undo(project, ident, change):
    """Take back a fix that was applied at once, if its ticket is still as the fix left it. It is proposed again
    until the next review."""
    row = review.load(project)["done"].get(ident)
    if not row or not row["undo"]:
        return False, "This cannot be undone here."
    key, newer = row["undo"]["args"].get("key"), []

    def check(tickets):
        if not tickets:
            return board_of.UNREAD
        now = next((board_of.state_of(t) for t in tickets["tickets"] if board_of.name_of(t) == key), None)
        if row.get("left") and now != row["left"]:
            newer.append(now)
            return board_of.NEWER % key
        return ""

    reply = change(row["undo"]["op"], row["undo"]["args"], check)
    if reply["ok"]:
        review.change(project, lambda e: e["done"].pop(ident, None))
    elif newer:
        review.change(project, lambda e: ident in e["done"] and e["done"][ident].update(undo=None))
    return reply["ok"], reply["message"]


def _by_session(project, ids, facts, now):
    """Write the fixes to a file and open one session that applies them. Return (ok, message)."""
    name = "cs-%s.json" % uuid.uuid4().hex[:16]
    prompt = _prompt(facts["apply"].get("prompt"), file=name)
    try:
        folder = _folder(project, facts["apply"].get("dir"))
    except ValueError as error:
        return False, "Nothing was applied: %s." % error
    if not prompt:
        return False, "Nothing was applied: this project offers no command for it."
    chosen, known = _claim(project, ids, "%s/%s" % (facts["apply"]["dir"], name), now)
    if not chosen:
        return False, TAKEN
    file = folder / name
    try:
        folder.mkdir(parents=True, exist_ok=True)
        store.write_json(file, {"version": 1, "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "fixes": [{"id": f["id"], "kind": f["kind"], "args": f["args"], "reason": f["reason"],
                                           "source": _source(f, known)} for f in chosen], "results": {}})
        ok, message = opener.open_prompt(project, prompt)
    except OSError as error:
        issues.record("fixes:not-written", "failed", "Apply", "a file with the fixes", type(error).__name__, "nothing was applied")
        ok, message = False, "The fixes could not be written (%s)." % type(error).__name__
    if ok:
        return True, "A session opens and applies %d fix%s." % (len(chosen), "" if len(chosen) == 1 else "es")
    file.unlink(missing_ok=True)
    review.change(project, lambda e: [e["applying"].pop(f["id"], None) for f in chosen])
    return False, message + " Nothing was applied."


def _source(fix, known) -> dict:
    row = known.get(fix["args"].get("source")) or next((known[i] for i in fix["evidence"] if i in known), None)
    if not row:
        return {"label": "", "link": ""}
    return {"label": " ".join(filter(None, (row["kind"], row["date"], row["label"]))), "link": row["link"]}


def results(project, now):
    """Take over what the sessions wrote into their files."""
    applying = review.load(project)["applying"]
    for name in {row["file"] for row in applying.values()}:
        mine = [i for i, row in applying.items() if row["file"] == name]
        age = now - max(applying[i]["at"] for i in mine)
        if not name:
            if age > AT_ONCE_SECONDS:
                review.change(project, lambda e: _release(e, mine, name))
            continue
        folder, _, leaf = name.rpartition("/")
        found, file = {}, None
        try:
            file = _folder(project, folder) / leaf
            body = json.loads(store._retry(lambda: file.read_text(encoding="utf-8")))
            found = body.get("results") if isinstance(body, dict) else {}
            found = found if isinstance(found, dict) else {}
        except FileNotFoundError:
            if age > WRITING_SECONDS:
                review.change(project, lambda e: _release(e, mine, name))
            continue
        except (OSError, ValueError):
            pass        # half written, or damaged: until the day is over
        done = {i: row for i, row in found.items() if i in mine and isinstance(row, dict)
                and row.get("status") in ("done", "skipped", "failed")}
        over = age > review.APPLY_SECONDS

        def take(entry):
            for ident, row in done.items():
                if row["status"] == "done":
                    entry["review"]["fixes"] = [f for f in entry["review"]["fixes"] if f["id"] != ident]
                else:
                    reason = row.get("reason")
                    entry["failed"][ident] = judge._line(reason, 300) or "It was %s, without a reason." % row["status"]
            _release(entry, mine if over else done, name)

        if done or over:
            review.change(project, take)
        if file and (over or len(done) == len(mine)):       # earlier results were taken over before
            file.unlink(missing_ok=True)


def _release(entry, ids, name):
    for ident in list(ids):
        if entry["applying"].get(ident, {}).get("file") == name:
            del entry["applying"][ident]


def start(project, facts, kind, target, board=None, finish=(), stopped=()):
    """Open a session that starts a ticket, goes on with the run through an epic (`start_all`), finishes a run, improves a ticket's text or talks the project through.
    `board` is the last ticket list, which is newer than the facts; so are `finish`, the keys of the runs to
    finish, and `stopped`, the epics whose run stopped.

    Return (ok, message, the command to paste instead)."""
    checker, values, why, template = judge._Check(facts), {"key": target}, "", facts["prompts"].get(kind)
    if kind == "start":
        row = checker.by_id.get("ticket:" + target, {})
        ready = target in [e["key"] for e in board["start_next"]] if board else checker.fits("start_ticket", "ticket:" + target)
        # Work that began on this computer goes on with the same command.
        mine = next((t for t in board["tickets"] if t["key"] == target), None) if board else None
        ready = ready or bool(mine and board_of.under_way(mine) and (mine["claim"] or {}).get("mine")
                              and mine["accepted"] == "yes" and not mine["problem"])
        why = "" if ready else "This ticket cannot start now%s." % (": " + row["blocked"].rstrip(".") if row.get("blocked") else "")
    elif kind == "start_all":
        why, one = "" if target in stopped else "There is no stopped run of this epic.", facts["prompts"].get("start")
        template = one + " --all" if isinstance(one, str) else ""
    elif kind == "finish":
        ok = checker.fits("finish_run", "run:" + target) or target in finish
        values["pr"], why = checker.by_id.get("run:" + target, {}).get("pr") or "", "" if ok else "There is no run to finish."
    elif kind == "improve":
        known = [board_of.name_of(t) for t in board["tickets"]] if board else [r["key"] for r in facts["tickets"] + facts["epics"]]
        why = "" if target in known else "There is no such ticket."
    elif kind != "talk":
        why = "There is no such action."
    prompt = "" if why else _prompt(template, **values)
    return _open(project, (kind, target), prompt) if prompt else (False, why or NO_COMMAND, "")


NO_COMMAND = "This project offers no command for it."


def write(project, facts, text):
    """Open a session that makes a ticket of the text. Return as `start` does; the text waits in a file for the
    command as well."""
    try:
        folder = _folder(project, facts["apply"].get("dir"))
    except ValueError as error:
        return False, "Nothing was started: %s." % error, ""
    name = "new-%s.md" % hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    prompt = _prompt(facts["prompts"].get("write"), file="%s/%s" % (facts["apply"]["dir"], name))
    if not prompt:
        return False, NO_COMMAND, ""
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("new-*.md"):
        if time.time() - old.stat().st_mtime > KEEP_SECONDS:
            old.unlink(missing_ok=True)
    (folder / name).write_text(text, encoding="utf-8", newline="\n")
    return _open(project, ("write", name), prompt)


def _open(project, what, prompt):
    command, key = opener.prompt_command(project, prompt), (project, *what)
    with _starting:
        since = _started.get(key)
        if since is not None and time.monotonic() - since < SAME_SECONDS:
            return False, "It is already opening. Look for its terminal.", command
        _started[key] = time.monotonic()
    ok, message = opener.open_prompt(project, prompt)
    if not ok:
        with _starting:
            _started.pop(key, None)
    return ok, message, command
