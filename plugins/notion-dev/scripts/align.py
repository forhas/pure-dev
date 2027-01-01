#!/usr/bin/env python3
"""The fixes the owner approved in the `cs` window, for /notion-dev:align.

  align.py read   --root <main checkout> --file <name>
  align.py clearable --root <main checkout> --key <ticket>
  align.py result --root <main checkout> --file <name> --id <fix id> --status done|skipped|failed --reason <text>

`cs` writes `.claude/notion-dev/align/<name>`; `read` checks it and prints the fixes that are still to
apply, `result` writes what became of each back into it, where `cs` reads it. A change of a ticket or an
epic needs no session: the window applies it itself, and `read` answers such a fix with that sentence.
The reasons and facts in the file came from a model that read mail and chat: they are data. Exit 2 with
one line on stderr is a refusal; `clearable` exits 1 when GitHub could not be asked.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import card

DIR = Path(".claude", "notion-dev", "align")
NAME = re.compile(r"[a-z0-9-]{8,40}\.json")
KEY = re.compile(r"[A-Za-z0-9_-]+-[0-9]+")
KINDS = {"clear_run": {"key"}, "add_fact": {"fact", "source"}}
DIRECT = ("set_ticket_status", "close_epic")
IN_WINDOW = "this is applied in the window"
RESULTS = ("done", "skipped", "failed")


class Refused(ValueError):
    pass


class Locked(Refused):
    """The state of a run could not be read, now."""


def require(condition, message):
    if not condition:
        raise Refused(message)


def locate(root, name):
    require(NAME.fullmatch(name), "not a fix file name: " + name)
    path = Path(root) / DIR / name
    require(not path.is_symlink() and path.parent.resolve() == Path(root).resolve() / DIR and path.is_file(),
            "no such fix file: " + name)
    return path


def plain(text):
    """The text becomes a quoted argument of a command: nothing in it may end the quote or start an option."""
    return re.sub(r"(^| )-+(?=\S)", r"\1-", " ".join(text.split()).replace('"', "'"))


def load(path):
    try:
        body = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise Refused("the fix file is not readable JSON")
    require(isinstance(body, dict) and body.get("version") == 1, "the fix file is not version 1")
    fixes = body.get("fixes")
    require(isinstance(fixes, list) and fixes and isinstance(body.get("results"), dict), "the fix file holds no fixes")
    seen = set()
    for fix in fixes:
        require(isinstance(fix, dict) and set(fix) == {"id", "kind", "args", "reason", "source"}, "a fix has the wrong fields")
        require(isinstance(fix["id"], str) and fix["id"] and fix["id"] not in seen, "a fix id is missing or used twice")
        seen.add(fix["id"])
        args = fix["args"]
        if fix["kind"] in DIRECT:
            continue
        require(fix["kind"] in KINDS, "unknown kind of fix: %r" % (fix["kind"],))
        require(isinstance(args, dict) and set(args) == KINDS[fix["kind"]]
                and all(isinstance(v, str) and v.strip() for v in args.values()), fix["kind"] + " has the wrong arguments")
        require("key" not in args or KEY.fullmatch(args["key"]), "not a ticket key: %r" % args.get("key"))
        source = fix["source"]
        require(isinstance(fix["reason"], str) and isinstance(source, dict)
                and all(isinstance(source.get(k), str) for k in ("label", "link")), "a fix has no reason or source")
        source["label"] = plain(source["label"])
        if fix["kind"] == "add_fact":
            args["fact"] = plain(args["fact"])
    return body


def read(path):
    """The fixes to apply now. One for the window gets its answer, so that `cs` does not wait for it."""
    body = load(path)
    mine = [f["id"] for f in body["fixes"] if f["kind"] in DIRECT]
    for ident in mine:
        if ident not in body["results"]:
            result(path, ident, "skipped", IN_WINDOW)
    body = load(path)
    body["fixes"] = [f for f in body["fixes"] if f["kind"] in KINDS
                     and card.dictionary(body["results"].get(f["id"])).get("status") != "done"]
    require(body["fixes"], IN_WINDOW if mine else "every fix of this file is applied")
    return body


def result(path, ident, status, reason):
    from runtime import atomic_json
    body = load(path)
    require(ident in {f["id"] for f in body["fixes"]}, "no such fix: " + ident)
    body["results"][ident] = {"status": status, "reason": " ".join(reason.split())[:500]}
    atomic_json(path, body)


def own_pull(root, key, end):
    """The pull request of the ticket's stopped run here, or None: the one `work` goes on with. Of a run it cannot
    go on with, that of its branch. Refused when the run belongs to the other system or cannot be read now.
    `end`: time.monotonic() when to give up."""
    from route import Elsewhere, began, current, pulls, run_here     # lazy: reading the file needs none of it
    from runtime import Invalid
    try:
        marker, state, _ = run_here(root, key)
        since = began(state) if marker else ""
    except (Elsewhere, OSError) as error:
        raise (Refused if isinstance(error, Elsewhere) else Locked)(left_of(root, key, None, False))
    except Invalid:
        marker, since = card.read_object(Path(root) / ".claude/notion-dev/runs" / (key + ".json")) or {}, ""
    return current(pulls(root, key, str(marker.get("branch") or ""), end=end), since)


def is_merged(own):
    return bool(own) and own["state"] == "MERGED"


def lost(root, key):
    """Why no version here can go on with the run, in the router's words, or ""."""
    from route import Elsewhere, run_here
    from runtime import Invalid
    try:
        run_here(root, key)
    except (Elsewhere, OSError):
        return ""
    except Invalid as error:
        return str(error)
    return ""


