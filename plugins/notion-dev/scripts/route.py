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
PHASES = ("all", "build", "review", "record")


def ticket_of(branch):
    """The key in the name of a ticket's branch, or ""."""
    found = BRANCH_RE.match(branch)
    return found.group(1) if found else ""


def pull(root, number, end):
    from workflow import gh_values
    return gh_values(root, ["pr", "view", str(number), "--json", PULL_FIELDS], end)[0]


def pulls(root, key, branch="", links=()):
    """The ticket's pull requests: those of `branch`, and those its comments name when their branch carries its
    key. Anybody can write a comment, and a fork can name its branch as it likes."""
    from workflow import gh_values
    end, found = time.monotonic() + 60, []
    if branch:
        found += gh_values(root, ["pr", "list", "--state", "all", "--head", branch, "--limit", "20", "--json", PULL_FIELDS], end)[0]
    known = {row["number"] for row in found}
    found += [pull(root, n, end) for n in dict.fromkeys(int(link.rsplit("/", 1)[1]) for link in links) if n not in known]
    return [row for row in found if ticket_of(row["headRefName"]) == key and not row["isCrossRepository"]]


def latest(found, state, since=""):
    """The newest pull request in that state, merged at `since` or later."""
    found = [row for row in found if row["state"] == state and (row.get("mergedAt") or "") >= since]
    return max(found, key=lambda row: row["number"]) if found else None


def run_here(root, key):
    """(the marker, the runtime, whether it is finished) of the ticket's run in this checkout. A finished one is ({}, {}, True)."""
    path = Path(root) / ".claude/notion-dev/runs" / (key + ".json")
    marker = read_json(path) if path.is_file() else {}
    if marker.get("state") not in ("running", "stopped"):
        return {}, {}, bool(marker)
    require(marker.get("flow") == "lean", "the " + str(marker.get("flow") or "pre-0.36") + " build flow was " + RETIRED)
    require(Path(marker["runtime_state"]).is_file(), "the run of " + key + " has lost its runtime file " + marker["runtime_state"])
    return dict(marker, path=str(path)), supported(read_json(marker["runtime_state"])), False


def busy(key, marker, session):
    """(why, the command that ends it) when another session has the run; ("", "")."""
    from card import age_minutes         # card imports this package lazily, never at load
    owner = str(marker.get("claude_session") or "")
    if marker.get("state") != "running" or owner and owner == session:
        return "", ""
    age = age_minutes(marker.get("heartbeat"), datetime.now(timezone.utc))
    said = "an unknown time" if age is None else "%d minutes" % age if age < 120 else "%d hours" % (age // 60)
    command = ["workflow.py", "marker", "--path", marker["path"], "--session", owner, "--phase", str(marker.get("phase")),
               "--status", "stopped", "--cause", "the owner said that this session is gone"]
    return ("another session on this machine (%s) works on %s; its last sign of life is %s old. Go on here only if that "
            "session is gone" % (owner[:8] or "unknown", key, said), " ".join(map(shlex.quote, command)))


def on_ticket(store, row, phase="all", unattended=False, session="", named=None):
    """The answer for one ticket. `row` is its row on the Board just read; `named` a pull request the caller named."""
    key, root = row["key"], store.root

    def answer(action, why="", **more):
        return dict({"action": action, "key": key, "why": why, "pr": request["number"] if request else None,
                     "state": marker.get("runtime_state", ""), "phase": phase, "stage": row["stage"]}, **more)

    marker, request = {}, named
    try:
        marker, state, finished = run_here(root, key)
    except Invalid as error:
        return answer("refuse", str(error))
    claim = row["claim"] or {}
    elsewhere = store.whereabouts(row) if claim and not claim["mine"] else ""
    began = (datetime.fromtimestamp(state["events"][0]["wall"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
             if state else claim.get("at", ""))
    if not named:
        found = pulls(root, key, marker.get("branch", ""), row["prs"])
        # A ticket that was opened again also has the merged pull request of its earlier run.
        request = latest(found, "OPEN") or (latest(found, "MERGED", began) if began else None)
    merged = bool(request) and request["state"] == "MERGED"
    gone, stop = busy(key, marker, session)

    if merged and (marker or row["open"] and not finished and (named or claim)):
        if elsewhere:
            return answer("refuse", "pull request #%d is merged, and %s records it: go on there" % (
                request["number"], claim["machine"]))
        phase = "record" if phase == "build" else phase
        then = "review" if phase == "review" else "record"
        why = "pull request #%d is merged" % request["number"] + (
            "" if phase == "review" else "; its results are not all recorded")
        if gone:
            return answer("skip" if unattended else "ask", gone, on_yes=[stop], then=then)
        return answer(then, why)
    if not row["open"]:
        return answer("refuse", "%s is closed (%s)" % (key, row["stage"]))
    if request and request["state"] == "CLOSED":
        return answer("refuse", "pull request #%d was closed without a merge" % request["number"])
    if merged and named:
        return answer("refuse", "pull request #%d is merged and its results are recorded" % request["number"])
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
    reasons, more, on_yes = [gone] if gone else [], {}, [stop] if gone else []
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
    why = "; ".join(reasons)
    if unattended:
        return answer("skip", why, outcome="none-selected")
    return answer("take-over" if elsewhere else "ask", why, on_yes=on_yes, then=then, **more)


def bound_text(state):
    """The file with the text this run is built from, if it still is that text."""
    source = state.get("ticket_source") or {}
    path = Path(source["source"]) if source and not source.get("recording") else None
    return path if path and path.is_file() and digest(path) == source["source_sha256"] else None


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
    passed = []
    while True:
        found = model.next_in(board, key)
        if not found["key"]:
            break
        ticket = next(t for t in board["tickets"] if t["key"] == found["key"])
        inside = on_ticket(store, ticket, phase, True, session)
        if inside["action"] not in ("skip", "refuse"):
            return dict(inside, action="pick", then=inside["action"], epic=key, skipped=passed + found["skipped"],
                        why=found["reason"])
        # What the Board cannot see, such as a session that is working on it: take the next one.
        passed.append({"key": found["key"], "why": inside["why"]})
        board = dict(board, tickets=[t for t in board["tickets"] if t is not ticket])
    return answer("pick", found["reason"], skipped=passed + found["skipped"], outcome="none-selected")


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
                if "Could not resolve to a PullRequest" not in str(error):
                    raise
                return refuse("there is no pull request %s; a ticket is named %s-%s" % (name, store.settings["key"], name))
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
    return dict(found, outcome=found.get("outcome", "stopped")) if found["action"] in ("skip", "refuse") else found
