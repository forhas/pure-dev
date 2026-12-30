"""Hand the fixes the owner approved to a Claude session, read what became of them, and start work."""
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from cs_tool import card, issues, judge, opener, review, store

SAME_SECONDS = 120
WRITING_SECONDS = 120       # a file that is not there yet may still be being written
_started, _starting = {}, threading.Lock()  # (project, kind, target) -> when its terminal opened


def _folder(project, name):
    """The folder the provider names for fix files. ValueError unless it is a plain folder in the project."""
    parts = name.replace("\\", "/").split("/") if isinstance(name, str) else []
    if not parts or any(p in ("", ".", "..") or ":" in p for p in parts):
        raise ValueError("the project names no usable folder for fixes")
    for n in range(1, len(parts) + 1):
        if os.path.islink(os.path.join(project, *parts[:n])):
            raise ValueError("the project's folder for fixes is a link")
    return Path(project, *parts)


def _prompt(template, **values):
    """The template with its values, or "" if it could not go on a command line."""
    if not isinstance(template, str):
        return ""
    for key, value in values.items():
        template = template.replace("{%s}" % key, str(value))
    return template if card.PROMPT.fullmatch(template) else ""


def apply(project, ids, facts, now):
    """Write the fixes to a file and open one session that applies them. Return (ok, message)."""
    name = "cs-%s.json" % uuid.uuid4().hex[:16]
    prompt = _prompt(facts["apply"].get("prompt"), file=name)
    try:
        folder = _folder(project, facts["apply"].get("dir"))
    except ValueError as error:
        return False, "Nothing was applied: %s." % error
    if not prompt:
        return False, "Nothing was applied: this project offers no command for it."
    chosen, known = [], {}

    def claim(entry):       # under the lock: of two clicks, one gets the fixes
        fixes = {f["id"]: f for f in (entry["review"] or {"fixes": []})["fixes"]}
        for ident in dict.fromkeys(ids):
            busy = entry["applying"].get(ident)
            if ident in fixes and not review._dismissed(entry, ident) and not (busy and now - busy["at"] < review.APPLY_SECONDS):
                chosen.append(fixes[ident])
                entry["applying"][ident] = {"file": "%s/%s" % (facts["apply"]["dir"], name), "at": now}
                entry["failed"].pop(ident, None)
        known.update(entry["known"])

    review.change(project, claim)
    if not chosen:
        return False, "These fixes are already being applied, or are no longer proposed."
    file = folder / name
    try:
        folder.mkdir(parents=True, exist_ok=True)
        store.write_json(file, {"version": 1, "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "fixes": [{"id": f["id"], "kind": f["kind"], "args": f["args"], "reason": f["reason"],
                                           "source": _source(f, known)} for f in chosen], "results": {}})
        ok, message = opener.open_prompt(project, prompt)
    except OSError as error:
        issues.record("fixes:not-written", "failed", "Apply", "a file with the fixes", type(error).__name__, "nothing was applied")
        ok, message = False, "The fixes could not be written (%s)." % type(error).__name__
    if ok:
        return True, "A session opens and applies %d fix%s." % (len(chosen), "" if len(chosen) == 1 else "es")
    file.unlink(missing_ok=True)
    review.change(project, lambda e: [e["applying"].pop(f["id"], None) for f in chosen])
    return False, message + " Nothing was applied."


def _source(fix, known) -> dict:
    row = known.get(fix["args"].get("source")) or next((known[i] for i in fix["evidence"] if i in known), None)
    if not row:
        return {"label": "", "link": ""}
    return {"label": " ".join(filter(None, (row["kind"], row["date"], row["label"]))), "link": row["link"]}


def results(project, now):
    """Take over what the sessions wrote into their files."""
    applying = review.load(project)["applying"]
    for name in {row["file"] for row in applying.values()}:
        mine = [i for i, row in applying.items() if row["file"] == name]
        age = now - max(applying[i]["at"] for i in mine)
        folder, _, leaf = name.rpartition("/")
        found, file = {}, None
        try:
            file = _folder(project, folder) / leaf
            body = json.loads(store._retry(lambda: file.read_text(encoding="utf-8")))
            found = body.get("results") if isinstance(body, dict) else {}
            found = found if isinstance(found, dict) else {}
        except FileNotFoundError:
            if age > WRITING_SECONDS:
                review.change(project, lambda e: _release(e, mine, name))
            continue
        except (OSError, ValueError):
            pass        # half written, or damaged: until the day is over
        done = {i: row for i, row in found.items() if i in mine and isinstance(row, dict)
                and row.get("status") in ("done", "skipped", "failed")}
        over = age > review.APPLY_SECONDS

        def take(entry):
            for ident, row in done.items():
                if row["status"] == "done":
                    entry["review"]["fixes"] = [f for f in entry["review"]["fixes"] if f["id"] != ident]
                else:
                    reason = row.get("reason")
                    entry["failed"][ident] = judge._line(reason, 300) or "It was %s, without a reason." % row["status"]
            _release(entry, mine if over else done, name)

        if done or over:
            review.change(project, take)
        if file and (over or len(done) == len(mine)):       # earlier results were taken over before
            file.unlink(missing_ok=True)


def _release(entry, ids, name):
    for ident in list(ids):
        if entry["applying"].get(ident, {}).get("file") == name:
            del entry["applying"][ident]


def start(project, facts, kind, target):
    """Open a session that starts a ticket, finishes a run or talks the project through.

    Return (ok, message, the command to paste instead)."""
    checker, values, why = judge._Check(facts), {}, ""
    if kind == "start":
        values, why = {"key": target}, "" if checker.fits("start_ticket", "ticket:" + target) else "This ticket cannot start now."
    elif kind == "finish":
        ok = checker.fits("finish_run", "run:" + target)
        values, why = {"pr": checker.by_id["run:" + target].get("pr") if ok else ""}, "" if ok else "There is no run to finish."
    elif kind != "talk":
        why = "There is no such action."
    prompt = "" if why else _prompt(facts["prompts"].get(kind), **values)
    if not prompt:
        return False, why or "This project offers no command for it.", ""
    command, key = opener.prompt_command(project, prompt), (project, kind, target)
    with _starting:
        since = _started.get(key)
        if since is not None and time.monotonic() - since < SAME_SECONDS:
            return False, "It is already opening. Look for its terminal.", command
        _started[key] = time.monotonic()
    ok, message = opener.open_prompt(project, prompt)
    if not ok:
        with _starting:
            _started.pop(key, None)
    return ok, message, command
