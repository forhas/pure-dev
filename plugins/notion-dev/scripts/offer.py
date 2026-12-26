"""Offer cards: the code half of `new-info --offer` / `--apply`.

Claude shows the owner a card of the facts it would record; the owner replies. This module is
what decides whether that reply was a plain yes given after the card, so the model's own
reading of the conversation never authorises a write. State lives under the primary checkout's
self-ignored `.claude/notion-dev/offers/<session>/`: one `card-<id>.json` per card and
`last-prompt.json`, whether the session's latest prompt was a plain yes and when (written by a
hook; never the prompt's text). Session folders idle for 14 days are pruned.

Standard library only. Output is UTF-8 and LF on every platform.

  card --input offer.json [--state S --worker W]
                                   validate, bind to the accepted check, store, print the card
  confirm --card C                 the confirmation rules; marks the card confirmed on pass
  apply-begin --card C             the card, only once confirmed
  apply-end --card C --outcome O   applied | waiting | stale | discarded
  discard                          discard every proposed card of the session (confirmed stay)
  pending                          the session's confirmed cards, waiting for a commit
  stale --card C [--branch B]      epics whose brief moved on origin since the card
  verdicts --state S --worker W    the accepted fact-check's verdicts
  guard                            PreToolUse hook: vet a model-started new-info (payload on stdin)
  record-prompt                    UserPromptSubmit hook: record whether it is a plain yes (silent, exit 0)
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from runtime import Invalid, Runtime, atomic_json, read_json, require
from carlos import is_carlos
from workflow import local_dir, primary
import facts as factlib

BUNDLES = ("yes", "bundle-only", "no")
OUTCOMES = ("applied", "waiting", "stale", "discarded")
PLAIN_YES = re.compile(r"^(yes|y|ok|okay|confirm|approve|apply|go ahead|do it)( please)?[.!]?$", re.IGNORECASE)
PROPOSED = ("proposed",)
DIRTY_LINE = "Your checkout has uncommitted changes: I'll record this after you commit."
PRUNE_DAYS = 14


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
    """Keep only whether the prompt was a plain yes, and when: never the owner's text."""
    here = offers_dir(root, session)
    atomic_json(here / "last-prompt.json", {"yes": is_plain_yes(prompt), "at": at})
    prune_offers(root, here.name)


def prune_offers(root, keep):
    """Best effort: remove session folders whose newest file is over PRUNE_DAYS old. Never raises."""
    try:
        cutoff = time.time() - PRUNE_DAYS * 86400
        for folder in (local_dir(Path(root)) / "offers").iterdir():
            try:
                if folder.name == keep or not folder.is_dir():
                    continue
                stamps = [entry.stat().st_mtime for entry in folder.iterdir()] or [folder.stat().st_mtime]
                if max(stamps) < cutoff:
                    shutil.rmtree(str(folder), ignore_errors=True)
            except OSError:
                continue
    except Exception:
        pass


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


def bind(offer, checks):
    """Hold every pointer-sourced fact to the accepted fact-check's row of the same id, so a card
    can only show the source, verdict and citation the check gave, in the wording it checked (or
    its narrowed wording), and drops none."""
    pointers = {item["id"]: item for item in offer["facts"] if item["source"] != "you"}
    if checks is None:
        require(not pointers, "fact " + ", ".join(pointers) + ": pointer-sourced facts need --state and "
                "--worker, the accepted fact-check they were checked by")
        return
    rows = {row.get("id"): row for row in checks}
    dropped = [str(fact_id) for fact_id in rows if fact_id not in pointers]
    require(not dropped, "fact " + ", ".join(dropped) + ": checked but not on the card as a pointer-sourced fact")
    for fact_id, item in pointers.items():
        row = rows.get(fact_id)
        require(row is not None, "fact " + fact_id + " is not in the accepted fact-check")
        require(item["source"] == row.get("evidence"),
                "fact " + fact_id + ": the card's source differs from the evidence the check was given")
        for key in ("verdict", "citation"):
            require(item["check"][key] == row.get(key),
                    "fact " + fact_id + ": check." + key + " differs from the accepted fact-check's")
        if row.get("verdict") == "narrowed":
            require(item["fact"] == row.get("narrowed"),
                    "fact " + fact_id + ": a narrowed fact is written in the check's narrowed wording")
        elif row.get("verdict") in ("supported", "unverifiable"):
            require(item["fact"] == row.get("fact"),
                    "fact " + fact_id + ": the card's wording differs from the wording the check was given")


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
        elif item["check"]["verdict"] == "unverifiable":
            lines.append("   source: %s — unverifiable: %s" % (item["source"], item["check"]["citation"]))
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


