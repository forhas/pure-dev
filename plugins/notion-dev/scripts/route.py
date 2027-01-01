"""Where `/notion-dev:work` goes on: one look at GitHub and at this checkout, one answer. It changes nothing.

The answer is what the owner would find out by asking: start, continue, review or record; `ask` or `take-over`
when only the owner can decide; `skip` for the same in an unattended run; `refuse` when nobody can.
"""
from datetime import datetime, timezone
from pathlib import Path
import re
import shlex
import time

import ticket_model as model
from migrate import require_current
from runtime import RETIRED, Invalid, Runtime, digest, git, not_workable, read_json, require, supported
from ticket_store import BRANCH_RE, Refused, Store

PULL_FIELDS = "number,state,isDraft,headRefName,isCrossRepository,mergedAt,mergeCommit"
NO_PULL = "Could not resolve to a PullRequest"


def ticket_of(branch):
    """The key in the name of a ticket's branch, or ""."""
    found = BRANCH_RE.match(branch)
    return found.group(1) if found else ""


def pull(root, number, end):
    from workflow import gh_values
    return gh_values(root, ["pr", "view", str(number), "--json", PULL_FIELDS], end)[0]


def pulls(root, key, branch="", links=(), end=None):
    """The ticket's pull requests: those of `branch`, and those its comments name when their branch carries its
    key. Anybody can write a comment, and a fork can name its branch as it likes."""
    from workflow import gh_values
    end, found = end or time.monotonic() + 60, []
    if branch:
        found += gh_values(root, ["pr", "list", "--state", "all", "--head", branch, "--limit", "20", "--json", PULL_FIELDS], end)[0]
    known = {row["number"] for row in found}
    for number in dict.fromkeys(int(link.rsplit("/", 1)[1]) for link in links):
        try:
            found += [pull(root, number, end)] if number not in known else []
        except Invalid as error:
            if NO_PULL not in str(error):
                raise
    return [row for row in found if ticket_of(row["headRefName"]) == key and not row["isCrossRepository"]]


def latest(found, state, since=""):
    """The newest pull request in that state, merged at `since` or later."""
    found = [row for row in found if row["state"] == state and (row.get("mergedAt") or "") >= since]
    return max(found, key=lambda row: row["number"]) if found else None


def current(found, since):
    """The pull request that work begun at `since` has: the open one, else the newest that was merged after it."""
    return latest(found, "OPEN") or latest(found, "MERGED", since)


class Elsewhere(Invalid):
    """The run was started from the other system of a checkout that WSL and Windows share."""


def run_here(root, key):
    """(the marker, the runtime, whether it is finished) of the ticket's run in this checkout. A finished one is ({}, {}, True).
    Invalid: no version here can go on with it; an OSError can pass."""
    from workflow import other_system
    path = Path(root) / ".claude/notion-dev/runs" / (key + ".json")
    try:
        marker = read_json(path) if path.is_file() else {}
    except ValueError:
        marker = None
    require(isinstance(marker, dict) and isinstance(marker.get("branch") or "", str), "the record of the run of %s is damaged: %s" % (key, path))
    if marker.get("state") not in ("running", "stopped"):
        return {}, {}, bool(marker)
    where = str(marker.get("runtime_state") or marker.get("worktree") or "")
    if where and other_system(where):       # first: from here its files only look lost
        raise Elsewhere("it was started from %s: finish it there" % other_system(where))
    require(marker.get("flow") == "lean", "the " + str(marker.get("flow") or "pre-0.36") + " build flow was " + RETIRED)
    file = marker.get("runtime_state")
    lost, damaged = ("the run of %s %s %s" % (key, what, file) for what in ("has lost its runtime file", "is damaged, see its runtime file"))
    require(file, lost)
    require(isinstance(file, str) and not Path(file).is_dir(), damaged)
    try:
        state = read_json(file)
    except (FileNotFoundError, NotADirectoryError):
        raise Invalid(lost)
    except ValueError:
        state = None
    try:
        began(supported(state))
    except Invalid:
        raise
    except (AttributeError, LookupError, TypeError, ValueError, OverflowError, OSError):     # OSError: no such time
        raise Invalid(damaged)
    return dict(marker, path=str(path)), state, False


