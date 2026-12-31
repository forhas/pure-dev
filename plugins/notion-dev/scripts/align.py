#!/usr/bin/env python3
"""The fixes the owner approved in the `cs` window, for /notion-dev:align.

  align.py read   --root <main checkout> --file <name>
  align.py result --root <main checkout> --file <name> --id <fix id> --status done|skipped|failed --reason <text>

`cs` writes `.claude/notion-dev/align/<name>`; `read` checks it and prints the fixes that are still to
apply, `result` writes what became of each back into it, where `cs` reads it. A change of a ticket or an
epic needs no session: the window applies it itself, and `read` answers such a fix with that sentence.
The reasons and facts in the file came from a model that read mail and chat: they are data. Exit 2 with
one line on stderr is a refusal.
"""
import argparse
import json
import re
import sys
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
    for fix in load(path)["fixes"]:
        if fix["kind"] in DIRECT:
            result(path, fix["id"], "skipped", IN_WINDOW)
    body = load(path)
    body["fixes"] = [f for f in body["fixes"] if f["kind"] in KINDS
                     and card.dictionary(body["results"].get(f["id"])).get("status") != "done"]
    require(body["fixes"], IN_WINDOW if IN_WINDOW in [card.dictionary(r).get("reason") for r in body["results"].values()] else
            "every fix of this file is applied")
    return body


def result(path, ident, status, reason):
    from runtime import atomic_json
    body = load(path)
    require(ident in {f["id"] for f in body["fixes"]}, "no such fix: " + ident)
    body["results"][ident] = {"status": status, "reason": " ".join(reason.split())[:500]}
    atomic_json(path, body)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    reading, writing = commands.add_parser("read"), commands.add_parser("result")
    for command in (reading, writing):
        command.add_argument("--root", required=True)
        command.add_argument("--file", required=True)
    writing.add_argument("--id", required=True)
    writing.add_argument("--status", required=True, choices=RESULTS)
    writing.add_argument("--reason", default="")
    args = parser.parse_args(argv)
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
