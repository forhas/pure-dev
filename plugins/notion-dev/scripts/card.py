#!/usr/bin/env python3
"""The project card: what is in flight, planned, open and new in one checkout (card JSON v1).

  card.py --root <main checkout> --since <ISO time of the last look>
  card.py publish --root <main checkout>

Standard library only, read-only, offline except for `git fetch` and the configured source
commands (`publish` alone writes: the `card-provider.json` pointer `cs` finds this script by).
Without a subcommand, prints one JSON object (shape: schema/card.v1.schema.json, checked by `validate`) and
exits 0; a section that fails becomes one `warn` line. The `cs` window renders it at look time,
so nothing has to be maintained. Output is UTF-8 and LF on every platform.
"""
import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ticket_model as model


def git(args, cwd, timeout=60):
    """(ok, stdout, stderr); never prompts, UTF-8 whatever the platform's code page."""
    try:
        done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"})
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, "", str(error)
    return done.returncode == 0, done.stdout.strip(), done.stderr.strip()


def debugged(error):
    """What a sentence for the owner adds about `error`: nothing, or its class and words for a developer."""
    return " (%s: %s)" % (type(error).__name__, clean(str(error), 160)) if os.environ.get("NOTION_DEV_DEBUG") else ""


def why_no_git(code, err, seconds):
    """What keeps git from GitHub and what to do about it, from what a git command gave; "" when it worked."""
    if code == 0:
        return ""
    if code is None:
        return "git got no answer from GitHub within %d seconds. Check the connection, then try again." % seconds
    if re.search(r"could not read (Username|Password)|Authentication failed|terminal prompts disabled", err):
        return "git cannot sign in to GitHub. Run `gh auth setup-git`, then try again."
    if re.search(r"Permission denied \(publickey|Host key verification failed", err):
        return "git cannot sign in to GitHub with its SSH key. `ssh -T git@github.com` shows why."
    said = [row.strip() for row in err.splitlines() if row.strip()]
    return "git cannot reach GitHub (%s)." % (clean(re.sub(r"^(fatal|error): ", "", said[0]), 160) if said else "exit %d" % code)


def git_problem(root, seconds=15):
    """Why git itself cannot read `origin`, or "": `gh` can be signed in where git is not. It never prompts."""
    code, _, err = run_capped(["git", "ls-remote", "origin", "HEAD"], root, seconds)
    return why_no_git(code, err, seconds)


def main_root(cwd, timeout=60):
    """The primary checkout's root, also from inside a ticket worktree (one common dir)."""
    ok, out, _ = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd, timeout=timeout)
    return Path(out).parent if ok and out else None


