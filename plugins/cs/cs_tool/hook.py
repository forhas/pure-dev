"""Turns UserPromptSubmit and Stop hook input into record updates."""
import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

from cs_tool import issues, store

INJECTED = re.compile(r"\s*<(task-notification|system-reminder)\b")
# /cs:report <what went wrong>: recorded for feedback-harvest, never sent to Claude.
REPORT = re.compile(r"/cs:report(?:\s+(.*))?", re.S)
# /done or the namespaced /cs:done, with or without arguments.
DONE = re.compile(r"/(cs:)?done(\s.*)?", re.S)
DONE_REPLY = json.dumps({"decision": "block", "reason": "cs: topic closed."})


def handle(payload: dict, env: dict) -> str:
    """Return the text the hook must print. Empty on a normal turn."""
    if env.get("CLAUDE_CODE_SESSION_ATTENDED") == "0" or env.get("CS_INTERNAL") == "1":
        return ""
    event, sid = payload.get("hook_event_name"), payload.get("session_id")
    if not sid or not re.fullmatch(r"[\w-]+", sid):
        return ""
    if event == "UserPromptSubmit":
        return _prompt(sid, payload)
    if event == "Stop":
        _stop(sid, payload)
    return ""


def _prompt(sid, payload):
    text = payload.get("prompt") or ""
    if INJECTED.match(text) or store.SETUP_COMMAND.match(text):
        return ""
    report = REPORT.fullmatch(text.strip())
    if report:
        if not (report[1] or "").strip():
            reason = "cs: say what went wrong: /cs:report <text>"
        elif issues.report(report[1]):
            reason = "cs: recorded in %s" % issues.path()
        else:
            reason = "cs: could not write %s" % issues.path()
        return json.dumps({"decision": "block", "reason": reason})
    if DONE.fullmatch(text.strip()):
        def close(rec):
            if rec:
                rec["state"] = "done"
            return rec

        store.update(sid, close)
        return DONE_REPLY
    facts = _facts(payload)
    carried = []

    def add(rec):
        rec = rec or store.new_record(sid)
        rec.update(facts)
        carried[:], rec["carry"] = rec["carry"], []
        rec["state"] = "open"
        rec["first_prompt"] = rec["first_prompt"] or text[:500]
        store.add_turn(rec, "user", text)
        return rec

    store.update(sid, add)
    return _carry(carried)


def _carry(entries) -> str:
    """The details of sessions the owner closed in favour of this one, for this prompt only."""
    parts = ['The developer closed the session "%s" and goes on here. It knew:\n%s' % (
        e["title"], "\n".join("- " + f for f in e["facts"])) for e in entries if e.get("facts")]
    return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext":
                                              "\n\n".join(parts)}}) if parts else ""


def _stop(sid, payload):
    text = payload.get("last_assistant_message") or ""
    if not text or store.load(sid) is None:
        return
    facts = _facts(payload)

    def add(rec):
        if rec:
            rec.update(facts)
            store.add_turn(rec, "assistant", text)
        return rec

    store.update(sid, add)


def _facts(payload):
    """Record fields that can be refreshed from this event. Unknown values are left out."""
    facts = {}
    cwd = payload.get("cwd")
    if cwd:
        facts.update(place(cwd), cwd=cwd)
    title = _custom_title(payload.get("transcript_path"))
    if title:
        facts["name"] = title
    return facts


def place(cwd):
    facts = {}
    branch = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if branch:
        facts["branch"] = branch
    if common:
        facts["repo_root"] = str(Path(common).parent)
    return facts


def _git(cwd, *args):
    try:
        p = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True,
                           encoding="utf-8", timeout=3,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout.strip() if p.returncode == 0 else ""


def _custom_title(transcript):
    """Best effort: the transcript format is internal to Claude Code."""
    title = ""
    try:
        with open(transcript, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"customTitle"' in line:
                    try:
                        title = str(json.loads(line).get("customTitle") or title)
                    except (ValueError, AttributeError):
                        pass
    except (OSError, TypeError):
        pass
    return title


def main() -> int:
    """Never fail a session: log and exit 0."""
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        out = handle(payload, dict(os.environ))
        if out:
            sys.stdout.write(out)
    except Exception as e:
        issues.crash("hook", e, "this turn was not recorded in the topic list")
        try:
            store.home().mkdir(parents=True, exist_ok=True)
            with open(store.home() / "errors.log", "a", encoding="utf-8") as log:
                log.write("%s %s\n" % (time.strftime("%F %T"), traceback.format_exc()))
        except OSError:
            pass
    return 0
