#!/usr/bin/env python3
"""The structured result a notion-dev command leaves for its coordinator (schema 1).

Replaces the free-form markdown report: written by script, read only by script, validated
on both sides. One file per host session at `<primary>/.claude/notion-dev/results/<session>.json`,
UTF-8 without BOM and LF, replaced atomically; the reader tolerates a BOM and CRLF a Windows
pipe may add. Standard library only; run with knowledge.python.
"""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from runtime import Invalid, require

SCHEMA = 1
COMMANDS = ("work", "new-info", "ticket", "finalize", "next-task", "run-epic")   # the last four: only in results from before 5.0.0
PHASES = ("build", "review", "record", "all", "none")
LANES = ("product", "internal", "exploration", "runbook", None)
OUTCOMES = ("resolved", "phase-done", "stopped", "blocked", "failed", "none-selected", "epic-complete")
CI = ("green", "red", "pending", "none")
NOTES_MAX = 500
KEYS = ("schema", "session", "command", "phase", "lane", "ticket", "outcome", "pr", "merge_sha", "ci",
        "followups", "facts", "questions", "approvals_needed", "blocked", "closeout", "notes")
CLOSEOUT = ("found", "resolved", "tracked", "blocked")
ITEMS = {
    "followups": {"key": str, "title": str, "blocks_goal": bool},
    "facts": {"text": str, "epic": str, "evidence": str},
    "questions": {"to": str, "text": str},
    "approvals_needed": {"phrase": str, "reason": str},
    "blocked": {"cause": str},
}


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def validate(obj):
    """The problems with `obj` against schema 1; an empty list means valid."""
    if not isinstance(obj, dict):
        return ["result is not a JSON object"]
    problems = ["unknown key: " + str(key) for key in obj if key not in KEYS]
    problems += ["missing key: " + key for key in KEYS if key not in obj]
    if problems:
        return problems
    if not is_int(obj["schema"]) or obj["schema"] != SCHEMA:
        problems.append("schema: must be " + str(SCHEMA))
    for key, allowed in (("command", COMMANDS), ("phase", PHASES), ("outcome", OUTCOMES), ("ci", CI), ("lane", LANES)):
        if obj[key] not in allowed:
            problems.append(key + ": must be one of " + ", ".join(map(str, allowed)))
    if not isinstance(obj["session"], str) or not obj["session"]:
        problems.append("session: must be a non-empty string")
    for key in ("ticket", "merge_sha"):
        if obj[key] is not None and not isinstance(obj[key], str):
            problems.append(key + ": must be a string or null")
    if obj["pr"] is not None and not is_int(obj["pr"]):
        problems.append("pr: must be an integer or null")
    if not isinstance(obj["notes"], str):
        problems.append("notes: must be a string")
    elif len(obj["notes"]) > NOTES_MAX:
        problems.append("notes: " + str(len(obj["notes"])) + " characters, the limit is " + str(NOTES_MAX))
    for name, shape in ITEMS.items():
        items = obj[name]
        if not isinstance(items, list):
            problems.append(name + ": must be a list")
            continue
        for index, item in enumerate(items):
            where = name + "[" + str(index) + "]"
            if not isinstance(item, dict):
                problems.append(where + ": must be an object")
                continue
            problems += [where + ": unknown key " + str(key) for key in item if key not in shape]
            for field, kind in shape.items():
                if field not in item:
                    problems.append(where + ": missing " + field)
                elif not isinstance(item[field], kind):
                    problems.append(where + "." + field + ": must be " + ("true or false" if kind is bool else "a string"))
            if name == "questions" and item.get("to") not in ("owner", "build"):
                problems.append(where + ".to: must be owner or build")
    closeout = obj["closeout"]
    if not isinstance(closeout, dict):
        problems.append("closeout: must be an object")
    else:
        problems += ["closeout: unknown key " + str(key) for key in closeout if key not in CLOSEOUT]
        for key in CLOSEOUT:
            if key not in closeout:
                problems.append("closeout: missing " + key)
            elif not is_int(closeout[key]) or closeout[key] < 0:
                problems.append("closeout." + key + ": must be a count")
    return problems


def safe(value):
    return re.sub(r"[^A-Za-z0-9._-]", "_", value)


def result_path(root, session):
    """The result file for `session` under checkout `root` (the primary)."""
    from workflow import local_dir        # lazy: workflow is the caller's module
    return local_dir(Path(root)) / "results" / (safe(session) + ".json")


def write(project, session, obj):
    """Validate, then atomically write the result into the PRIMARY checkout of `project`."""
    from workflow import primary
    require(session, "NOTION_DEV_SESSION_ID missing; the SessionStart hook publishes it -- pass --session")
    problems = validate(obj)
    require(not problems, "invalid result: " + "; ".join(problems))
    require(obj["session"] == session, "result.session " + repr(obj["session"]) + " is not the session " + repr(session))
    path = result_path(primary(project), session)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    fd, temporary = tempfile.mkstemp(prefix=".result-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(body)
        for attempt in range(5):               # a Windows reader can briefly hold the file
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path


def parse(raw):
    """Bytes or text of a result file -> dict; strips a leading BOM, tolerates CRLF."""
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    return json.loads(text.lstrip(chr(0xFEFF)))   # JSON whitespace includes \r\n


def read(project, session):
    """The session's result as a dict; raises Invalid when it is missing or not JSON."""
    from workflow import primary
    path = result_path(primary(project), session)
    require(path.is_file(), "no result for session " + repr(session))
    try:
        return parse(path.read_bytes())
    except ValueError as error:                # JSONDecodeError and UnicodeDecodeError
        raise Invalid("result is not valid JSON: " + str(error))


def view(project, session):
    """`read` plus `problems`: schema problems and the closeout identity the coordinator relies on."""
    data = read(project, session)
    problems = validate(data)
    if not problems:
        closeout = data["closeout"]
        total = closeout["resolved"] + closeout["tracked"] + closeout["blocked"]
        if closeout["found"] != total:
            problems.append("closeout: found " + str(closeout["found"]) + " but resolved + tracked + blocked = " + str(total))
        if len(data["followups"]) < closeout["tracked"]:
            problems.append("closeout.tracked: " + str(closeout["tracked"]) + " but " + str(len(data["followups"])) + " followup(s)")
        if closeout["blocked"] != len(data["blocked"]):
            problems.append("closeout.blocked: " + str(closeout["blocked"]) + " but " + str(len(data["blocked"])) + " blocked item(s)")
    return dict(data, problems=problems)