def config(root):
    try:
        value = json.loads((Path(root) / ".claude" / "notion-dev.config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


LIVE_MINUTES = 120        # the stop guard's and /notion-dev:work's heartbeat window
TICKET_MARKER = re.compile(r"[A-Za-z0-9_-]+-[0-9]+")
TICKET_BRANCH = r"refs/heads/ticket/({key}-[0-9]+)(?:-|$)"     # `workflow.claim`'s branch shape
ANY_KEY = r"[A-Za-z0-9_-]+?"
GIT_FAST = 5              # a local git read that takes longer is skipped
MARKER_ERRORS = (TypeError, AttributeError, ValueError, KeyError)
NOT_MERGED = "not merged: it may hold work"      # the worktree of a run that was cleared without a merge
KIND_ORDER = ("epic-run", "ticket-run", "worktree", "leftover-worktree")


def read_object(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))     # a Windows pipe may add a BOM
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def age_minutes(stamp, now):
    """Minutes since an ISO stamp (`Z` or an offset); None when it does not parse (counts as stale)."""
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (now - when).total_seconds() / 60


def is_live(marker, now):
    age = age_minutes(marker.get("heartbeat"), now)
    return marker.get("state") == "running" and age is not None and age < LIVE_MINUTES


def days(marker, now):
    age = age_minutes(marker.get("heartbeat"), now)
    return None if age is None else int(age // 1440)


def slashed(path):
    return str(path).replace("\\", "/")


def epic_runs(local, markers, now):
    """Unfinished coordinators of whole epics: (items, tickets they launched)."""
    items, launched = [], set()
    for name, marker in markers.items():
        if not name.startswith("coordinator-"):
            continue
        try:
            item, tickets = epic_run(name[len("coordinator-"):], marker, now)
        except MARKER_ERRORS:
            continue                    # a mistyped field skips this marker, never the listing
        if item:
            items.append(item)
            launched.update(tickets)
    return items, launched


def epic_run(epic, marker, now):
    """(item, launched tickets) for one coordinator marker, or (None, []) when it is finished."""
    state = read_object(marker["state_path"]) if marker.get("state_path") else None
    unfinished = marker.get("state") == "running" or (state is not None and state.get("status") != "complete")
    if not unfinished:
        return None, []
    tickets = sorted({str(l.get("ticket")) for l in (state or {}).get("launches", [])
                      if isinstance(l, dict) and l.get("ticket")})
    item = {"kind": "epic-run", "epic": epic, "label": epic + " epic run", "state": marker.get("state"),
            "age_days": days(marker, now), "tickets": tickets,
            "resume": "/notion-dev:work " + epic + " --all", "note": None}
    if is_live(marker, now):
        session = str(marker.get("claude_session") or "?")[:8]
        item.update(resume=None, note="running in session " + session
                    + " (claude attach " + session + " if it is a background session)")
    return item, tickets


def goes_on(root, ticket, marker):
    """Whether the epic run that launched this ticket can go on with it, so that its own line says enough. Not one that
    was cleared, and not one that no version here can go on with: clearing is its only way out."""
    from align import lost                   # lazy: it imports this module
    return marker.get("state") != "dismissed" and not (marker.get("state") in ("running", "stopped") and lost(root, ticket))


def ticket_item(ticket, marker, now):
    item = {"kind": "ticket-run", "ticket": ticket, "state": marker.get("state"), "phase": marker.get("phase"),
            "age_days": days(marker, now), "label": ticket + " " + str(marker.get("state")), "note": None}
    if is_live(marker, now):
        item.update(resume=None, note="running in another session")
    else:
        item["resume"] = "/notion-dev:work " + ticket
    return item


def holds_work(root, tree):
    """Whether this worktree has something the base does not have, or git cannot say."""
    settings = dictionary(config(root).get("git"))
    base = settings.get("prTargetBranch") or settings.get("baseBranch") or "main"
    ok, changed, _ = git(["--no-optional-locks", "status", "--porcelain", "--untracked-files=all"], tree, timeout=GIT_FAST)
    return not ok or bool(changed.strip()) or not any(
        git(["merge-base", "--is-ancestor", "HEAD", ref], tree, timeout=GIT_FAST)[0]
        for ref in ("refs/remotes/origin/%s" % base, "refs/heads/%s" % base))


def worktree_items(root, markers):
    ok, out, _ = git(["worktree", "list", "--porcelain"], root, timeout=GIT_FAST)
    if not ok:
        return []
    key = (config(root).get("project") or {}).get("key")
    branch_re = re.compile(TICKET_BRANCH.format(key=re.escape(key) if isinstance(key, str) and key else ANY_KEY))
    container = os.path.normcase(os.path.realpath(str(root.parent / (root.name + "-worktrees"))))
    items = []
    for block in out.split("\n\n"):
        fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
        path, branch = fields.get("worktree"), branch_re.match(fields.get("branch", ""))
        if not path or not branch or not os.path.isdir(path):
            continue
        if os.path.dirname(os.path.normcase(os.path.realpath(path))) != container:
            continue
        ticket = branch.group(1)
        marker = markers.get(ticket)
        if marker and marker.get("state") in ("running", "stopped"):
            continue                    # its ticket-run item already reports it
        item = {"ticket": ticket, "path": slashed(path), "branch": fields["branch"][len("refs/heads/"):]}
        cleared = bool(marker) and marker.get("state") == "dismissed" and marker.get("merged") is False
        if cleared and holds_work(root, path):
            item.update(kind="worktree", label=ticket + " worktree", resume=None,
                        note=NOT_MERGED + ". Remove the worktree, or run `dismiss-run --pr N` once its work is merged")
        elif marker and marker.get("state") in ("complete", "dismissed"):
            item.update(kind="leftover-worktree", label=ticket + " leftover worktree", resume=None,
                        note=("it holds no work" if cleared else "merged") + "; worktree left behind")
        else:
            item.update(kind="worktree", label=ticket + " worktree", resume="/notion-dev:work " + ticket, note=None)
        items.append(item)
    return items


def inflight(root, now=None):
    """What is in flight in this checkout, each item with the command that resumes it.

    Offline and read-only: run markers under `.claude/notion-dev/runs/`, the state of epic runs, and
    `git worktree list`. No `gh`, no network, nothing created."""
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    local = root / ".claude" / "notion-dev"
    markers = {}
    runs = local / "runs"
    for path in sorted(runs.glob("*.json")) if runs.is_dir() else []:
        body = read_object(path)
        if body is not None and not path.stem.startswith("preflight-"):
            markers[path.stem] = body
    items, launched = epic_runs(local, markers, now)
    launched = {ticket for ticket in launched if goes_on(root, ticket, markers.get(ticket, {}))}
    for ticket, marker in markers.items():
        if (TICKET_MARKER.fullmatch(ticket) and not ticket.startswith("coordinator-")
                and marker.get("state") in ("running", "stopped") and ticket not in launched):
            try:
                items.append(ticket_item(ticket, marker, now))
            except MARKER_ERRORS:
                continue
    items += [i for i in worktree_items(root, markers) if i["ticket"] not in launched]
    items.sort(key=lambda i: (KIND_ORDER.index(i["kind"]), i.get("epic") or i.get("ticket") or ""))
    return {"items": items}


# ---------------------------------------------------------------- card

FETCH_SECONDS = 10
SOURCE_SECONDS = 15
STALE_DAYS = 7
SOURCE_LINES = 3
MAX_LINES = 30
GROUP_LINES = 10              # of each group of tickets
TEXT_LIMIT = 240
REASON_LIMIT = 400            # a failure reason can carry the command that fixes it
TAGS = ("fact", "stale", "warn")
ACTIONS = [{"label": "Talk it through", "prompt": "/notion-dev:status"}]
RESOLVED = ("merged", "delivered", "done", "dropped")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
# `next_phase` composes these causes; a coordinator ended on one is waiting for the owner.
WAIT_CAUSES = ("approval needed: ", "owner question: ")


def clean(text, limit=TEXT_LIMIT):
    """One printable line: source and brief text is data, never terminal control."""
    text = CONTROL.sub(" ", str(text)).rstrip()
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


def line(text, tag="fact", ref=None, limit=TEXT_LIMIT):
    out = {"text": clean(text, limit), "tag": tag}
    if ref:
        out["ref"] = clean(ref)
    return out


def section(title, lines, note=None):
    if not lines:
        return None
    out = {"title": title, "lines": lines}
    if note:
        out["note"] = note
    return out


def capped(lines, limit=MAX_LINES):
    if len(lines) <= limit:
        return lines
    return lines[:limit] + [line("+%d more" % (len(lines) - limit))]


def parse_iso(stamp):
    """An aware datetime from an ISO stamp (`Z` or an offset; none means UTC), else None."""
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def dictionary(value):
    return value if isinstance(value, dict) else {}


def kill_tree(process):
    """The child and everything it started: a surviving grandchild keeps running past its cap."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=5)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    process.kill()
    process.wait()


def run_capped(argv, cwd, timeout):
    """(exit code, or None on timeout; stdout; stderr). Output goes to files, never to pipes a
    grandchild could hold open past the cap."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "PYTHONUTF8": "1"}
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(argv, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                   env=env, start_new_session=os.name != "nt")
        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            kill_tree(process)
            code = None
        out.seek(0)
        err.seek(0)
        return code, out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")


def in_flight(root, now):
    lines = []
    for item in inflight(root, now)["items"]:
        parts = [item["label"]]
        if item.get("phase"):
            parts.append(str(item["phase"]))
        if item.get("age_days") is not None:
            parts.append("%dd ago" % item["age_days"])
        text = " \u00b7 ".join(parts)
        if item.get("resume"):
            text += " \u2014 " + item["resume"]
        if item.get("note"):
            text += " \u2014 " + item["note"]
        age = item.get("age_days", 0)
        old = item["kind"] == "leftover-worktree" or (item.get("resume") and (age is None or age >= STALE_DAYS))
        lines.append(line(text, "stale" if old else "fact", item.get("ticket") or item.get("epic")))
    return section("In flight", lines)


def waiting(root, now):
    """Epic runs that ended on an approval or an owner question. Ticket run markers carry only a
    free-text `cause`, so nothing is read into it."""
    lines = []
    runs = Path(root) / ".claude" / "notion-dev" / "runs"
    for item in inflight(root, now)["items"]:
        if item["kind"] != "epic-run" or not item.get("resume"):
            continue
        marker = read_object(runs / ("coordinator-" + item["epic"] + ".json")) or {}
        state = read_object(marker["state_path"]) if isinstance(marker.get("state_path"), str) else None
        cause = (state or {}).get("cause")
        if isinstance(cause, str) and any(prefix in cause for prefix in WAIT_CAUSES):
            lines.append(line(item["label"] + " \u2014 " + cause, "warn", item["epic"]))
    return section("Waiting", lines)


def brief_rows(path):
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").split("\n")


def epic_key(path):
    """The epic a brief belongs to: the key its filename starts with."""
    return "-".join(path.stem.split("-")[:2])


def brief_paths(root):
    directory = dictionary(config(root).get("knowledge")).get("dir") or "knowledge"
    return sorted((Path(root) / directory / "epic").glob("*.md"))


def saved_board(root):
    """The Board the `tickets` command saved last, or None when there is none of this repository yet."""
    path = Path(root) / ".claude" / "notion-dev" / "tickets.json"
    if not path.is_file():
        return None
    body = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(body, dict) and body.get("version") == 1:      # filled from Notion
        return None
    if not isinstance(body, dict) or body.get("version") != 2 or not isinstance(body.get("tickets"), list):
        raise ValueError("tickets.json is not a version 2 ticket list")
    return body if body.get("repo") == dictionary(config(root).get("tickets")).get("repo") else None


def as_of(synced, now):
    """When a list was read, and how long ago that is."""
    when, age = parse_iso(synced), age_minutes(synced, now)
    if when is None:
        return "an unknown time"
    count, unit = ((age, "minute") if age < 120 else (age / 60, "hour") if age < 48 * 60 else (age / 1440, "day"))
    count = max(1, int(count))
    return "%s UTC, %d %s%s ago" % (when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M"), count, unit, "" if count == 1 else "s")


def natural(key):
    head, _, number = key.rpartition("-")
    return head, int(number) if number.isdigit() else 0, key


def name_of(row):
    """An issue without a ticket number goes by its issue number, which the `tickets` command takes too."""
    return row["key"] or "#%s" % row["number"]


def once(rows):
    """One row per name, the open one first: two issues can have the same number, and each says so."""
    found = {}
    for row in sorted(rows, key=lambda r: not r["open"]):
        found.setdefault(name_of(row), row)
    return sorted(found.values(), key=lambda r: natural(name_of(r)))


def work_of(row):
    """Where a ticket in progress is worked on."""
    claim = row["claim"]
    where = "no machine holds it" if not claim else "on this machine" if claim["mine"] else \
        "on %s since %s" % (claim["machine"], claim["at"])
    return where + (", pull request #" + row["prs"][-1].rsplit("/", 1)[1] if row["prs"] else "")


def why_not(row, board):
    """The Board's reason why this open ticket cannot be taken now, "" if it can or simply goes on here. Work that
    is going on never hides another reason, and a wait also says how far the other ticket is: the next step can be
    somebody else's merge."""
    running, claim = row["stage"] == "in-progress", row["claim"]
    fine = running and row["accepted"] == "yes" and not row["problem"]
    why = "" if fine else model._why_not(dict(row, claim=None))
    if row["under_way"] and not (fine and claim and claim["mine"]):
        why = "; ".join(filter(None, [why, "in progress%s %s" % ("" if claim else ", but", work_of(row))]))
    waits = {blocker["key"] for blocker in row["waits_for"] if blocker["open"]} if row["stage"] == "blocked" else ()
    return "; ".join(([why] if why else []) + ["%s is in progress %s" % (other["key"], work_of(other)) for other in board["tickets"]
                              if other["key"] in waits and other["under_way"] and other["claim"]])


def unreadable(epic):
    """What is wrong with an epic's "Done when" list, or "": what is not read must not look done."""
    errors = epic.get("goal_errors") or []      # a list saved by an older version has none
    lines = [error.split("item: ", 1)[1] for error in errors if "item: " in error]
    return "Done when has lines that cannot be read: " + "; ".join(lines) if lines else "Done when has no items" if errors else ""


def plan_of(epic, board):
    """What the Board says about an open epic, as lines."""
    left = ["external: " + item["text"] if item["kind"] == "external" else item["key"]
            for item in epic["done_when"] if not item["met"]]
    starts = [entry for entry in board["start_next"] if entry["key"] in epic["order"]]
    return (["Goal: " + epic["goal"]] if epic["goal"] else []) + [
        "%d of %d tickets are done." % (epic["done"], epic["total"])] + (
        [unreadable(epic)] if unreadable(epic) else []) + (
        ["Done when, still open: " + ", ".join(left)] if left else []) + (
        ["Can start, in this order: " + ", ".join(entry["key"] for entry in starts)] if starts else [])


def ticket_sections(root, now):
    """The Board as the last `tickets` call saved it. Every open ticket is in exactly one group, and its place
    and its reason are the Board's own."""
    from setup_project import check          # it imports this module
    stop = check(root)
    if stop:
        return [section("Tickets", [line(stop, "warn")])]
    board = saved_board(root)
    if board is None:
        return []
    synced = parse_iso(board.get("synced"))
    stale = synced is None or now - synced > timedelta(days=STALE_DAYS)
    rows, reasons = [r for r in once(board["tickets"]) if r["open"]], {e["key"]: e["reason"] for e in board["start_next"]}

    def text(row, more, warn=False):
        return line("[%s] %s%s" % (name_of(row), row["title"], " \u2014 " + " ".join(more.split()) if more else ""),
                    "warn" if warn or row["problem"] else "stale" if stale else "fact", row["url"])

    tickets = [r for r in rows if not r["is_epic"]]
    places = {key: place for place, key in enumerate(reasons)}
    # One that is under way without the label stays with its reason where it has one.
    going = [r for r in tickets if r["stage"] == "in-progress" or r["under_way"] and r["stage"] == "can-start" and not r["problem"]]
    asked = [r for r in tickets if r["stage"] == "to-decide"]
    ready = sorted((r for r in tickets if r["key"] in reasons), key=lambda r: places[r["key"]])
    held = [r for r in tickets if r not in going + asked + ready]
    plans = {e["key"]: e for e in board["epics"]}
    epics = [text(r, "; ".join(filter(None, ["%d of %d done" % (plans[r["key"]]["done"], plans[r["key"]]["total"]),
                                             unreadable(plans[r["key"]]), plans[r["key"]]["goal"], r["problem"]])),
                  bool(unreadable(plans[r["key"]]))) for r in rows if r["is_epic"]]
    found = [section(title, capped(lines, GROUP_LINES)) for title, lines in (
        ("Look at", [line(nudge["text"], "warn", nudge["key"]) for nudge in board["nudges"]]),
        ("Epics", epics),
        ("In progress", [text(r, why_not(r, board) or work_of(r), r["accepted"] != "yes") for r in going]),
        ("To decide", [text(r, why_not(r, board)) for r in asked]),
        ("Start next", [text(r, reasons[r["key"]]) for r in ready]),
        ("Cannot start", [text(r, why_not(r, board)) for r in held])) if lines]
    if found:
        found[0]["note"] = "tickets as of " + as_of(board.get("synced"), now) + (" (stale)" if stale else "")
    return found


def commits_since(root, since):
    """(first-parent commits on origin's base branch after `since`, why the fetch failed or "")."""
    base = dictionary(config(root).get("git")).get("baseBranch") or "main"
    code, _, err = run_capped(["git", "fetch", "-q", "origin"], root, FETCH_SECONDS)
    refs = ["refs/remotes/origin/" + base, "refs/heads/" + base]
    ref = next((r for r in refs if git(["rev-parse", "--verify", "-q", r], root)[0]), None)
    lines = []
    if ref is None:
        lines.append(line("no ref for base branch " + base, "warn"))
    else:
        ok, out, err = git(["log", "--first-parent", "--since=" + since,
                            "--format=%h%x09%cs%x09%D%x09%s", ref, "--"], root)
        if not ok:
            lines.append(line("git log failed: " + err, "warn"))
        for row in out.splitlines() if ok else []:
            commit, date, refs_on, subject = (row.split("\t", 3) + ["", "", ""])[:4]
            tags = [r[len("tag: "):] for r in refs_on.split(", ") if r.startswith("tag: ")]
            tagged = " (tag %s)" % ", ".join(tags) if tags else ""
            lines.append(line("%s %s%s" % (date, subject, tagged), ref=commit))
    return capped(lines), why_no_git(code, err, FETCH_SECONDS)


def closed_since(board, since):
    """The tickets closed after `since`."""
    after, lines = parse_iso(since), []
    for row in once(board["tickets"]) if board else ():
        closed = parse_iso(row["closed"])
        if row["key"] and row["stage"] in RESOLVED and after and closed and closed > after:
            lines.append(line("[%s] %s \u2014 %s" % (row["key"], row["title"], row["stage"]), ref=row["url"]))
    return lines


def done_since(root, since):
    lines, trouble = commits_since(root, since)
    try:
        lines += closed_since(saved_board(root), since)
    except (OSError, ValueError):
        pass                                # the ticket sections report the broken list
    if trouble and not lines:
        lines.append(line("nothing new on local refs", "stale"))
    return section("Done since", lines, "local refs" if trouble else None)


def git_bash(exec_path):
    """Git for Windows' bash.exe above `git --exec-path`, or None."""
    for parent in Path(exec_path).parents:
        candidate = parent / "bin" / "bash.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def source_bash(root):
    """A bare `bash` on Windows finds System32's WSL launcher first, so ask git where its own is."""
    if os.name != "nt":
        return "bash"
    ok, out, _ = git(["--exec-path"], root, timeout=GIT_FAST)
    found = git_bash(out) if ok else None
    if found is None:
        raise OSError("Git for Windows bash.exe not found above `git --exec-path`")
    return found


def source_lines(name, command, bash, root):
    try:
        code, out, err = run_capped([bash, "-c", command], root, SOURCE_SECONDS)
    except OSError as error:
        return [line("%s: %s" % (name, error), "warn")]
    if code is None:
        return [line(name + ": timed out", "warn")]
    if code != 0:
        reason = next((r for r in err.splitlines()[::-1] + out.splitlines()[::-1] if r.strip()), "")
        text = "%s: exit %d%s" % (name, code, ": " + clean(reason.strip(), REASON_LIMIT) if reason else "")
        return [line(text, "warn", limit=len(text))]
    items = [r for r in out.splitlines() if r.strip()]
    return [line("%s: %d new" % (name, len(items)))] + [line("  " + clean(r).strip()) for r in items[:SOURCE_LINES]]


def shell_python(python):
    """`knowledge.python` as shell words: an existing path is one quoted word, `py -3` stays two."""
    return shlex.quote(slashed(python)) if os.path.isfile(python) else python


def log_failure(root, signature, where, observed):
    """One issue-log entry a day: the card is rendered every minute while the window is open, and
    nobody else records what it could not read. The source's name and output stay out: they are the
    owner's own, and the harvest publishes what it reads."""
    try:
        import issue_log
        import workflow
        path = workflow.local_dir(workflow.primary(str(root))) / issue_log.LOG_NAME
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if path.is_file():
            section = path.read_text(encoding="utf-8", errors="replace").split("## " + signature + "\n")
            if len(section) > 1 and "**Last seen**: " + today in section[-1].split("\n## ")[0]:
                return
        issue_log.record(str(root), signature, "degraded", where,
                         {"expected": "the card section reads", "observed": observed,
                          "effect": "the card shows a warning line instead"})
    except Exception:                    # a log that cannot be written never costs the card
        pass


def run_sources(root, since):
    """Every configured source in parallel, shown in rank order: `N new` and the newest lines."""
    root = Path(root)
    settings = config(root)
    sources = [s for s in settings.get("sources") or [] if isinstance(s, dict)]
    if not sources:
        return None
    sources.sort(key=lambda s: s["rank"] if isinstance(s.get("rank"), (int, float)) else float("inf"))
    when = parse_iso(since)
    values = {"{since}": when.strftime("%Y-%m-%d") if when else str(since),
              "{python}": shell_python(dictionary(settings.get("knowledge")).get("python") or "python3"),
              "{plugin}": slashed(Path(__file__).resolve().parent)}
    bash = source_bash(root)
    results = [None] * len(sources)

    def read(index, source):
        name = str(source.get("name") or "source")
        command = source.get("read")
        if not isinstance(command, str) or not command.strip():
            results[index] = [line(name + ": no `read` command", "warn")]
            return
        for placeholder, value in values.items():
            command = command.replace(placeholder, value)
        results[index] = source_lines(name, command, bash, root)

    threads = [threading.Thread(target=read, args=(i, s)) for i, s in enumerate(sources)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for index, rows in enumerate(results):
        if rows is None or rows[0]["tag"] == "warn":
            failed = re.search(r": (exit \d+|timed out|no `read` command)", rows[0]["text"] if rows else "")
            log_failure(root, "card:source-failed", "card Sources",
                        "source %d of %d: %s" % (index + 1, len(results),
                                                 failed.group(1).replace("`", "") if failed else "did not run"))
    return section("Sources", [row for i, rows in enumerate(results)
                               for row in rows or [line("source %d failed" % (i + 1), "warn")]])


def guarded(title, build, *args):
    """What `build` gives, or a section with one `warn` line: a broken input never costs the rest of the card."""
    try:
        return build(*args)
    except Exception as error:
        log_failure(args[0], "card:section-failed", "card " + title, title + " section: " + type(error).__name__)
        return section(title, [line("%s could not be read%s" % (title, debugged(error)), "warn")])


def card(root, since, now=None):
    root = Path(root).resolve()
    now = now or datetime.now(timezone.utc)
    # git fetch and the sources are the slow parts; side by side they stay under `cs`'s 20 s.
    slow = {}
    threads = [threading.Thread(target=lambda t=t, b=b: slow.update({t: guarded(t, b, root, since)}))
               for t, b in (("Done since", done_since), ("Sources", run_sources))]
    for thread in threads:
        thread.start()
    board = guarded("Tickets", ticket_sections, root, now)
    sections = [guarded("In flight", in_flight, root, now), guarded("Waiting", waiting, root, now)]
    sections += board if isinstance(board, list) else [board]
    for thread in threads:
        thread.join()
    sections += [slow.get("Done since"), slow.get("Sources")]
    name = dictionary(config(root).get("project")).get("name") or root.name
    return {"version": 1, "project": str(name), "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "since": since, "sections": [s for s in sections if s], "actions": [dict(a) for a in ACTIONS]}


def validate(body):
    """What card.v1.schema.json requires, without a jsonschema library; [] means valid."""
    errors = []

    def shape(value, where, required, optional=()):
        if not isinstance(value, dict):
            errors.append(where + " is not an object")
            return {}
        errors.extend(where + " lacks " + key for key in required if key not in value)
        errors.extend(where + " has unknown key " + str(key) for key in value
                      if key not in required and key not in optional)
        return value

    def text(value, where, key, empty=False):
        if key in value and not (isinstance(value[key], str) and (empty or value[key])):
            errors.append(where + "." + key + " is not a string" + ("" if empty else " with content"))

    def items(value, where, key, minimum=0):
        found = value.get(key, [])
        if not isinstance(found, list) or (key in value and len(found) < minimum):
            errors.append("%s.%s is not a list of at least %d" % (where, key, minimum))
            return []
        return found

    top = shape(body, "card", ("version", "project", "generated", "since", "sections", "actions"))
    if "version" in top and top["version"] != 1:
        errors.append("card.version is not 1")
    for key in ("project", "generated", "since"):
        text(top, "card", key)
    for i, raw in enumerate(items(top, "card", "sections")):
        where = "sections[%d]" % i
        part = shape(raw, where, ("title", "lines"), ("note",))
        text(part, where, "title")
        text(part, where, "note", empty=True)
        for j, entry in enumerate(items(part, where, "lines", 1)):
            at = "%s.lines[%d]" % (where, j)
            row = shape(entry, at, ("text", "tag"), ("ref",))
            text(row, at, "text")
            text(row, at, "ref", empty=True)
            if "tag" in row and row["tag"] not in TAGS:
                errors.append(at + ".tag is not one of " + ", ".join(TAGS))
    for i, raw in enumerate(items(top, "card", "actions")):
        where = "actions[%d]" % i
        action = shape(raw, where, ("label", "prompt"))
        text(action, where, "label")
        text(action, where, "prompt")
    return errors


def publish(root):
    """Write `.claude/notion-dev/card-provider.json`, which tells `cs` how to run this script, the facts
    and, in a project with its tickets on GitHub, the `tickets` command.

    Only in a configured repository, and only when a command differs from the file's: a plugin
    update moves this script, a config change moves the interpreter."""
    root = Path(root)
    settings = read_object(root / ".claude" / "notion-dev.config.json")
    if settings is None:
        return
    python = dictionary(settings.get("knowledge")).get("python")
    if not isinstance(python, str) or not python.strip():
        python = "python3"
    # An existing file is one executable (a Windows path may hold spaces); else words, `py -3`.
    words = [python] if os.path.isfile(python) else python.split()
    argv = [slashed(word) for word in words + [os.path.abspath(__file__)]]
    beside = lambda name: argv[:-1] + [slashed(Path(os.path.abspath(__file__)).with_name(name))]
    body = {"version": 1, "argv": argv, "facts": beside("facts_card.py")}
    if dictionary(settings.get("tickets")):
        body["tickets"] = beside("tickets.py") + ["rpc"]
    pointer = root / ".claude" / "notion-dev" / "card-provider.json"
    current = read_object(pointer) or {}
    if {name: value for name, value in current.items() if name != "written"} == body:
        return
    from runtime import atomic_json          # lazy: the card itself needs neither
    from workflow import local_dir
    local_dir(root)                          # creates the self-ignoring directory
    atomic_json(pointer, dict(body, written=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    if argv[:1] == ["publish"]:
        parser.add_argument("--root", required=True, help="the project's main checkout")
        publish(parser.parse_args(argv[1:]).root)
        return 0
    parser.add_argument("--root", required=True, help="the project's main checkout")
    parser.add_argument("--since", required=True, help="ISO time of the last look")
    args = parser.parse_args(argv)
    if parse_iso(args.since) is None:
        parser.error("--since is not an ISO time: " + args.since)     # git would accept it as anything
    print(json.dumps(card(args.root, args.since), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
