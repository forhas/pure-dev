"""One JSON record per topic under CS_HOME/sessions, with a lock file per record."""
import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path

STALE_LOCK_SECONDS = 10
MAX_TURN_CHARS = 6000
MAX_TOTAL_CHARS = 16000
# /cs:setup is about cs itself, not a topic: neither the hook nor the import records it.
SETUP_COMMAND = re.compile(r"\s*/cs:setup(\s|$)")


def home() -> Path:
    return Path(os.environ.get("CS_HOME") or Path.home() / ".claude" / "cs")


def config_dir() -> Path:
    """Claude Code's own folder."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _sessions() -> Path:
    d = home() / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_record(sid, kind="session"):
    now = time.time()
    return {"id": sid, "kind": kind, "state": "open", "cwd": "", "repo_root": None, "branch": "",
            "name": "", "first_prompt": "", "turns": [], "seq": 0, "topic": "", "waiting_on": "",
            "next_step": "", "manual_next": "", "created": now, "updated": now,
            # Structured summary. waiting_on and next_step are from the first version; a refresh
            # converts them. manual_* are set by the owner and win.
            "status": "", "person": "", "action": "", "later": [], "context": "", "refs": [],
            "manual_status": "", "manual_person": "",
            # A note's due date (YYYY-MM-DD) and project (main checkout). closed_at: when it was closed.
            "due": "", "project": "", "closed_at": 0,
            # Details of closed sessions that this one gets with its next prompt: {"from", "title", "facts"}.
            "carry": []}


def add_turn(rec, role, text):
    if len(text) > MAX_TURN_CHARS:
        half = (MAX_TURN_CHARS - 5) // 2
        text = text[:half] + "\n...\n" + text[-half:]
    rec["seq"] += 1
    rec["turns"].append({"seq": rec["seq"], "role": role, "text": text})
    while len(rec["turns"]) > 1 and sum(len(t["text"]) for t in rec["turns"]) > MAX_TOTAL_CHARS:
        rec["turns"].pop(0)
    rec["updated"] = time.time()


def load(sid):
    """Return the record, or None if there is none. A damaged file raises ValueError."""
    path = _sessions() / (sid + ".json")
    try:
        text = _retry(lambda: path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    return _checked(json.loads(text), path)


def _checked(rec, path):
    """Fill missing fields with defaults. A wrong type means the file is damaged."""
    if not isinstance(rec, dict) or not isinstance(rec.get("id"), str):
        raise ValueError("damaged record: %s" % path)
    defaults = new_record(rec["id"])
    rec = {**defaults, **rec}
    for key, default in defaults.items():
        if key in ("created", "updated", "seq", "closed_at"):
            ok = isinstance(rec[key], (int, float))
        elif key == "repo_root":
            ok = rec[key] is None or isinstance(rec[key], str)
        else:
            ok = isinstance(rec[key], type(default))
        if not ok:
            raise ValueError("damaged record: %s" % path)
    if not all(isinstance(t, dict) and {"seq", "role", "text"} <= t.keys() for t in rec["turns"]):
        raise ValueError("damaged record: %s" % path)
    return rec


def all_records():
    good, damaged = [], []
    for path in sorted(_sessions().glob("*.json")):
        try:
            rec = load(path.stem)
            if rec:
                good.append(rec)
        except (ValueError, OSError):
            damaged.append(path)
    return good, damaged


def update(sid, fn):
    """Apply fn(record or None) under the record's lock. fn returning None writes nothing."""
    path = _sessions() / (sid + ".json")
    with _lock(path.with_suffix(".lock")):
        old = load(sid)
        was = old and old["state"]  # fn may change old in place
        rec = fn(old)
        if rec is not None:
            if was == "open" and rec["state"] == "done":
                rec["closed_at"] = time.time()
            write_json(path, rec)
        return rec


def change(sid, **fields):
    return update(sid, lambda rec: rec and dict(rec, **fields))


def check_due(due):
    """A due date is YYYY-MM-DD or nothing. Raises ValueError."""
    if due and not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", due) and date.fromisoformat(due)):
        raise ValueError("not a date (YYYY-MM-DD): %s" % due)
    return due or ""


def add_note(text, due=None, project=None):
    sid = "note-" + uuid.uuid4().hex[:12]
    fields = {"first_prompt": text, "due": check_due(due), "project": project or ""}
    return update(sid, lambda _: dict(new_record(sid, "note"), **fields))


def write_json(path: Path, data):
    tmp = path.with_name("%s.%d-%d.tmp" % (path.name, os.getpid(), threading.get_ident()))
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    _retry(lambda: os.replace(tmp, path))


def _retry(fn):
    # Windows refuses to replace or open a file for a moment while another process holds it.
    for _ in range(50):
        try:
            return fn()
        except PermissionError:
            time.sleep(0.02)
    return fn()


@contextmanager
def _lock(path: Path):
    deadline = time.time() + STALE_LOCK_SECONDS + 5
    while True:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):
            try:
                if time.time() - path.stat().st_mtime > STALE_LOCK_SECONDS:
                    path.unlink()
                    continue
            except OSError:
                pass
            if time.time() > deadline:
                raise TimeoutError("lock busy: %s" % path)
            time.sleep(0.02)
    try:
        yield
    finally:
        _retry(lambda: path.unlink(missing_ok=True))