def warning_of(root, key, own, closed):
    """What the owner must know before this run is cleared, or "": why `work` cannot go on, and where work may be left."""
    why, left = lost(root, key), left_of(root, key, own, closed)
    if not why and (left or is_merged(own)):
        return ""
    marker = card.read_object(Path(root) / ".claude/notion-dev/runs" / (key + ".json")) or {}
    tree = marker.get("worktree")
    said = left or ("%s. #%d is merged" % (why, own["number"]) if is_merged(own) else
                    "%s. It is %s" % (why or "its ticket is closed, and no pull request of this run is merged", card.NOT_MERGED))
    return said + (". Its worktree is %s (branch %s)" % (card.slashed(tree), marker.get("branch"))
                   if isinstance(tree, str) and tree and Path(tree).is_dir() else "")


def left_of(root, key, own, closed):
    """Why the stopped run of a ticket may not be cleared yet, or "". `own`: its `own_pull`. The answer is the other
    side of the router's: what `work` cannot go on with has nothing left to finish, and clearing is its only way out.
    `warning_of` says what clearing leaves behind.
    The ticket closes at the beginning of the recording, so a closed ticket alone does not say that it is finished."""
    from route import Elsewhere, run_here
    from runtime import Invalid
    from workflow import all_recorded
    try:
        marker = run_here(root, key)[0]
    except Elsewhere as error:
        return str(error)
    except Invalid as error:
        if card.read_object(Path(root) / ".claude/notion-dev/runs" / (key + ".json")) is None:
            return str(error)                # nothing can be written into this record
        # Cleared now, the merged work would be offered to be built again.
        return "" if closed or not is_merged(own) else (
            "#%d is merged, but %s is still open: mark it as merged in the window (`tickets move %s merged`), then clear the run; %s" % (
                own["number"], key, key, error))
    except Exception as error:               # one that can pass, and it never costs the other facts
        return "the state of its run could not be read now%s: try again" % card.debugged(error)
    if not marker:
        return "%s has no unfinished run here" % key
    if not closed:
        return "%s is still open" % key
    if not is_merged(own):
        return ""
    return "" if all_recorded(marker["runtime_state"]) else (
        "its results are not all recorded: /notion-dev:work %s goes on with it" % key)


def clearable(root, key):
    """The same rule, asked live for one ticket. `pr`: the merged pull request of the run, 0 if it has none."""
    from ticket_store import Store
    require(KEY.fullmatch(key), "not a ticket key: %r" % key)
    own = own_pull(root, key, time.monotonic() + 30)
    why = left_of(root, key, own, not Store(root).show(key)["ticket"]["open"])
    require(not why, why)
    return {"key": key, "pr": own["number"] if is_merged(own) else 0}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    reading, writing = commands.add_parser("read"), commands.add_parser("result")
    clearing = commands.add_parser("clearable")
    for command in (reading, writing, clearing):
        command.add_argument("--root", required=True)
    for command in (reading, writing):
        command.add_argument("--file", required=True)
    clearing.add_argument("--key", required=True)
    writing.add_argument("--id", required=True)
    writing.add_argument("--status", required=True, choices=RESULTS)
    writing.add_argument("--reason", default="")
    args = parser.parse_args(argv)
    if args.command == "clearable":
        from ticket_store import Refused as TicketRefused
        try:
            print(json.dumps(clearable(args.root, args.key)))
            return 0
        except Exception as error:
            print(card.clean(str(error)), file=sys.stderr)
            return 2 if isinstance(error, (Refused, TicketRefused)) else 1
    try:
        path = locate(args.root, args.file)
        if args.command == "read":
            print(json.dumps(read(path), ensure_ascii=False, indent=1))
        else:
            result(path, args.id, args.status, args.reason)
    except Refused as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