def make_card(root, session, offer, at, checks=None):
    """`checks` is `verdicts()` of the accepted fact-check, or None when no fact was checked."""
    validate(offer)
    bind(offer, checks)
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
        said, when = last.get("yes"), parse_time(last["at"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False, "no prompt recorded for this session"
    if when <= parse_time(card["created"]):
        return False, "no answer after the card yet"
    if said is not True:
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


def pending(root, session):
    """The session's confirmed cards (yes given, waiting for a commit), oldest first."""
    found = []
    for path in sorted(offers_dir(root, session).glob("card-*.json")):
        try:
            card = read_json(path)
        except (OSError, ValueError):
            continue
        if isinstance(card, dict) and card.get("session") == session and card.get("state") == "confirmed":
            found.append({"card": card.get("id"), "created": card.get("created")})
    return sorted(found, key=lambda entry: str(entry["created"]))


def supersede(root, session):
    """A new card replaces every earlier proposed one; a confirmed card (waiting) stays."""
    return discard(root, session)


def discard(root, session, states=PROPOSED):
    """Discard the session's proposed cards. A confirmed card waiting for a commit stays: the
    owner already said yes to it, and discarding it would ask them twice (spec §3)."""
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
        given = {item["id"]: item for item in checked["facts"]}
    # `fact` and `evidence` are what the checker was given: a card fact keeps both.
    return [dict({key: row.get(key) for key in ("id", "verdict", "source", "narrowed", "citation")},
                 **{key: given.get(row.get("id"), {}).get(key) for key in ("fact", "evidence")}) for row in rows]


def base_branch(root):
    try:
        git = json.loads((Path(root) / ".claude/notion-dev.config.json").read_text(encoding="utf-8")).get("git", {})
    except (OSError, ValueError, AttributeError):
        git = {}
    return git.get("prTargetBranch") or git.get("baseBranch") or "main"


NEW_INFO = ("notion-dev:new-info", "new-info")
OFFER_EXCLUDES = ("--non-interactive", "--route", "--spec-drift", "--apply", "--pr")
CONFIG = ".claude/notion-dev.config.json"


def checkout(cwd):
    """The primary checkout of `cwd`, or None when it is not inside a git repo."""
    try:
        return primary(cwd)
    except Exception:
        return None


def client_root(cwd):
    """The primary checkout only when it is a notion-dev client (has the committed config)."""
    root = checkout(cwd)
    return root if root is not None and (root / CONFIG).is_file() else None


# hooks/stop-guard.sh's staleness rule, and commands/ticket.md's: a marker is touched at every
# phase boundary, so one older than this belongs to an abandoned run, not a live one.
STALE_MINUTES = 120


def blocking_marker(root, session):
    """A fresh marker of a live non-interactive run in this session, or None.

    Only a non-interactive run refuses the card: nobody is there to say yes, and it routes its own
    facts. An interactive run has the owner present, and a stale marker (a run whose PR merged
    without finalize, say) is not a run at all."""
    now = time.time()
    for path in sorted((Path(root) / ".claude/notion-dev/runs").glob("*.json")):
        try:
            marker = json.loads(path.read_text(encoding="utf-8"))
            if (marker.get("state") == "running" and marker.get("claude_session") == session
                    and marker.get("non_interactive") is True
                    and now - path.stat().st_mtime < STALE_MINUTES * 60):
                return path
        except (OSError, ValueError, AttributeError):
            continue
    return None


def guard(payload, env):
    """(block, reason) for a PreToolUse Skill call; only a new-info call can be blocked."""
    tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    if payload.get("tool_name") != "Skill" or tool_input.get("skill") not in NEW_INFO:
        return False, ""
    try:
        return judge(payload, env, tool_input)
    except Exception as error:
        return True, "new-info guard failed (%s: %s); blocked" % (type(error).__name__, error)


def judge(payload, env, tool_input):
    session = payload.get("session_id") or ""
    cwd = payload.get("cwd") or os.getcwd()
    if is_carlos(payload.get("agent_type")):
        return True, "Carlos records a fact by launching new-info (agents/carlos.md §8), never through --offer."
    root = checkout(cwd)
    if env.get("NOTION_DEV_LAUNCHED") == "1" or (root is not None and blocking_marker(root, session)):
        return True, ("This session was launched by the plugin or runs a live non-interactive run, "
                      "so nobody is here to answer a card: record facts through the run's own fact "
                      "routing, or have the owner type /notion-dev:new-info.")
    try:
        tokens = shlex.split(tool_input.get("args") or "")
    except ValueError:
        return True, "could not read the arguments of new-info; quote the fact and pass --offer."
    if "--offer" in tokens:
        bad = [flag for flag in OFFER_EXCLUDES if flag in tokens]
        if bad:
            return True, "--offer cannot be combined with " + ", ".join(bad) + " (references/offer.md)."
        return False, ""
    if "--apply" in tokens:
        if len(tokens) != 2 or tokens[0] != "--apply":
            return True, "--apply takes exactly one card id: --apply <card>."
        client = client_root(cwd)
        if client is None:
            return True, "no " + CONFIG + " in the primary checkout, so there is no offer to apply."
        ok, why = confirm(client, session, tokens[1])
        if ok:
            return False, ""
        return True, why + "; show the card and wait for a plain yes."
    return True, "A model-started new-info passes --offer (references/offer.md)."


def read_payload():
    payload = json.loads(sys.stdin.read())
    require(isinstance(payload, dict), "payload is not an object")
    return payload


def run_guard():
    try:
        payload = read_payload()
    except (ValueError, Invalid):
        return 0  # no readable payload: nothing to vet
    block, reason = guard(payload, os.environ)
    if block:
        print(reason, file=sys.stderr)
        return 2
    return 0


def run_record_prompt():
    """Silent by contract: UserPromptSubmit stdout enters the model's context. Never fails."""
    try:
        payload = read_payload()
        session, prompt = payload.get("session_id"), payload.get("prompt")
        root = client_root(payload.get("cwd") or os.getcwd())
        if root is not None and nonempty(session) and isinstance(prompt, str):
            record_prompt(root, session, prompt, now())
    except Exception:
        pass
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="offer.py")
    parser.add_argument("--session", default=argparse.SUPPRESS)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--session", default=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)
    card = sub.add_parser("card", parents=[common])
    card.add_argument("--input", required=True)
    card.add_argument("--state")
    card.add_argument("--worker")
    for name in ("confirm", "apply-begin", "stale"):
        sub.add_parser(name, parents=[common]).add_argument("--card", required=True)
    sub.choices["stale"].add_argument("--branch")
    end = sub.add_parser("apply-end", parents=[common])
    end.add_argument("--card", required=True)
    end.add_argument("--outcome", required=True, choices=OUTCOMES)
    sub.add_parser("discard", parents=[common])
    sub.add_parser("pending", parents=[common])
    sub.add_parser("guard")
    sub.add_parser("record-prompt")
    check = sub.add_parser("verdicts", parents=[common])
    check.add_argument("--state", required=True)
    check.add_argument("--worker", required=True)
    return parser


def emit(value):
    print(json.dumps(value, ensure_ascii=False))
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "guard":
        return run_guard()
    if args.command == "record-prompt":
        return run_record_prompt()
    if args.command == "verdicts":
        return emit(verdicts(args.state, args.worker))
    session = getattr(args, "session", None) or os.environ.get("NOTION_DEV_SESSION_ID")
    require(session, "no session id: pass --session or set NOTION_DEV_SESSION_ID")
    root = primary(os.getcwd())
    if args.command == "card":
        offer = json.loads(Path(args.input).read_text(encoding="utf-8"))
        require(bool(args.state) == bool(args.worker), "card takes --state and --worker together, or neither")
        checks = verdicts(args.state, args.worker) if args.state else None
        return emit(make_card(root, session, offer, now(), checks))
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
    if args.command == "pending":
        return emit({"pending": pending(root, session)})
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
