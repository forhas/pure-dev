#!/usr/bin/env python3
"""The facts the `cs` window's review is made from (facts JSON v1).

  facts_card.py --root <main checkout> --since <ISO time of the last look>

Tickets, epics, unfinished runs, pull requests and what the project's sources say, each with an id
the review can cite. Read-only; the network is used only by `git fetch`, `gh` and the configured
source commands. Whatever cannot be read becomes one entry in `warnings`, never a failure. Shape:
schema/facts-card.v1.schema.json, checked by `validate`. Standard library only, UTF-8, LF.
"""
import argparse
from datetime import datetime, timezone
import json
import re
import sys
import threading
import time
from pathlib import Path

import card

GH_SECONDS = 20
PR_FIELDS = "number,title,state,isDraft,headRefName,url"
STATES = ("sent", "received", "draft", "unknown")
KINDS = ("set_ticket_status", "close_epic", "clear_run", "add_fact")
IN_PROGRESS = re.compile(r"\[?([A-Z][A-Z0-9]{1,9}-\d+)\]?")
PROMPTS = {"start": "/notion-dev:ticket {key}", "finish": "/notion-dev:finalize {pr}", "talk": "/notion-dev:status"}
APPLY = {"prompt": "/notion-dev:align {file}", "dir": ".claude/notion-dev/align", "kinds": list(KINDS)}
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


def logical(rows, heading):
    """The rows under a `## ` heading, each hard-wrapped entry joined into one."""
    start = next((i for i, r in enumerate(rows) if r.rstrip() == heading), None)
    found = []
    for row in rows[start + 1:] if start is not None else []:
        if row.startswith("## "):
            break
        if row[:1] in (" ", "\t") and found and row.strip():
            found[-1] += " " + row.strip()
        elif row.strip():
            found.append(row.strip())
    return found


def read_epics(root, listed, resolved, warnings):
    """(epics, {ticket: why it is blocked}, {tickets in progress}) from the briefs, then the list."""
    epics, blocked, claimed = [], {}, set()
    for path in card.brief_paths(root):
        try:
            rows = card.brief_rows(path)
        except (OSError, ValueError) as error:
            warnings.append("The brief %s could not be read (%s)." % (path.name, type(error).__name__))
            continue
        key = card.epic_key(path)
        title = next((r[2:].strip() for r in rows if r.startswith("# ")), key).replace("[%s]" % key, "").strip()
        ok, date, _ = card.git(["log", "-1", "--format=%cs", "--", path.relative_to(root).as_posix()], root,
                               timeout=card.GIT_FAST)
        is_open = not card.closed_brief(rows)
        nexts = logical(rows, "## Next")
        epics.append({"id": "epic:" + key, "key": key, "title": title, "open": is_open,
                      "brief_date": date if ok else "", "next": nexts if is_open else [],
                      "threads": logical(rows, "## Open threads") if is_open else []})
        for row in nexts if is_open else []:
            if row.startswith("Blocked: "):
                for ticket in card.KEY_IN_TEXT.findall(row.split("(")[0]):
                    blocked[ticket] = "blocked in the plan of " + key
            elif row.startswith("In progress: "):
                found = IN_PROGRESS.match(row[len("In progress: "):])
                claimed.update([found.group(1)] if found else [])
    known = {e["key"] for e in epics}
    for key, ticket in listed.items():
        if ticket.get("isEpic") and key not in known:
            epics.append({"id": "epic:" + key, "key": key, "title": str(ticket.get("title") or ""),
                          "open": ticket.get("status") not in resolved, "brief_date": "", "next": [], "threads": []})
    return sorted(epics, key=lambda e: card.natural(e["key"])), blocked, claimed


def pull_requests(root, items):
    """(open PRs, {run key: its PR}); raises when `gh` cannot answer."""
    from workflow import gh_values           # lazy: only this section needs it
    end = time.monotonic() + GH_SECONDS

    def ask(*args):
        values = gh_values(root, ["pr"] + list(args) + ["--json", PR_FIELDS], end)
        return values[0] if values else []

    prs = [{"id": "pr:%d" % p["number"], "number": p["number"], "title": str(p.get("title") or ""),
            "state": str(p.get("state") or ""), "draft": bool(p.get("isDraft")),
            "branch": str(p.get("headRefName") or ""), "url": str(p.get("url") or "")}
           for p in ask("list", "--state", "open", "--limit", "50")]
    of_run = {}
    for item in items:
        if item["kind"] != "ticket-run" or not item.get("resume"):
            continue
        marker = card.read_object(Path(root) / ".claude/notion-dev/runs" / (item["ticket"] + ".json")) or {}
        branch = marker.get("branch")
        if isinstance(branch, str) and branch:
            found = ask("list", "--state", "all", "--head", branch, "--limit", "1")
            if found:
                of_run[item["ticket"]] = found[0]
    return prs, of_run


