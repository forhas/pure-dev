"""The one view of a topic that the terminal list and the window share."""
import json
import os
import re
import shutil
import subprocess
import textwrap
from datetime import date

from cs_tool import opener, projects, store

GROUPS = (("you", "Needs you"), ("other", "Waiting for someone else"), ("none", "Nothing left to do"))


def _agents():
    return subprocess.run([shutil.which("claude") or "claude", "agents", "--json"], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=8,
                          creationflags=opener.NO_WINDOW, check=True).stdout


def runtime(run=_agents):
    """Session id -> state, pid and name of sessions that run now. None if that is unknown."""
    try:
        return {a["sessionId"]: {"state": "running" if a.get("status") == "busy" else "open",
                                 "pid": a.get("pid"), "name": a.get("name") or ""}
                for a in json.loads(run()) if a.get("sessionId")}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        return None


def _parts(path):
    return [p for p in re.split(r"[\\/]+", path or "") if p]


def _place(rec):
    """(project, worktree). Recorded paths may belong to a folder that no longer exists."""
    cwd, root = _parts(rec["cwd"]), _parts(rec["repo_root"])
    if not root:
        return (cwd[-1] if cwd else ""), ""
    project = root[-1]
    same = [os.path.normcase(p) for p in cwd[:len(root)]] == [os.path.normcase(p) for p in root]
    if same or not cwd:
        return project, ""
    name = cwd[-1]
    return project, name[len(project) + 1:] if name.startswith(project + "-") else name


def view(rec, states, today=None) -> dict:
    first = next((s for s in rec["first_prompt"].splitlines() if s.strip() and not s.startswith("<")), "")
    group = rec["manual_status"] or rec["status"] or "you"
    if rec["kind"] == "note" or (rec["manual_next"] and not rec["manual_status"] and group == "none"):
        group = "you"
    person = (rec["manual_person"] if rec["manual_status"] else rec["person"]) or "someone"
    due, due_mark = rec["due"], ""
    if rec["kind"] == "note" and due:
        now = (today or date.today()).isoformat()
        if due > now:
            group, person, due_mark = "other", "", "due " + due
        else:
            due_mark = "due today" if due == now else "overdue since " + due
    project, worktree = _place(rec)
    main = projects.of(rec)
    project = projects.name(main) if main else project
    action = " ".join((rec["manual_next"] or rec["action"] or rec["next_step"]).split())
    context = rec["context"]
    if rec["kind"] == "note":
        context = " ".join(rec["first_prompt"].split())
    elif not rec["status"] and rec["waiting_on"] not in ("", "you", "nothing"):
        context = "Waiting on: %s" % rec["waiting_on"]  # first version, not converted yet
    live = (states or {}).get(rec["id"])
    return {
        "id": rec["id"], "kind": rec["kind"], "closed": rec["state"] == "done",
        "title": rec["name"] or rec["topic"] or textwrap.shorten(first, 70, placeholder="...") or rec["id"][:8],
        "project": project, "project_path": main, "worktree": worktree, "group": group,
        "due": due, "due_mark": due_mark,
        "person": person if group == "other" else "",
        "action": action, "short": textwrap.shorten(action, 160, placeholder="..."),
        "later": rec["later"], "context": context, "refs": rec["refs"],
        "folder": rec["cwd"], "updated": rec["updated"],
        "runtime": live["state"] if live else ("unknown" if states is None else "stopped"),
        "manual_action": bool(rec["manual_next"]), "manual_status": bool(rec["manual_status"]),
        "carry": [{"title": c.get("title", ""), "facts": c.get("facts", [])} for c in rec["carry"]],
        "command": opener.manual_command(rec),
    }


def snapshot(states, closed=False):
    """Views, newest first, and warnings about damaged records."""
    records, damaged = store.all_records()
    records = [r for r in records if closed or r["state"] == "open"]
    records.sort(key=lambda r: r["updated"], reverse=True)
    return [view(r, states) for r in records], ["damaged record skipped: %s" % p for p in damaged]
