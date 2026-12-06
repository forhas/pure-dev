"""The merge turn: one merge at a time per primary checkout (spec §5.5, parallel).

review-and-merge takes the turn before it rebases onto the latest base, re-verifies and merges,
and releases it on every exit after the take, so two tickets running in parallel never merge
past each other's rebase. A `mkdir` lock at `<primary>/.claude/notion-dev/locks/merge-turn/` with
`owner.json` (`session`, `ticket`, `since`), with the stale rule of `knowledge.py lock`: a turn
whose owner was written over 60 minutes ago (an unreadable owner ages by the directory's mtime)
is broken by rename-then-verify, never by read-then-delete. Waiting for a held turn happens
inside `take`, never as model polling.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import time

from runtime import Invalid, require

STALE_SECONDS = 60 * 60     # = knowledge.py LOCK_STALE_SECONDS
POLL_SECONDS = 15           # = knowledge.py LOCK_POLL_SECONDS
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
MAX_WAIT = 540              # one call stays inside the Bash tool's 600 s limit


def lock_dir(project):
    from workflow import local_dir, primary
    locks = local_dir(primary(project)) / "locks"
    locks.mkdir(exist_ok=True)
    return locks / "merge-turn"


def read_owner(directory):
    try:
        value = json.loads((Path(directory) / "owner.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def age_seconds(owner, directory):
    """Seconds since the owner was written; without a readable `since`, since the directory changed.

    A missing owner is either still being written (a fresh directory: wait) or a crash's orphan
    (an old one: stale after 60 minutes), exactly as `knowledge.py lock` tells them apart.
    """
    try:
        since = datetime.strptime(str(owner.get("since", "")), TIME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            return time.time() - os.stat(str(directory)).st_mtime
        except OSError:
            return 0
    return (datetime.now(timezone.utc) - since).total_seconds()


def parked(directory, why):
    return directory.with_name(directory.name + "." + why + "-" + str(os.getpid()) + "-" + str(time.time_ns()))


def write_owner(directory, session, ticket, name="owner.json"):
    owner = {"session": session, "ticket": ticket, "since": datetime.now(timezone.utc).strftime(TIME_FORMAT)}
    with (directory / name).open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(owner, stream)
    return owner


def break_stale(directory):
    """Retire a stale turn; the owner it broke, or None. Rename first: only one breaker wins."""
    target = parked(directory, "stale")
    try:
        os.rename(str(directory), str(target))
    except OSError:
        return None
    moved = read_owner(target)
    if age_seconds(moved, target) > STALE_SECONDS:
        shutil.rmtree(str(target), ignore_errors=True)
        return moved or {"session": None}
    try:
        os.rename(str(target), str(directory))      # a live turn after all: put it back
    except OSError:
        shutil.rmtree(str(target), ignore_errors=True)   # a third process took it meanwhile (knowledge.py's residual race)
    return None


def take(project, session, ticket, seconds=0, poll=POLL_SECONDS):
    """Hold the turn: `{"held": true, "owner"}` once it is this session's (re-entrant), else after
    `seconds` of waiting `{"held": false, "owner"}` naming who holds it."""
    require(session, "NOTION_DEV_SESSION_ID missing; the SessionStart hook publishes it")
    require(ticket, "the merge turn names the ticket it merges")
    directory = lock_dir(project)
    deadline = time.monotonic() + seconds
    broke = None
    while True:
        try:
            directory.mkdir()
        except FileExistsError:
            pass
        else:
            try:
                owner = write_owner(directory, session, ticket)
            except OSError:
                continue                    # removed under us by a racing breaker: try again
            return {"held": True, "owner": owner, "broke": broke}
        owner = read_owner(directory)
        if owner.get("session") == session:
            return {"held": True, "owner": owner, "broke": broke}
        if owner.get("ticket") == ticket and age_seconds(owner, directory) <= STALE_SECONDS:
            # An earlier session of this same ticket stopped inside its turn: phases of one ticket
            # never run at once (run ownership), so its successor adopts the turn rather than
            # waiting an hour for it to go stale. Replace, never rewrite in place.
            fresh = directory / ("owner." + str(os.getpid()) + ".tmp")
            try:
                write_owner(fresh.parent, session, ticket, fresh.name)
                os.replace(str(fresh), str(directory / "owner.json"))
                return {"held": True, "owner": read_owner(directory), "broke": broke, "adopted": owner}
            except OSError:
                pass                        # moved away under us: wait, then take it from the top
        if age_seconds(owner, directory) > STALE_SECONDS:
            gone = break_stale(directory)
            if gone is not None:
                broke = gone
                continue
        left = deadline - time.monotonic()
        if left <= 0:
            return {"held": False, "owner": owner or None}
        time.sleep(min(poll, left))


def release(project, session):
    """Give the turn back. Idempotent for its owner (a free turn: `released: false`); a turn
    another session holds is refused, never removed."""
    require(session, "NOTION_DEV_SESSION_ID missing; the SessionStart hook publishes it")
    directory = lock_dir(project)
    if not directory.is_dir():
        return {"released": False, "owner": None}
    owner = read_owner(directory)
    refuse = lambda holder: Invalid("the merge turn is held by session " + str(holder.get("session")) + " (" +
                                    str(holder.get("ticket")) + ", since " + str(holder.get("since")) +
                                    "), not " + session + "; only its owner releases it")
    if owner.get("session") != session:
        raise refuse(owner)
    target = parked(directory, "release")
    for attempt in (1, 2):
        try:
            os.rename(str(directory), str(target))
            break
        except FileNotFoundError:
            return {"released": False, "owner": None}      # broken as stale meanwhile: never move a successor
        except PermissionError:
            # Windows: a transient handle inside the directory. Retry once, if it is still ours.
            time.sleep(0.5)
            if attempt == 2 or read_owner(directory).get("session") != session:
                raise Invalid("could not release the merge turn at " + str(directory) + "; run release again")
    moved = read_owner(target)
    if moved.get("session") != session:
        try:
            os.rename(str(target), str(directory))
        except OSError:
            pass                            # a successor exists; the parked copy is inert
        raise refuse(moved)
    shutil.rmtree(str(target), ignore_errors=True)
    return {"released": True, "owner": moved}


def status(project):
    directory = lock_dir(project)
    if not directory.is_dir():
        return {"owner": None, "stale": False}
    owner = read_owner(directory)
    return {"owner": owner or {}, "stale": age_seconds(owner, directory) > STALE_SECONDS}
