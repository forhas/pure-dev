import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
import traceback
import uuid
from pathlib import Path

from cs_tool import hook, importer, install, store, summarize

USAGE = """usage:
  cs [list] [--no-refresh]   list open topics
  cs all                     include closed topics
  cs <n>                     resume topic n
  cs done <n>...             close topics
  cs reopen <n>...           reopen topics
  cs next <n> [text]         set the next step by hand (no text: clear it)
  cs add <text>              add a note with no session
  cs import [days]           add sessions of the last 30 days
  cs install | uninstall     set up or remove hooks, command and wrapper"""


def run_hook() -> int:
    """Never fail a session: log and exit 0."""
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        out = hook.handle(payload, dict(os.environ))
        if out:
            sys.stdout.write(out)
    except Exception:
        try:
            store.home().mkdir(parents=True, exist_ok=True)
            with open(store.home() / "errors.log", "a", encoding="utf-8") as log:
                log.write("%s %s\n" % (time.strftime("%F %T"), traceback.format_exc()))
        except OSError:
            pass
    return 0


def running_ids():
    """Session ids that are open now. Any failure means none."""
    try:
        p = subprocess.run([shutil.which("claude"), "agents", "--json"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=20)
        return {a.get("sessionId") for a in json.loads(p.stdout)}
    except Exception:
        return set()


def _last_list_path() -> Path:
    return store.home() / "last-list.json"


def topic_of(rec):
    first = (rec["first_prompt"].strip().splitlines() or [""])[0]
    return rec["name"] or rec["topic"] or first[:70] or rec["id"][:8]


def next_of(rec):
    return "(manual) " + rec["manual_next"] if rec["manual_next"] else rec["next_step"]


def show(include_done, refresh):
    records, damaged = store.all_records()
    records = [r for r in records if include_done or r["state"] == "open"]
    records.sort(key=lambda r: r["updated"], reverse=True)
    errors = []
    if refresh and any(r["turns"] for r in records):
        print("Updating summaries...", file=sys.stderr)
        errors = summarize.refresh(records)
        records = [store.load(r["id"]) or r for r in records]
    running = running_ids()
    store.home().mkdir(parents=True, exist_ok=True)
    store.write_json(_last_list_path(), [r["id"] for r in records])
    width = max(40, min(shutil.get_terminal_size((100, 24)).columns, 120))
    if records:
        print("%3s  %-44s %-12s %s" % ("#", "TOPIC", "WAITING ON", "LAST USED"))
    for n, rec in enumerate(records, 1):
        flags = [Path(rec["cwd"]).name if rec["cwd"] else "note"]
        if rec["id"] in running:
            flags.append("open now")
        if rec["state"] == "done":
            flags.append("done")
        print("%3d  %-44s %-12s %s  %s" % (
            n, textwrap.shorten(topic_of(rec), 44, placeholder="..."),
            textwrap.shorten(rec["waiting_on"] or "-", 12, placeholder="..."),
            time.strftime("%m-%d", time.localtime(rec["updated"])), ", ".join(flags)))
        if next_of(rec):
            print(textwrap.fill(next_of(rec), width, initial_indent=" " * 5, subsequent_indent=" " * 5))
    if not records:
        print("No open topics.")
    for err in errors:
        print("warning:", err)
    for path in damaged:
        print("warning: damaged record skipped:", path)
    return 0


def listed_ids(numbers):
    """Map numbers from the last list to ids, or None (with a message) if any is unknown."""
    try:
        ids = json.loads(_last_list_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ids = []
    result = []
    for text in numbers:
        if not (text.isdigit() and 0 < int(text) <= len(ids)):
            print("No topic %s in the last list. Run `cs` first." % text, file=sys.stderr)
            return None
        result.append(ids[int(text) - 1])
    return result


def change(sid, **fields):
    def apply(rec):
        if rec:
            rec.update(fields)
        return rec

    return store.update(sid, apply)


def set_state(numbers, state):
    ids = listed_ids(numbers)
    if not ids:
        return 1
    for sid in ids:
        rec = change(sid, state=state)
        if rec:
            print("%s: %s" % ("Closed" if state == "done" else "Reopened", topic_of(rec)))
    return 0


def add_note(text):
    sid = "note-" + uuid.uuid4().hex[:12]

    def make(_):
        rec = store.new_record(sid, "note")
        rec["first_prompt"] = text
        return rec

    store.update(sid, make)
    print("Added.")
    return 0


def resume(rec, run=None) -> int:
    if rec["kind"] == "note":
        print("This topic is a note. There is no session to resume.", file=sys.stderr)
        return 1
    exe = shutil.which("claude")
    if not exe:
        print("claude not found on PATH", file=sys.stderr)
        return 1
    cwd = next((d for d in (rec["cwd"], rec["repo_root"]) if d and os.path.isdir(d)), str(Path.home()))
    if cwd != rec["cwd"]:
        print("The session folder %s no longer exists. Resuming from %s" % (rec["cwd"] or "?", cwd))
    run = run or _run_interactive
    code = run([exe, "--resume", rec["id"]], cwd)
    if code:
        print("claude exited with code %s. The topic stays open." % code, file=sys.stderr)
    return code


def _run_interactive(cmd, cwd):
    """Ctrl+C belongs to claude: keep waiting instead of dying under it."""
    proc = subprocess.Popen(cmd, cwd=cwd)
    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:
            pass


def config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def main(argv) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if argv[:1] == ["hook"]:
        return run_hook()
    try:
        return _command(argv)
    except ValueError as e:  # a record that became damaged after the list was printed
        print("damaged data: %s" % e, file=sys.stderr)
        return 1


def _command(argv) -> int:
    refresh = "--no-refresh" not in argv
    argv = [a for a in argv if a != "--no-refresh"]
    cmd, args = (argv[0], argv[1:]) if argv else ("list", [])
    if cmd in ("list", "all"):
        return show(cmd == "all", refresh)
    if cmd in ("done", "reopen") and args:
        return set_state(args, "done" if cmd == "done" else "open")
    if cmd == "next" and args:
        ids = listed_ids(args[:1])
        if not ids:
            return 1
        change(ids[0], manual_next=" ".join(args[1:]))
        print("Saved.")
        return 0
    if cmd == "add" and args:
        return add_note(" ".join(args))
    if cmd.isdigit() and not args:
        ids = listed_ids([cmd])
        rec = store.load(ids[0]) if ids else None
        return resume(rec) if rec else 1
    if cmd == "import" and len(args) <= 1 and all(a.isdigit() for a in args):
        added, skipped = importer.import_sessions(config_dir() / "projects", *map(int, args))
        print("Imported %d sessions, skipped %d." % (added, skipped))
        return 0
    if cmd in ("install", "uninstall") and not args:
        action = install.install if cmd == "install" else install.uninstall
        return action(config_dir(), Path.home() / ".local" / "bin")
    print(USAGE)
    return 0 if cmd in ("help", "-h", "--help") else 2
