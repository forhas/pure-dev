import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from cs_tool import card, importer, install, issues, opener, projects, server, setup, store, summarize, topics

USAGE = """usage:
  cs ui                      open the window
  cs [list] [--no-refresh]   list open topics here
  cs all                     include closed topics
  cs <n>                     resume topic n
  cs show <n>                details, and the command to open the session by hand
  cs done <n>...             close topics
  cs reopen <n>...           reopen topics
  cs next <n> [text]         set the next step by hand (no text: clear it)
  cs add <text> [--due YYYY-MM-DD] [--project <name>]
                             add a note with no session
  cs card [<project>]        show a project's card
  cs report <text>           record something cs did wrong (/cs:report in a session)
  cs issues                  show what is recorded for the next feedback harvest
  cs import [days]           add sessions of the last 30 days
  cs setup                   set up this machine for the cs plugin (/cs:setup)
  cs uninstall               remove the wrapper, old hooks and the old /done"""


def _last_list_path() -> Path:
    return store.home() / "last-list.json"


def topic_of(rec):
    return topics.view(rec, None)["title"]


def show(include_done, refresh):
    states = topics.runtime()
    warnings = []
    if refresh:
        busy = {sid for sid, live in (states or {}).items() if live["state"] == "running"}
        records = [r for r in store.all_records()[0] if (include_done or r["state"] == "open")
                   and r["id"] not in busy and summarize.needs_refresh(r)]
        if records:
            print("Updating %d summaries..." % len(records), file=sys.stderr)
            warnings = summarize.refresh(records)
    views, damaged = topics.snapshot(states, include_done)
    groups = [(name, [v for v in views if v["group"] == key and not v["closed"]]) for key, name in topics.GROUPS]
    groups.append(("Closed", [v for v in views if v["closed"]]))
    ordered = [v for _, members in groups for v in members]
    store.home().mkdir(parents=True, exist_ok=True)
    store.write_json(_last_list_path(), [v["id"] for v in ordered])
    number = 0
    for name, members in groups:
        if not members:
            continue
        print("%s%s (%d)" % ("\n" if number else "", name, len(members)))
        for v in members:
            number += 1
            place = " / ".join(p for p in (v["project"], v["worktree"]) if p) or "note"
            facts = [v["due_mark"], v["person"], place, time.strftime("%m-%d", time.localtime(v["updated"])),
                     {"running": "Claude is working", "open": "open now"}.get(v["runtime"], "")]
            print("%3d  %s  [%s]" % (number, v["title"], ", ".join(f for f in facts if f)))
            if v["action"] and v["group"] != "none":
                print("     %s%s" % (v["short"], "  (set by you)" if v["manual_action"] else ""))
    if not ordered:
        print("No open topics.")
    for text in warnings + damaged:
        print("warning:", text)
    return 0


def details(number):
    ids = listed_ids([number])
    rec = store.load(ids[0]) if ids else None
    if not rec:
        return 1
    v = topics.view(rec, topics.runtime())
    print("%s\n%s%s" % (v["title"], dict(topics.GROUPS)[v["group"]], ": " + v["person"] if v["person"] else ""))
    for label, lines in (("Next", [v["action"]]), ("After that", v["later"]), ("Context", [v["context"]]),
                         ("Commands and files", v["refs"]), ("Open manually", [v["command"]])):
        lines = [text for text in lines if text]
        if lines:
            print("\n%s\n%s" % (label, "\n".join("  " + text for text in lines)))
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


def set_state(numbers, state):
    ids = listed_ids(numbers)
    if not ids:
        return 1
    for sid in ids:
        rec = store.change(sid, state=state)
        if rec:
            print("%s: %s" % ("Closed" if state == "done" else "Reopened", topic_of(rec)))
    return 0


def find_project(wanted):
    """The main checkout of a known project with this name, or of a folder; None (with a message) if neither."""
    fold = os.path.normcase
    found = [p for p in projects.known() if fold(wanted) in (fold(projects.name(p)), fold(p))]
    if len(found) == 1:
        return found[0]
    # A name wins over a same-named folder; a folder also reaches a project cs has no record of yet.
    if not found and projects.main_checkout(wanted):
        return projects.main_checkout(wanted)
    print("No project %s." % wanted if not found else
          "Several projects are named %s. Give the folder: %s" % (wanted, ", ".join(found)), file=sys.stderr)
    return None