def has_run(root, key):
    try:
        return bool(run_here(root, key)[0])
    except Invalid:
        return True         # `on_ticket` says what is wrong with it


def began(state):
    """When a run began: what was merged before is not its own. "" for one that was made to record a merge."""
    return "" if state.get("record_recovery") else datetime.fromtimestamp(
        state["events"][0]["wall"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def numbers(rows):
    return " and ".join("#%d (%s)" % (row["number"], row["headRefName"]) for row in rows)


def others_reason(key, marker, request, others):
    """Why the owner has to say which pull request is meant; "" if there is no doubt."""
    if not others:
        return ""
    if not marker:
        return "%s has several open pull requests: %s. Go on with #%d, or name another" % (
            key, numbers([request] + others), request["number"])
    here = "the run here " + ("has pull request " + numbers([request]) if request else "works on branch " + marker["branch"])
    before = [row for row in others if row["headRefName"] == marker["branch"]]
    if before:
        return "pull request #%d was %s; %s. Go on with that run" % (
            before[0]["number"], "merged before" if before[0]["state"] == "MERGED" else "closed", here)
    return "%s, and pull request %s is not its own. Go on with that run" % (here, numbers(others))


def busy(key, marker, session):
    """(why, the command that ends it, whether it still shows signs of life) when another session has the run."""
    from card import age_minutes, is_live       # card imports this package lazily, never at load
    owner = str(marker.get("claude_session") or "")
    if marker.get("state") != "running" or owner and owner == session:
        return "", "", False
    now = datetime.now(timezone.utc)
    age = age_minutes(marker.get("heartbeat"), now)
    said = "an unknown time" if age is None else "%d minutes" % age if age < 120 else "%d hours" % (age // 60)
    command = ["workflow.py", "marker", "--path", marker["path"], "--session", owner, "--phase", str(marker.get("phase")),
               "--status", "stopped", "--cause", "the owner said that this session is gone"]
    return ("another session on this machine (%s) works on %s; its last sign of life is %s old. Go on here only if that "
            "session is gone" % (owner[:8] or "unknown", key, said), " ".join(map(shlex.quote, command)), is_live(marker, now))


def on_ticket(store, row, phase="all", unattended=False, session="", named=None):
    """The answer for one ticket. `row` is its row on the Board just read; `named` a pull request the caller named.
    `work`, for `begun_in`: "here" when it was begun and has to go on or be decided, "elsewhere" when a live session or
    another machine works on it, else ""."""
    key, root = row["key"], store.root

    begun = lambda: bool(marker or request or claim and claim["mine"] and not finished)

    def answer(action, why="", **more):
        return dict({"action": action, "key": key, "why": why + (settled if action != "refuse" else ""),
                     "work": "elsewhere" if live or elsewhere else "here" if begun() else "",
                     "pr": request["number"] if request else None,
                     "state": marker.get("runtime_state", ""), "phase": phase, "stage": row["stage"]}, **more)

    marker, request, claim, finished, live, elsewhere, settled = {}, None, row["claim"] or {}, False, False, "", ""
    try:
        marker, state, finished = run_here(root, key)
    except Invalid as error:
        return answer("refuse", str(error), work="here")
    branch = marker.get("branch", "")
    elsewhere = store.whereabouts(row) if claim and not claim["mine"] else ""
    found = pulls(root, key, branch, row["prs"])
    if named and named["number"] not in [r["number"] for r in found]:
        found.append(named)
    # A run here has the pull request of its own branch and no other, and none that was merged before it began:
    # a ticket that was opened again still has the merged one of its earlier run.
    own = [r for r in found if r["headRefName"] == branch] if marker else [named] if named else found
    since = began(state) if marker else claim.get("at", "")
    asked = named["number"] if named else None
    request = latest([r for r in own if r["number"] == asked], "OPEN") or (
        current(own, since) if marker or claim or named else latest(own, "OPEN"))
    others = [r for r in found if r is not request and (r["state"] == "OPEN" or marker and r["number"] == asked)]
    if request and request["number"] == asked:      # the owner said which one is meant
        settled = "; you named #%d, so %s is left alone" % (asked, numbers(others)) if others else ""
        others = []
    elif named and not marker:
        others = []         # refused below, for what the named one is
    strange = others_reason(key, marker, request, others)
    merged = bool(request) and request["state"] == "MERGED"
    gone, stop, live = busy(key, marker, session)
    reasons, on_yes = [r for r in (gone, strange) if r], [stop] if gone else []

    def undecided(why, then, **more):
        """Only the owner can say. An unattended run that stops here has begun something, or passes the ticket over."""
        if unattended:
            return answer("refuse" if strange else "skip", why, on_yes=on_yes,
                          outcome="stopped" if begun() else "none-selected")
        return answer("take-over" if elsewhere else "ask", why, on_yes=on_yes, then=then, **more)

    if merged and (marker or claim and not (finished and claim["mine"]) or named and row["open"] and not finished):
        phase = "record" if phase == "build" else phase
        then = "review" if phase == "review" else "record"
        why = "pull request #%d is merged" % request["number"] + (
            "" if phase == "review" else "; its results are not all recorded")
        reasons += [elsewhere] if elsewhere else []
        return undecided("; ".join([why] + reasons), then) if reasons else answer(then, why)
    if not row["open"]:
        return answer("refuse", "%s is closed (%s)" % (key, row["stage"]), work="")
    if named and not marker and (merged or not request):
        return answer("refuse", "pull request #%d %s" % (named["number"], "is merged and its results are recorded" if merged else
                      "was closed without a merge" if named["state"] == "CLOSED" else "was merged before the work on %s began" % key))
    if merged:
        request = None      # of earlier work
    if phase == "record" or phase == "review" and not request:
        return answer("refuse", "pull request #%d is not merged yet" % request["number"] if request else
                      "%s has no pull request yet" % key)
    if request and request["isDraft"]:
        return answer("refuse", "pull request #%d is a draft: mark it as ready for review first" % request["number"])
    if request and (phase != "build" or not marker):
        then, phase = "review", "review" if phase == "build" else phase
    else:
        then = "continue" if marker else "start"

    if then == "start" and row["problem"]:
        return answer("refuse", "%s cannot start: %s" % (key, row["problem"]))

    now = store.fresh(row["number"])
    more = {}
    if elsewhere:
        reasons.append(elsewhere)
    if now["accepted"] != "yes":
        asked = Runtime.ticket_question(now, bound_text(state), Runtime.ticket_content(now))
        reasons += asked["reasons"]
        more = {name: asked[name] for name in ("changes", "text", "seen") if name in asked}
        on_yes.append("tickets accept %s --seen %s" % (key, now["text_sha"]))
    if now["on_hold"]:
        reasons += not_workable(now)
        on_yes.append("tickets resume " + key)
    if then == "start":
        waits = [other["key"] or '"%s"' % other["title"] for other in row["waits_for"] if other["open"]]
        if waits:
            reasons.append("%s waits for %s" % (key, " and ".join(waits)))
        if row["stage"] == "in-progress" and not claim:
            reasons.append("%s is marked as in progress, but no machine holds it" % key)
        if now["questions"]:
            reasons.append("%s has open questions" % key)
            more["questions"] = now["questions"]
    if not reasons:
        return answer(then, {"start": "%s can start" % key, "continue": "the run of %s is not finished" % key,
                             "review": "pull request #%d is open" % request["number"] if request else ""}[then])
    return undecided("; ".join(reasons), then, **more)


def bound_text(state):
    """The file with the text this run is built from, if it still is that text."""
    source = state.get("ticket_source") or {}
    path = Path(source["source"]) if source and not source.get("recording") else None
    return path if path and path.is_file() and digest(path) == source["source_sha256"] else None


def begun_in(store, key, phase, unattended, session=""):
    """(row, answer) for each ticket of the epic that was begun, in its order; `work` in the answer says whether it
    is here or elsewhere. Also those that the Board keeps from starting: changed text, on hold, merged and closed."""
    for row in model.in_order(store.board, key):
        ours = bool(row["claim"] and row["claim"]["mine"]) or has_run(store.root, row["key"])
        if ours or row["open"] and (row["claim"] or row["prs"]):
            found = on_ticket(store, row, phase, unattended, session)
            if found["work"]:
                yield row, found


def on_epic(store, row, phase, everything, unattended, session):
    key, board = row["key"], store.board
    answer = lambda action, why, **more: dict({"action": action, "key": "", "epic": key, "why": why, "pr": None, "state": "",
                                               "phase": phase, "stage": row["stage"]}, **more)
    closed = model.closed_to_work(board, key)
    if closed:
        return answer("refuse", closed, outcome="epic-complete" if row["stage"] in ("done", "dropped") else "none-selected")
    if phase in ("review", "record") or everything and phase != "all":
        return answer("refuse", "%s is an epic: `--phase %s` is for one ticket" % (key, phase))
    if everything:
        epic = next(e for e in board["epics"] if e["key"] == key)
        return answer("drive", "%d of %d done" % (epic["done"], epic["total"]))
    passed, seen = [], set()
    for ticket, inside in begun_in(store, key, phase, unattended, session):     # what was begun comes first
        if inside["work"] == "here":
            more = {"epic": key, "skipped": passed}
            if inside["action"] in ("ask", "take-over", "skip", "refuse"):
                return dict(inside, **more)
            return dict(inside, action="pick", then=inside["action"], **more)
        passed.append({"key": ticket["key"], "why": inside["why"]})
        seen.add(ticket["key"])
    board = dict(board, tickets=[t for t in board["tickets"] if t["key"] not in seen])
    while True:
        found = model.next_in(board, key)
        if not found["key"]:
            break
        ticket = next(t for t in board["tickets"] if t["key"] == found["key"])
        inside = on_ticket(store, ticket, phase, True, session)
        if inside["action"] not in ("skip", "refuse"):
            return dict(inside, action="pick", then=inside["action"], epic=key, skipped=passed + found["skipped"],
                        why=found["reason"])
        # Never started, and only the owner can say: take the next one.
        passed.append({"key": found["key"], "why": inside["why"]})
        board = dict(board, tickets=[t for t in board["tickets"] if t is not ticket])
    return answer("pick", "no ticket of %s can start" % key if passed else found["reason"], skipped=passed + found["skipped"], outcome="none-selected")


def route(project, target="", phase="all", everything=False, parallel=False, unattended=False, session=""):
    """One answer for a ticket key, an epic key, a pull request number, or the ticket of the current branch."""
    refuse = lambda why, key="": {"action": "refuse", "key": key, "why": why, "pr": None, "state": "", "phase": phase,
                                  "outcome": "stopped"}
    if parallel and not everything:
        return refuse("`--parallel` goes with `--all`")
    name, named = str(target or "").strip().upper(), None
    from workflow import primary
    config = primary(project) / ".claude/notion-dev.config.json"
    if config.is_file():
        require_current(read_json(config))
    try:
        store = Store(project)
        if not name:
            name = ticket_of(git(project, "branch", "--show-current"))
            if not name:
                return refuse("name a ticket or an epic, such as /notion-dev:work %s-1" % store.settings["key"])
        elif re.fullmatch(r"[0-9]{1,18}", name):
            try:
                named = pull(store.root, name, time.monotonic() + 60)
            except Invalid as error:
                if NO_PULL not in str(error):
                    raise
                return refuse("there is no pull request %s; a ticket is named %s-%s" % (name, store.settings["key"], name))
            if named["isCrossRepository"]:
                return refuse("pull request #%d comes from a fork: a ticket's work is on a branch of this repository" % named["number"])
            name = ticket_of(named["headRefName"])
            if not name:
                return refuse("pull request #%d belongs to no ticket: its branch is not named ticket/<key>-…" % named["number"])
        row = store.show(name)["ticket"]
        if not row["key"]:
            return refuse("this issue has no ticket number yet: accept it first")
        if row["is_epic"]:
            found = on_epic(store, row, phase, everything, unattended, session)
        elif everything:
            return refuse("%s is a ticket: `--all` is for an epic" % row["key"], row["key"])
        else:
            found = on_ticket(store, row, phase, unattended, session, named)
    except Refused as error:
        return refuse(str(error), name if re.fullmatch(model.KEY, name) else "")
    found.pop("work", None)
    return dict(found, outcome=found.get("outcome", "stopped")) if found["action"] in ("skip", "refuse") else found
