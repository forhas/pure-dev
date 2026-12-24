"""Offer cards: the code half of `new-info --offer` / `--apply`.

Claude shows the owner a card of the facts it would record; the owner replies. This module is
what decides whether that reply was a plain yes given after the card, so the model's own
reading of the conversation never authorises a write. State lives under the primary checkout's
self-ignored `.claude/notion-dev/offers/<session>/`: one `card-<id>.json` per card and
`last-prompt.json`, the session's latest prompt (written by a hook, last prompt only).

Standard library only. Output is UTF-8 and LF on every platform.

  card --input offer.json          validate, store, print the card
  confirm --card C                 the confirmation rules; marks the card confirmed on pass
  apply-begin --card C             the card, only once confirmed
  apply-end --card C --outcome O   applied | waiting | stale | discarded
  discard                          discard every pending card of the session
  stale --card C [--branch B]      epics whose brief moved on origin since the card
  verdicts --state S --worker W    the accepted fact-check's verdicts
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from runtime import Invalid, Runtime, atomic_json, read_json, require
from workflow import local_dir, primary
import facts as factlib

BUNDLES = ("yes", "bundle-only", "no")
OUTCOMES = ("applied", "waiting", "stale", "discarded")
PLAIN_YES = re.compile(r"^(yes|y|ok|okay|confirm|approve|apply|go ahead|do it)( please)?[.!]?$", re.IGNORECASE)
PENDING = ("proposed", "confirmed")
DIRTY_LINE = "Your checkout has uncommitted changes: I'll record this after you commit."


def now():
    return datetime.now(timezone.utc).isoformat()


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def offers_dir(root, session):
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", session)
    path = local_dir(Path(root)) / "offers" / safe
    path.mkdir(parents=True, exist_ok=True)
    return path


def record_prompt(root, session, prompt, at):
    atomic_json(offers_dir(root, session) / "last-prompt.json", {"prompt": prompt, "at": at})


def is_plain_yes(text):
    return bool(PLAIN_YES.match(text.strip()))


def digest_of(items):
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode("utf-8")).hexdigest()


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def validate(offer):
    require(isinstance(offer, dict) and isinstance(offer.get("facts"), list) and offer["facts"],
            "offer needs a nonempty facts list")
    seen = set()
    for item in offer["facts"]:
        require(isinstance(item, dict), "each fact must be an object")
        require(nonempty(item.get("id")) and item["id"] not in seen, "fact ids must be nonempty and unique")
        seen.add(item["id"])
        require(nonempty(item.get("fact")) and "\n" not in item["fact"].strip() and "\r" not in item["fact"],
                "fact " + item["id"] + " must be one nonempty line")
        require(nonempty(item.get("source")), "fact " + item["id"] + " needs a source")
        check = item.get("check")
        if item["source"] == "you":
            require(check is None, "fact " + item["id"] + ": source you takes no check")
        else:
            require(isinstance(check, dict) and check.get("verdict") in factlib.VERDICTS
                    and nonempty(check.get("citation")),
                    "fact " + item["id"] + ": a pointer source needs check.verdict and a citation")
        require(item.get("bundle") in BUNDLES, "fact " + item["id"] + ": bundle is yes, bundle-only or no")
        epics = item.get("epics")
        require(isinstance(epics, list), "fact " + item["id"] + " needs an epics list")
        if check is not None and check["verdict"] == "unsupported":
            require(epics == [] and item["bundle"] == "no",
                    "fact " + item["id"] + ": an unsupported fact has no epics and bundle no")
        else:
            require(epics or item["bundle"] != "no",
                    "fact " + item["id"] + ": a recordable fact needs an epic or a bundle, else it records nothing")
        for entry in epics:
            require(isinstance(entry, dict) and isinstance(entry.get("epic"), str)
                    and factlib.EPIC_KEY.match(entry["epic"]), "epic keys look like STO-184")
            require(isinstance(entry.get("blob"), str), "each epic carries the brief's blob id")
            for key in ("brief", "change", "diff"):
                require(nonempty(entry.get(key)), "epic " + entry["epic"] + " needs a nonempty " + key)


def recordable(item):
    return not (item.get("check") and item["check"]["verdict"] == "unsupported")


def render(card):
    items = card["facts"]
    count = sum(1 for item in items if recordable(item))
    lines = ["Record %d fact%s?" % (count, "" if count == 1 else "s")]
    for number, item in enumerate(items, 1):
        if not recordable(item):
            lines.append("%d. not recorded: %s — %s" % (number, item["fact"], item["check"]["citation"]))
            continue
        lines.append("%d. %s" % (number, item["fact"]))
        if item["source"] == "you":
            lines.append("   source: you, this session")
        else:
            lines.append("   source: %s — checked: %s" % (item["source"], item["check"]["verdict"]))
        for entry in item["epics"]:
            lines.append("   %s brief: %s" % (entry["epic"], entry["change"]))
        if item["bundle"] != "no":
            lines.append("   bundle: " + item["bundle"])
    lines.append("Reply yes to record %s, or no and what to change." % ("it" if count == 1 else "them"))
    if card.get("dirty"):
        lines.append(DIRTY_LINE)
    return "\n".join(lines)


def card_path(root, session, card_id):
    require(re.match(r"^[A-Za-z0-9._-]+$", card_id or ""), "invalid card id")
    return offers_dir(root, session) / ("card-" + card_id + ".json")


def make_card(root, session, offer, at):
    validate(offer)
    stamp = parse_time(at).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    card_id = "offer-%s-%s" % (stamp, uuid.uuid4().hex[:4])
    card = {"id": card_id, "session": session, "created": at, "state": "proposed",
            "dirty": bool(offer.get("dirty")), "facts": offer["facts"], "digest": digest_of(offer["facts"])}
    supersede(root, session)
    path = card_path(root, session, card_id)
    atomic_json(path, card)
    return {"card": card_id, "path": str(path), "text": render(card)}


def load(root, session, card_id):
    path = card_path(root, session, card_id)
    require(path.is_file(), "no such card in this session: " + card_id)
    card = read_json(path)
    require(isinstance(card, dict) and card.get("session") == session, "card belongs to another session")
    return path, card


def set_state(path, card, state):
    card["state"] = state
    atomic_json(path, card)


def confirm(root, session, card_id):
    try:
        path, card = load(root, session, card_id)
    except Invalid as error:
        return False, str(error)
    if card.get("digest") != digest_of(card.get("facts")):
        return False, "the card changed after it was shown"
    if card["state"] == "confirmed":
        return True, "already confirmed"
    if card["state"] != "proposed":
        return False, "the card is " + card["state"] + ", not pending"
    try:
        last = read_json(offers_dir(root, session) / "last-prompt.json")
        said, when = last["prompt"], parse_time(last["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return False, "no prompt recorded for this session"
    if when <= parse_time(card["created"]):
        return False, "no answer after the card yet"
    if not is_plain_yes(said):
        return False, "the reply is not a plain yes"
    set_state(path, card, "confirmed")
    return True, "confirmed"


def apply_begin(root, session, card_id):
    path, card = load(root, session, card_id)
    require(card["state"] == "confirmed", "card is " + card["state"] + "; only a confirmed card applies")
    require(card.get("digest") == digest_of(card["facts"]), "the card changed after it was shown")
    return card


def apply_end(root, session, card_id, outcome):
    require(outcome in OUTCOMES, "outcome is one of " + ", ".join(OUTCOMES))
    path, card = load(root, session, card_id)
    require(card["state"] == "confirmed", "card is " + card["state"] + "; only a confirmed card ends an apply")
    if outcome != "waiting":
        set_state(path, card, "applied" if outcome == "applied" else "discarded")
    return card


def supersede(root, session):
    """A new card replaces every earlier proposed one; a confirmed card (waiting) stays."""
    return discard(root, session, states=("proposed",))


def discard(root, session, states=PENDING):
    count = 0
    for path in sorted(offers_dir(root, session).glob("card-*.json")):
        try:
            card = read_json(path)
        except (OSError, ValueError):
            continue
        if isinstance(card, dict) and card.get("session") == session and card.get("state") in states:
            set_state(path, card, "discarded")
            count += 1
    return count


def stale_epics(root, card, branch):
    stale = []
    for item in card["facts"]:
        for entry in item["epics"]:
            if entry["epic"] in stale:
                continue
            done = subprocess.run(["git", "-C", str(root), "rev-parse", "origin/%s:%s" % (branch, entry["brief"])],
                                  capture_output=True, encoding="utf-8")
            current = done.stdout.strip() if done.returncode == 0 else ""
            if current != entry["blob"]:
                stale.append(entry["epic"])
    return stale


def verdicts(state_path, worker):
    rt = Runtime(Path(state_path).resolve())
    with rt.transaction() as data:
        checked = rt.worker(data, worker)
        require(checked["role"] == "fact-check", "verdicts takes a fact-check worker")
        require(checked.get("accepted") and not checked["terminated"],
                "accept the fact-check result first; an unaccepted check verifies nothing")
        rows = checked["result"]["facts"]
    return [{key: row.get(key) for key in ("id", "verdict", "source", "narrowed", "citation")} for row in rows]


def base_branch(root):
    try:
        git = json.loads((Path(root) / ".claude/notion-dev.config.json").read_text(encoding="utf-8")).get("git", {})
    except (OSError, ValueError, AttributeError):
        git = {}
    return git.get("prTargetBranch") or git.get("baseBranch") or "main"


def build_parser():
    parser = argparse.ArgumentParser(prog="offer.py")
    parser.add_argument("--session", default=argparse.SUPPRESS)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--session", default=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("card", parents=[common]).add_argument("--input", required=True)
    for name in ("confirm", "apply-begin", "stale"):
        sub.add_parser(name, parents=[common]).add_argument("--card", required=True)
    sub.choices["stale"].add_argument("--branch")
    end = sub.add_parser("apply-end", parents=[common])
    end.add_argument("--card", required=True)
    end.add_argument("--outcome", required=True, choices=OUTCOMES)
    sub.add_parser("discard", parents=[common])
    check = sub.add_parser("verdicts", parents=[common])
    check.add_argument("--state", required=True)
    check.add_argument("--worker", required=True)
    return parser


def emit(value):
    print(json.dumps(value, ensure_ascii=False))
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "verdicts":
        return emit(verdicts(args.state, args.worker))
    session = getattr(args, "session", None) or os.environ.get("NOTION_DEV_SESSION_ID")
    require(session, "no session id: pass --session or set NOTION_DEV_SESSION_ID")
    root = primary(os.getcwd())
    if args.command == "card":
        offer = json.loads(Path(args.input).read_text(encoding="utf-8"))
        return emit(make_card(root, session, offer, now()))
    if args.command == "confirm":
        ok, why = confirm(root, session, args.card)
        emit({"confirmed": ok, "reason": why})
        return 0 if ok else 1
    if args.command == "apply-begin":
        return emit(apply_begin(root, session, args.card))
    if args.command == "apply-end":
        return emit(apply_end(root, session, args.card, args.outcome))
    if args.command == "discard":
        return emit({"discarded": discard(root, session)})
    _, card = load(root, session, args.card)
    branch = args.branch or base_branch(root)
    return emit({"stale": stale_epics(root, card, branch)})


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        sys.exit(2)