def add(args) -> int:
    options, words = {"--due": None, "--project": None}, []
    args = list(args)
    while args:
        word = args.pop(0)
        if word not in options:
            words.append(word)
        elif not args:
            print("%s needs a value." % word, file=sys.stderr)
            return 2
        else:
            options[word] = args.pop(0)
    if not " ".join(words).strip():
        print(USAGE)
        return 2
    wanted = options["--project"]
    project = find_project(wanted) if wanted else projects.main_checkout(os.getcwd())
    if project is None:
        return 2
    try:
        store.add_note(" ".join(words), due=options["--due"], project=project)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    print("Added.")
    return 0


def show_card(wanted) -> int:
    root = find_project(wanted) if wanted else projects.main_checkout(os.getcwd())
    if not root:
        if root == "":
            print("This folder is in no repository. Name a project: cs card <project>", file=sys.stderr)
            return 1
        return 2
    if not card.has_provider(root):
        print("No card: %s publishes none." % projects.name(root))
        return 1
    since = projects.visit(root)
    result = card.run_provider(root, since)
    if result is None or "error" in result:
        print("card unavailable: %s" % (result["error"] if result else "the provider is gone"))
        return 1
    print(card.text(root, since, result, card.cs_sections(root, since, store.all_records()[0])))
    return 0


def resume(rec, run=None) -> int:
    if rec["kind"] == "note":
        print("This topic is a note. There is no session to resume.", file=sys.stderr)
        return 1
    exe = shutil.which("claude")
    if not exe:
        print("claude not found on PATH", file=sys.stderr)
        return 1
    cwd = opener.folder(rec)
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


def open_window() -> int:
    try:
        url, reused = server.start()
    except OSError as e:
        print("cs ui: %s" % e, file=sys.stderr)
        return 1
    if reused and opener.focus_window(server.title()):
        return 0
    if not opener.app_window(url):
        print("Open this address in a browser:\n%s" % url)
    return 0


def config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def main(argv) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        return _command(argv)
    except ValueError as e:  # a record that became damaged after the list was printed
        issues.record("data:damaged", "failed", "cs", "readable records", issues.describe(e), "the command failed")
        print("damaged data: %s" % e, file=sys.stderr)
        return 1
    except Exception as e:
        issues.crash("cli", e, "the command failed")
        raise


def _command(argv) -> int:
    if argv[:1] == ["focus"] and len(argv) == 2:
        return 0 if opener.focus_pid(int(argv[1])) else 1
    if argv == ["ui-server"]:
        server.Server().run()
        return 0
    if argv == ["ui"]:
        return open_window()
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
        store.change(ids[0], manual_next=" ".join(args[1:]))
        print("Saved.")
        return 0
    if cmd == "show" and len(args) == 1:
        return details(args[0])
    if cmd == "add" and args:
        return add(args)
    if cmd == "card" and len(args) <= 1:
        return show_card(args[0] if args else None)
    if cmd == "report" and args:
        if not issues.report(" ".join(args)):
            print("Could not write %s" % issues.path(), file=sys.stderr)
            return 1
        print("Recorded in %s" % issues.path())
        return 0
    if cmd == "issues" and not args:
        try:
            print(issues.path().read_text(encoding="utf-8").rstrip())
        except FileNotFoundError:
            print("Nothing recorded.")
        return 0
    if cmd.isdigit() and not args:
        ids = listed_ids([cmd])
        rec = store.load(ids[0]) if ids else None
        if not rec:
            return 1
        states = topics.runtime()
        if rec["kind"] != "note" and (states is None or rec["id"] in states):
            ok, message = opener.open_topic(rec, states)
            print(message)
            if states is None:
                print("If it is not open already:\n  %s" % opener.manual_command(rec))
            return 0 if ok else 1
        return resume(rec)
    if cmd == "import" and len(args) <= 1 and all(a.isdigit() for a in args):
        added, skipped = importer.import_sessions(config_dir() / "projects", *map(int, args))
        print("Imported %d sessions, skipped %d." % (added, skipped))
        return 0
    if cmd == "install":
        print("cs is a plugin now: run /cs:setup inside Claude Code", file=sys.stderr)
        return 2
    if cmd == "uninstall" and not args:
        return install.uninstall(config_dir(), install.bin_dir_default())
    if cmd == "setup" and not args:
        return setup.setup(config_dir(), install.bin_dir_default(), install.SCRIPT.parent)
    print(USAGE)
    return 0 if cmd in ("help", "-h", "--help") else 2
