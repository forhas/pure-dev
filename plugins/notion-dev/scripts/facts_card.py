#!/usr/bin/env python3
"""The facts the `cs` window's review is made from (facts JSON v1).

  facts_card.py --root <main checkout> --since <ISO time of the last look>

Tickets, epics, unfinished runs, pull requests and what the project's sources say, each with an id
the review can cite. It changes nothing but the saved ticket list; the network is used only by `git fetch`,
`gh` and the configured source commands. Whatever cannot be read becomes one entry in `warnings`, never a failure. Shape:
schema/facts-card.v1.schema.json, checked by `validate`. Standard library only, UTF-8, LF.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import re
import sys
import threading
import time
from pathlib import Path

import align
import card
import ticket_model as model

GH_SECONDS = 20
BOARD_SECONDS = 45         # for the whole ticket list: `cs` waits 90 s for all the facts, the sources take up to 60
SOURCE_SECONDS = 60
SOURCE_DAYS = 30           # how far back a review reads the sources, whatever the last look
SOURCE_CHARS = 150000      # of all sources together, newest first
TICKET_CHARS = 1000        # of each open, accepted ticket's text
TEXT_CHARS = 50000         # of all those texts together: with many tickets each gets less
PR_FIELDS = "number,title,state,isDraft,headRefName,url"
STATES = ("sent", "received", "draft", "unknown")
KINDS = align.DIRECT + tuple(align.KINDS)
PROMPTS = {"start": "/notion-dev:work {key}", "finish": "/notion-dev:work {key}", "talk": "/notion-dev:status",
           "write": "/notion-dev:new --file {file}", "improve": "/notion-dev:new {key}"}
# `direct`: the window applies these itself, through the provider's `tickets` command.
APPLY = {"prompt": "/notion-dev:align {file}", "dir": align.DIR.as_posix(), "kinds": list(KINDS),
         "direct": list(align.DIRECT)}
SHAPE = {
    "tickets": {"id": str, "key": str, "title": str, "status": str, "resolved": bool, "epic": str, "url": str,
                "claimed": bool, "blocked": str},
    "epics": {"id": str, "key": str, "title": str, "open": bool, "brief_date": str, "next": list, "threads": list},
    "runs": {"id": str, "key": str, "kind": str, "state": str, "phase": str, "age_days": int, "live": bool,
             "pr": int, "pr_merged": bool, "clearable": bool},
    "prs": {"id": str, "number": int, "title": str, "state": str, "draft": bool, "branch": str, "url": str},
    "items": {"id": str, "source": str, "state": str, "time": str, "people": str, "subject": str, "text": str,
              "link": str},
}
SECTIONS = ("tickets", "epics", "runs", "prs", "items", "done")     # what `unread` can name
OPTIONAL = {"tickets": {"text": str, "text_sha": str}, "epics": {"goal_state": str}}


def read_board(root):
    """(the Board or None, {issue number: its text}, what to warn about)."""
    from setup_project import check          # lazy, as in card.py
    from ticket_store import Store
    stop = check(root)
    if stop:
        return None, {}, [stop]
    store = Store(root)
    store.github.deadline = time.monotonic() + BOARD_SECONDS
    try:
        board = store.load()
    except Exception as error:               # whatever it was, the last list is better than none
        board = store.cached()
        return board, {}, ["The tickets could not be read from GitHub (%s). %s" % (
            card.clean(str(error), 160), "These are as of %s." % card.as_of(board.get("synced"), store.now())
            if board else "There is no saved list either.")]
    return board, {t["number"]: model.requirements(t["body"]) for t in store.tickets}, []


def ticket_rows(board, texts):
    """The tickets; of the issues without a ticket number only the open ones, which wait for a decision."""
    rows = [r for r in card.once(board["tickets"]) if not r["is_epic"] and (r["key"] or r["open"])]
    told = {r["number"] for r in rows if r["open"] and r["accepted"] == "yes" and texts.get(r["number"])}
    share, found = min(TICKET_CHARS, TEXT_CHARS // max(1, len(told))), []
    for row in rows:
        name = card.name_of(row)
        found.append({"id": "ticket:" + name, "key": name, "title": row["title"], "status": row["stage"],
                      "resolved": not row["open"], "epic": row["epic"], "url": row["url"],
                      "claimed": row["under_way"],
                      "blocked": card.clean(card.why_not(row, board)) if row["open"] else "",
                      "text_sha": row["text_sha"]})
        if row["number"] in told:
            found[-1]["text"] = texts[row["number"]][:share]
    return found


def read_briefs(root, warnings):
    """{epic: (date of its brief, its open threads)}: what GitHub does not know about an epic."""
    briefs = {}
    for path in card.brief_paths(root):
        try:
            rows = card.brief_rows(path)
        except (OSError, ValueError) as error:
            warnings.append("The brief %s could not be read (%s)." % (path.name, type(error).__name__))
            continue
        ok, date, _ = card.git(["log", "-1", "--format=%cs", "--", path.relative_to(root).as_posix()], root,
                               timeout=card.GIT_FAST)
        start, end = model.region(rows, "## Open threads")
        briefs[card.epic_key(path)] = (date if ok else "", [] if start is None else
                                       [" ".join(r.split()) for r in model.logical(rows[start + 1:end])])
    return briefs


def epic_rows(board, briefs):
    plans, found = {e["key"]: e for e in board["epics"]}, []
    for row in card.once(r for r in board["tickets"] if r["is_epic"]):
        date, threads = briefs.get(row["key"], ("", []))
        found.append({"id": "epic:" + row["key"], "key": row["key"], "title": row["title"], "open": row["open"],
                      "brief_date": date, "next": card.plan_of(plans[row["key"]], board) if row["open"] else [],
                      "threads": threads if row["open"] else []})
        if plans[row["key"]].get("goal_state"):      # a list saved by an older version has none
            found[-1]["goal_state"] = plans[row["key"]]["goal_state"]
    return found


def pull_requests(root, items):
    """(open PRs, {run key: its PR or None}, what to warn about, whether every run could be read);
    raises when `gh` cannot answer."""
    from workflow import gh_values           # lazy: only this section needs it
    end = time.monotonic() + GH_SECONDS

    def ask(*args):
        values = gh_values(root, ["pr"] + list(args) + ["--json", PR_FIELDS], end)
        return values[0] if values else []

    prs = [{"id": "pr:%d" % p["number"], "number": p["number"], "title": str(p.get("title") or ""),
            "state": str(p.get("state") or ""), "draft": bool(p.get("isDraft")),
            "branch": str(p.get("headRefName") or ""), "url": str(p.get("url") or "")}
           for p in ask("list", "--state", "open", "--limit", "50")]
    of_run, notes, whole = {}, [], True
    for item in items:
        if item["kind"] != "ticket-run" or not item.get("resume"):
            continue
        try:
            of_run[item["ticket"]] = align.own_pull(root, item["ticket"], end)
        except align.Refused as error:       # nobody can go on with it from here, or not now
            notes.append("%s: %s." % (item["ticket"], error))
            whole = whole and not isinstance(error, align.Locked)
    return prs, of_run, notes, whole


def run_notes(root, items, of_run, resolved_keys):
    """What clearing a run would leave behind, and what an earlier clearing left."""
    found = [(key, align.warning_of(root, key, own, key in resolved_keys)) for key, own in of_run.items()]
    found += [(i["ticket"], "%s in %s (branch %s)" % (i["note"], i["path"], i["branch"])) for i in items
              if i["kind"] == "worktree" and i["note"]]
    return ["%s: %s." % (key, card.clean(text, 1000)) for key, text in found if text]


def run_rows(root, items, of_run, resolved_keys):
    rows = []
    for item in items:
        key = item.get("ticket") or item.get("epic")
        pr = of_run.get(key) or {}
        merged = align.is_merged(pr) and not align.lost(root, key)
        rows.append({"id": "run:" + key, "key": key, "kind": item["kind"], "state": str(item.get("state") or ""),
                     "phase": str(item.get("phase") or ""), "age_days": item.get("age_days") or 0,
                     "live": item["kind"].endswith("-run") and not item.get("resume"),
                     "pr": pr.get("number") or 0, "pr_merged": merged,
                     "clearable": key in of_run and not align.left_of(root, key, pr, key in resolved_keys)})
    return list({r["id"]: r for r in reversed(rows)}.values())[::-1]      # one row per key, the first kept


def facts(root, since, now=None):
    root = Path(root).resolve()
    now = now or datetime.now(timezone.utc)
    warnings, slow, missed = [], {}, set()       # `missed`: the sections that are missing, partial or not as of now

    def attempt(section, what, read):
        try:
            return read()
        except Exception as error:
            warnings.append("%s could not be read (%s)." % (what, type(error).__name__))
            missed.add(section)
            return []
    items = attempt("runs", "The unfinished runs", lambda: card.inflight(root, now)["items"])

    def background(name, build):
        def work():
            try:
                slow[name] = build()
            except Exception as error:       # whatever it was, the rest of the facts stand
                slow[name] = error
        thread = threading.Thread(target=work)
        thread.start()
        return thread

    threads = [background("gh", lambda: pull_requests(root, items)),
               background("board", lambda: read_board(root)),
               background("done", lambda: card.commits_since(root, since)),
               background("sources", lambda: read_sources(root, now))]
    told = len(warnings)
    briefs = read_briefs(root, warnings)
    missed.update(["epics"] if len(warnings) > told else [])
    for thread in threads:
        thread.join()
    if isinstance(slow["gh"], Exception):
        warnings.append("Pull requests could not be read (gh: %s)." % card.clean(str(slow["gh"]), 160))
        slow["gh"] = [], {}, [], False
        missed.add("prs")
    if isinstance(slow["done"], Exception):
        warnings.append("Finished work could not be read (%s)." % type(slow["done"]).__name__)
        slow["done"] = [], False
    if isinstance(slow["sources"], Exception):
        slow["sources"] = [], ["The sources could not be read (%s)." % type(slow["sources"]).__name__], False
    if isinstance(slow["board"], Exception):
        slow["board"] = None, {}, ["The tickets could not be read (%s)." % card.clean(str(slow["board"]), 160)]
    board, texts, notes = slow["board"]
    if notes:                                # there is no list, or an old one
        missed.update(("tickets", "epics", "done"))
    tickets = attempt("tickets", "The tickets", lambda: ticket_rows(board, texts)) if board else []
    epics = attempt("epics", "The epics", lambda: epic_rows(board, briefs)) if board else []
    # Of an open ticket the problem is the reason why it cannot start.
    warnings += notes + list(dict.fromkeys("%s: %s" % (card.name_of(r), r["problem"]) for r in board["tickets"]
                                           if r["problem"] and (r["is_epic"] or not r["open"])) if board else [])
    warnings += slow["sources"][1]
    prs, of_run, notes, whole = slow["gh"]
    resolved = {t["key"] for t in tickets if t["resolved"]}
    warnings += notes + (run_notes(root, items, of_run, resolved) if board else [])
    commits, fetched = slow["done"]
    # What a stopped run is worth depends on its pull request and on its ticket.
    if (not whole or "tickets" in missed) and any(i["kind"] == "ticket-run" and i.get("resume") for i in items):
        missed.add("runs")
    missed.update(["items"] if not slow["sources"][2] else [])
    missed.update(["done"] if not fetched or any(r["tag"] == "warn" for r in commits) else [])
    name = card.dictionary(card.config(root).get("project")).get("name") or root.name
    found = {"version": 1, "project": str(name), "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tickets_synced": str(board.get("synced") or "") if board else "", "tickets": tickets, "epics": epics,
            "runs": run_rows(root, items, of_run, resolved), "prs": prs,
            "items": slow["sources"][0],
            "done": [r["text"] for r in commits + card.closed_since(board, since) if r["tag"] == "fact"],
            "warnings": warnings, "prompts": dict(PROMPTS), "apply": dict(APPLY)}
    return dict(found, unread=[name for name in SECTIONS if name in missed]) if missed else found


def parse_blocks(text, index, name):
    """(items, warnings) from a source's `review` output:

        == <id> \u00b7 <state> \u00b7 <time> \u00b7 <people> \u00b7 <subject>
        link: https://...            (optional)
          the text, every line indented

    Only a header at column 0 starts an item, and only a newline ends a row: a source indents after each
    newline, so nothing inside a message can pose as an item."""
    items, notes, seen = [], [], set()
    body, stray, twice, fresh = None, 0, 0, False
    for row in text.split("\n"):
        row = row[:-1] if row.endswith("\r") else row
        if row.startswith("== "):
            parts = [p.strip() for p in row[3:].split(" \u00b7 ", 4)]
            body, fresh = None, True
            if len(parts) != 5 or not parts[0]:
                stray += 1
            elif parts[0] in seen:
                twice += 1
            else:
                seen.add(parts[0])
                body = []
                items.append({"id": "src:%d:%s" % (index, parts[0]), "source": name,
                              "state": parts[1] if parts[1] in STATES else "unknown", "time": parts[2],
                              "people": parts[3], "subject": parts[4], "text": body, "link": ""})
            continue
        if fresh and row.startswith("link: "):
            if body is not None and re.fullmatch(r"https://\S+", row[len("link: "):].strip()):
                items[-1]["link"] = row[len("link: "):].strip()
        elif row.startswith("-- "):
            notes.append("%s: %s" % (name, card.clean(row[3:], 200)))
        elif row[:1] in (" ", "\t") or not row:
            if body is not None:
                body.append(row)
        else:
            stray += 1
        fresh = False
    for item in items:
        rows = item["text"]
        indent = min((len(r) - len(r.lstrip()) for r in rows if r.strip()), default=0)
        item["text"] = "\n".join(r[indent:].rstrip() for r in rows).strip("\n")
    if stray:
        notes.append("%s: some lines are not in the source format and were left out." % name)
    if twice:
        notes.append("%s: %d items repeat an id and were left out." % (name, twice))
    return items, notes


class Failed(Exception):
    """The command of a source did not work."""


def read_source(root, index, source, values, bash):
    name = card.clean(str(source.get("name") or "source"), 60)
    command = source.get("review") or source.get("read")
    if not isinstance(command, str) or not command.strip():
        return [], ["%s: no `review` or `read` command." % name]
    for placeholder, value in values.items():
        command = command.replace(placeholder, value)
    code, out, err = card.run_capped([bash, "-c", command], root, SOURCE_SECONDS)
    if code != 0:
        reason = next((r.strip() for r in err.splitlines()[::-1] if r.strip()), "")
        raise Failed("%s could not be read: %s" % (name, "timed out." if code is None else
                                                   "exit %d%s" % (code, " (%s)" % card.clean(reason, 160) if reason else ".")))
    if source.get("review"):
        return parse_blocks(out, index, name)
    rows = [r.strip() for r in out.splitlines() if r.strip()]
    return [{"id": "src:%d:%d" % (index, n), "source": name, "state": "unknown", "time": "", "people": "",
             "subject": "", "text": row, "link": ""} for n, row in enumerate(rows)], \
        ["%s does not say what was sent and what is still a draft: it has no `review` command." % name]


def unread(name, count, times):
    """What of a source the review does not know. `times`: of its messages that were read, newest first."""
    many = "message or thread was" if count == 1 else "messages or threads were"
    if not times:
        return "%s: %d %s not read (size limit)." % (name, count, many)
    try:
        day = datetime.strptime(times[-1][:10], "%Y-%m-%d")
    except ValueError:
        return "%s: %d older %s not read (size limit)." % (name, count, many)
    month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[day.month - 1]     # strftime follows the locale
    return "%s: read back to %s %d (size limit). %d older %s not read." % (name, month, day.day, count, many)


def read_sources(root, now):
    """(items, what to warn about, whether every source answered). What the size limit leaves out is no failure."""
    settings = card.config(root)
    sources = [s for s in settings.get("sources") or [] if isinstance(s, dict)]
    if not sources:
        return [], [], True
    values = {"{since}": (now - timedelta(days=SOURCE_DAYS)).strftime("%Y-%m-%d"),
              "{python}": card.shell_python(card.dictionary(settings.get("knowledge")).get("python") or "python3"),
              "{plugin}": card.slashed(Path(__file__).resolve().parent)}
    bash = card.source_bash(root)
    results, failed = [([], [])] * len(sources), []

    def read(index, source):
        try:
            results[index] = read_source(root, index, source, values, bash)
        except Exception as error:
            failed.append(index)
            results[index] = [], [str(error) if isinstance(error, Failed) else
                                  "%s could not be read (%s)." % (source.get("name") or "source", type(error).__name__)]

    threads = [threading.Thread(target=read, args=pair) for pair in enumerate(sources)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    warnings = [w for _, notes in results for w in notes]
    items = sorted((i for found, _ in results for i in found), key=lambda i: i["time"].replace("T", " "), reverse=True)
    kept, used, left = [], 0, {}
    for item in items:
        size = sum(len(item[k]) for k in ("time", "people", "subject", "text", "link"))
        if not left and not kept and size > SOURCE_CHARS:
            item["text"] = item["text"][:SOURCE_CHARS - (size - len(item["text"])) - 10] + " [cut]"
            warnings.append("%s: a very long message was cut." % item["source"])
            size = SOURCE_CHARS
        if left or used + size > SOURCE_CHARS:
            left[item["source"]] = left.get(item["source"], 0) + 1
            continue
        kept.append(item)
        used += size
    warnings += [unread(name, count, [i["time"] for i in kept if i["source"] == name]) for name, count in left.items()]
    return kept, warnings, not failed


def validate(body):
    """What facts-card.v1.schema.json requires, and that every id is unique; [] means valid."""
    if not isinstance(body, dict):
        return ["facts is not an object"]
    errors = []
    keys = {"version", "project", "generated", "tickets_synced", "done", "warnings", "prompts", "apply"} | set(SHAPE)
    if set(body) - {"unread"} != keys:
        errors.append("facts keys differ: " + ", ".join(sorted((set(body) - {"unread"}) ^ keys)))
    unread_ones = body.get("unread", [])
    if not isinstance(unread_ones, list) or not all(name in SECTIONS for name in unread_ones):
        errors.append("unread is not a list of sections")
    if body.get("version") != 1:
        errors.append("facts.version is not 1")
    for name in ("project", "generated", "tickets_synced"):
        if not isinstance(body.get(name), str):
            errors.append(name + " is not text")
    for name in ("done", "warnings"):
        if not isinstance(body.get(name), list) or not all(isinstance(v, str) for v in body[name]):
            errors.append(name + " is not a list of text")
    ids = []
    for name, shape in SHAPE.items():
        rows = body.get(name)
        if not isinstance(rows, list):
            errors.append(name + " is not a list")
            continue
        for i, row in enumerate(rows):
            more = {k: v for k, v in OPTIONAL.get(name, {}).items() if isinstance(row, dict) and k in row}
            if not isinstance(row, dict) or set(row) != set(shape) | set(more):
                errors.append("%s[%d] has the wrong keys" % (name, i))
                continue
            errors += ["%s[%d].%s has the wrong type" % (name, i, k) for k, kind in {**shape, **more}.items()
                       if type(row[k]) is not kind]
            ids.append(row["id"])
            if name == "items" and row["state"] not in STATES:
                errors.append("items[%d].state is unknown" % i)
            if name == "epics" and not all(isinstance(v, str) for v in list(row["next"]) + list(row["threads"])):
                errors.append("epics[%d] holds something other than text" % i)
    if len(ids) != len(set(ids)):
        errors.append("an id is used twice")
    return errors


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", required=True, help="the project's main checkout")
    parser.add_argument("--since", required=True, help="ISO time of the last look")
    args = parser.parse_args(argv)
    if card.parse_iso(args.since) is None:
        parser.error("--since is not an ISO time: " + args.since)
    print(json.dumps(facts(args.root, args.since), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
