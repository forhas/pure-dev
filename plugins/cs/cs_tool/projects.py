"""Which project a folder belongs to, and since when the owner has not looked at each project."""
import json
import os
import subprocess
import time
from datetime import datetime, timezone

from cs_tool import store

NEW_VISIT_SECONDS = 2 * 3600
FIRST_VISIT_SECONDS = 7 * 86400
_cache = {}  # folder -> main checkout


def main_checkout(folder) -> str:
    """The main checkout of the repository that holds folder, or "" (no folder, or no repository)."""
    if not folder or not os.path.isdir(folder):
        return ""
    if folder not in _cache:
        try:
            p = subprocess.run(["git", "-C", folder, "worktree", "list", "--porcelain"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=3,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return ""  # not remembered: git may answer next time
        first = p.stdout.split("\n\n")[0].splitlines() if p.returncode == 0 else []
        found = first and first[0].startswith("worktree ") and "bare" not in first
        # realpath: one spelling per folder, also for the drive letter and case on Windows
        _cache[folder] = os.path.realpath(first[0][len("worktree "):]) if found else ""
    return _cache[folder]


def of(rec) -> str:
    """A record's project: a note names it; a session's folder, or its repository if the folder is gone."""
    if rec["kind"] == "note":
        return rec["project"]
    folder = rec["cwd"] if rec["cwd"] and os.path.isdir(rec["cwd"]) else rec["repo_root"]
    return main_checkout(folder)


def name(project) -> str:
    return os.path.basename(project.rstrip("/\\")) or project


def known() -> list:
    """Every project that any record belongs to."""
    return sorted({of(r) for r in store.all_records()[0]} - {""})


def _iso(seconds) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _render(project, now, seen):
    now = time.time() if now is None else now
    store.home().mkdir(parents=True, exist_ok=True)
    path = store.home() / "projects.json"
    key = os.path.normcase(project)
    with store._lock(path.with_suffix(".lock")):
        try:
            data = json.loads(store._retry(lambda: path.read_text(encoding="utf-8")))
            data = data if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError):
            data = {}
        entry = data.get(key)
        if not (isinstance(entry, dict) and all(isinstance(entry.get(k), (int, float))
                                                for k in ("visit_start", "since", "last_render"))):
            entry = {"visit_start": now, "since": now - FIRST_VISIT_SECONDS}
        elif seen or now - entry["last_render"] > NEW_VISIT_SECONDS:
            entry = {"visit_start": now, "since": entry["visit_start"]}
        entry["last_render"] = now
        data[key] = entry
        store.write_json(path, data)
    return _iso(entry["since"])


def visit(project, now=None) -> str:
    """The card of project is shown now. Return the time (ISO) of the last look."""
    return _render(project, now, False)


def mark_seen(project, now=None) -> str:
    return _render(project, now, True)