def run_rows(items, of_run, resolved_keys):
    rows = []
    for item in items:
        key = item.get("ticket") or item.get("epic")
        pr = of_run.get(key) or {}
        merged = pr.get("state") == "MERGED"
        rows.append({"id": "run:" + key, "key": key, "kind": item["kind"], "state": str(item.get("state") or ""),
                     "phase": str(item.get("phase") or ""), "age_days": item.get("age_days") or 0,
                     "live": item["kind"] != "leftover-worktree" and not item.get("resume"),
                     "pr": pr.get("number") or 0, "pr_merged": merged,
                     "clearable": item["kind"] == "ticket-run" and merged and key in resolved_keys})
    return list({r["id"]: r for r in reversed(rows)}.values())[::-1]      # one row per key, the first kept


def facts(root, since, now=None):
    root = Path(root).resolve()
    now = now or datetime.now(timezone.utc)
    warnings, slow = [], {}
    items = attempt(warnings, "The unfinished runs", [], lambda: card.inflight(root, now)["items"])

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
               background("done", lambda: card.done_since(root, since))]
    synced, listed = attempt(warnings, "The ticket list", None, lambda: card.ticket_list(root)) or ("", {})
    resolved = card.resolved_statuses(root)
    epics, blocked, claimed = read_epics(root, listed, resolved, warnings)
    for item in items:
        if item["kind"] != "leftover-worktree":
            claimed.update([item["ticket"]] if item.get("ticket") else item.get("tickets", []))
    tickets = [{"id": "ticket:" + key, "key": key, "title": str(t.get("title") or ""),
                "status": str(t.get("status") or ""), "resolved": t.get("status") in resolved,
                "epic": str(t.get("epic") or ""), "url": str(t.get("url") or ""), "claimed": key in claimed,
                "blocked": blocked.get(key, "")}
               for key, t in sorted(listed.items(), key=lambda i: card.natural(i[0])) if not t.get("isEpic")]
    for thread in threads:
        thread.join()
    if isinstance(slow["gh"], Exception):
        warnings.append("Pull requests could not be read (gh: %s)." % card.clean(str(slow["gh"]), 160))
        slow["gh"] = ([], {})
    if isinstance(slow["done"], Exception):
        warnings.append("Finished work could not be read (%s)." % type(slow["done"]).__name__)
        slow["done"] = None
    prs, of_run = slow["gh"]
    name = card.dictionary(card.config(root).get("project")).get("name") or root.name
    return {"version": 1, "project": str(name), "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tickets_synced": str(synced or ""), "tickets": tickets, "epics": epics,
            "runs": run_rows(items, of_run, {t["key"] for t in tickets if t["resolved"]}), "prs": prs, "items": [],
            "done": [r["text"] for r in (slow["done"] or {"lines": []})["lines"] if r["tag"] == "fact"],
            "warnings": warnings, "prompts": dict(PROMPTS), "apply": dict(APPLY)}


def attempt(warnings, what, fallback, read):
    try:
        return read()
    except Exception as error:
        warnings.append("%s could not be read (%s)." % (what, type(error).__name__))
        return fallback


def validate(body):
    """What facts-card.v1.schema.json requires, and that every id is unique; [] means valid."""
    if not isinstance(body, dict):
        return ["facts is not an object"]
    errors = []
    keys = {"version", "project", "generated", "tickets_synced", "done", "warnings", "prompts", "apply"} | set(SHAPE)
    if set(body) != keys:
        errors.append("facts keys differ: " + ", ".join(sorted(set(body) ^ keys)))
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
            if not isinstance(row, dict) or set(row) != set(shape):
                errors.append("%s[%d] has the wrong keys" % (name, i))
                continue
            errors += ["%s[%d].%s has the wrong type" % (name, i, k) for k, kind in shape.items()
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
