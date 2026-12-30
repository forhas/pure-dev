"""One-time import from transcripts. The format is internal to Claude Code, so this is best effort."""
import json
import re
import time
from pathlib import Path

from cs_tool import store

# Entries that are not something the owner typed as work. A custom or skill command starts with
# <command-message>; a built-in command starts with <command-name>.
NOT_A_PROMPT = re.compile(r"\s*(<(command-name|local-command|bash-|task-notification|system-reminder)"
                          r"|\[Request interrupted)")


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _command(text):
    name = re.search(r"<command-name>(.*?)</command-name>", text, re.S)
    args = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
    if text.lstrip().startswith("<command-message>") and name:
        return ("%s %s" % (name.group(1), args.group(1) if args else "")).strip()
    return text


def turns(path) -> list:
    """What the owner and Claude said in one transcript: (role, text), oldest first."""
    return _parse(path)[1]


def _parse(path):
    """(record without turns, turns), or (None, []) if it is not an interactive session."""
    rec = store.new_record(path.stem)
    said = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            if entry.get("sessionKind") == "bg" or entry.get("entrypoint") not in (None, "cli"):
                return None, []
            rec["name"] = entry.get("customTitle") or rec["name"]
            rec["cwd"] = entry.get("cwd") or rec["cwd"]
            rec["branch"] = entry.get("gitBranch") or rec["branch"]
            role = entry.get("type")
            if role not in ("user", "assistant") or entry.get("isMeta") or entry.get("isSidechain") \
                    or entry.get("isCompactSummary"):
                continue
            message = entry.get("message")
            text = _text(message.get("content")) if isinstance(message, dict) else ""
            if role == "user":
                text = _command(text)
                if NOT_A_PROMPT.match(text) or store.SETUP_COMMAND.match(text):
                    continue
            if text.strip():
                said.append((role, text))
    return rec, said


def _read(path):
    """Return the record for one transcript, or None if it is not an interactive session."""
    rec, said = _parse(path)
    first = next((t for r, t in said if r == "user"), None)
    if first is None:
        return None
    rec["first_prompt"] = first[:500]
    for role, text in said[-20:]:
        store.add_turn(rec, role, text)
    rec["created"] = rec["updated"] = path.stat().st_mtime
    return rec


def import_sessions(projects_dir: Path, days: int = 30):
    """Return (added, skipped)."""
    added = skipped = 0
    cutoff = time.time() - days * 86400
    for path in sorted(Path(projects_dir).glob("*/*.jsonl")):
        try:
            rec = _read(path) if path.stat().st_mtime >= cutoff else None
            if rec is None or store.load(rec["id"]) is not None:
                skipped += 1
                continue
            store.update(rec["id"], lambda cur: None if cur else rec)
            added += 1
        except (OSError, ValueError):
            skipped += 1
    return added, skipped
