#!/usr/bin/env python3
"""The `tickets` command: a project's tickets, kept as GitHub issues.

  tickets <command> …                 what a person or Claude types; `tickets --help` lists them
  tickets rpc                         one provider request (JSON) on stdin, one reply on stdout, exit 0
  tickets install-launcher --dir DIR  put `tickets` on the PATH of normal terminals

It works on the repository of the current folder, from any worktree. The rules are in ticket_store.py;
here are only the words of the command line. Exit code: 0 done, or already so; 1 refused; 2 GitHub is
not available; 3 the command itself failed ($NOTION_DEV_DEBUG=1 prints where). `--json` prints the reply
`rpc` gives, also for a refusal.

Ticket text is written by other people. So it comes in on stdin or from a file, and its control
characters never reach the terminal: lines for people leave them out, JSON escapes them.
"""
import argparse
import inspect
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import traceback
import uuid

from card import clean, slashed
from github import Unavailable
import ticket_model as model
from ticket_store import Refused, Store

INTERNAL = ("rpc", "install-launcher")      # for the cs window and /notion-dev:setup
CHANGES = ("create", "edit", "accept", "move", "close_epic", "hold", "resume", "block", "unblock", "order", "note",
           "deliver")
FLAGS, LISTS = ("pin", "to_decide"), ("by", "keys", "waits_for")
STAGES = ("to-decide", "needs-detail", "can-start", "blocked", "on-hold", "open", "in-progress", "merged",
          "delivered", "done", "dropped")
# Controls, and the marks that reorder what follows them on the line.
UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]+")
LAUNCHER_MARK = "# Written by notion-dev (tickets install-launcher). Changes are overwritten."


# ---- one request, one reply ----

def reply(ok, message="", tickets=(), board=None, text=None, undo=None, unsure=False):
    """`unsure`: not ok, but the change may have been made, or a part of it."""
    return {"version": 1, "ok": ok, "message": message, "tickets": list(tickets), "board": board, "text": text,
            "undo": undo, "unsure": unsure}


def perform(store, op, args):
    if op == "list":
        board = store.load()
        if args.get("epic"):
            is_epic(board, args["epic"].strip().upper())
        return reply(True, board=dict(board, tickets=chosen(board["tickets"], **args)))
    if op == "show":
        found = store.show(**args)
        return reply(True, tickets=[found["ticket"]], text=found["text"])
    if op == "next":
        return following(store.load(), args["epic"].strip().upper())
    if op == "make":
        from drafts import make
        message, made, plans = make(store, **args)
        return dict(reply(True, message, made), plans=plans)
    done = getattr(store, op)(**args)
    return reply(done.ok, done.message, done.tickets, undo=done.undo)


def is_epic(board, key):
    if key not in [row["key"] for row in board["epics"]]:
        raise Refused("%s is not an epic." % key)


def following(board, epic):
    is_epic(board, epic)
    found = model.next_in(board, epic)
    message = "%s: %s." % (found["key"], found["reason"]) if found["key"] else found["reason"].rstrip(".") + "."
    return dict(reply(True, message, [row for row in board["tickets"] if found["key"] and row["key"] == found["key"]]),
                next=found)


FAILED = "The tickets command failed. Try again; if it stays, NOTION_DEV_DEBUG=1 before the command shows where."


def failed(error):
    """The sentence for a mistake of ours; to be called while it is handled."""
    if not os.environ.get("NOTION_DEV_DEBUG"):
        return FAILED
    traceback.print_exc()
    return "The tickets command failed (%s: %s)." % (type(error).__name__, clean(error))


def answer(op, args, name_once=True):
    """(exit code, reply). A `create` always has a `once` id: with the same one it can be repeated."""
    store = None
    if op == "create" and not args.get("once"):
        args, name_once = dict(args, once=uuid.uuid4().hex), True
    try:
        store = Store(os.getcwd())
        return 0, perform(store, op, args)
    except Exception as error:
        code = 1 if isinstance(error, Refused) else 2 if isinstance(error, Unavailable) else 3
        message = failed(error) if code == 3 else str(error)
        if op == "create" and name_once and getattr(store, "made", False):
            message += " Repeat it with `--once %s`, or a second ticket could be made." % args["once"]
        newer = getattr(error, "text", None)        # with it the edit is refused for certain
        # Without a connection the window shows the last list, with its age.
        return code, reply(False, message, text=newer, unsure=bool(getattr(store, "made", False)) and not newer,
                           board=store.cached() if store and code == 2 and op == "list" else None)


# ---- rpc ----

def request(raw):
    """(op, args) of a provider request; ValueError says what is wrong with it."""
    try:
        body = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        raise ValueError("it is not JSON")
    if not isinstance(body, dict) or body.get("version") != 1:
        raise ValueError("it is not a version 1 request")
    op, args = body.get("op"), body.get("args", {})
    if op not in ("list", "show") + CHANGES:
        raise ValueError("there is no op %s" % json.dumps(op))
    if not isinstance(args, dict):
        raise ValueError("args is not an object")
    if op == "list":
        if args:
            raise ValueError("list takes no args")
        return op, args
    try:
        inspect.signature(getattr(Store, op)).bind(None, **args)
    except TypeError as error:
        raise ValueError("%s: %s" % (op, error))
    for name, value in args.items():
        if name in FLAGS:
            fits = isinstance(value, bool)
        elif name in LISTS and isinstance(value, list):
            fits = all(isinstance(key, str) for key in value)
        else:
            fits = isinstance(value, str)
        if not fits:
            raise ValueError("%s has the wrong type" % name)
    return op, args


def rpc(raw):
    """Never fails: the window shows `message`, whatever went wrong."""
    try:
        op, args = request(raw)
    except ValueError as error:
        return reply(False, "The request cannot be read: %s." % error)
    except RecursionError:
        return reply(False, "The request cannot be read: it is nested too deeply.")
    return answer(op, args, name_once=False)[1]


# ---- the command line ----

class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(1, "tickets: %s\n%s" % (plain(message), self.format_usage()))     # argparse's 2 means GitHub here


def native(path, windows=os.name == "nt"):
    """A path as this Python reads it: bin/tickets keeps Git Bash from translating /c/… and /tmp/…"""
    if windows and path.startswith("/"):
        try:
            return subprocess.run(["cygpath", "-m", path], capture_output=True, encoding="utf-8",
                                  check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            pass
    return path


def text_of(path):
    """The text of a file, or of stdin for "-"."""
    try:
        raw = sys.stdin.buffer.read() if path == "-" else Path(native(path)).read_bytes()
        return raw.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise argparse.ArgumentTypeError("%s is not UTF-8 text" % ("stdin" if path == "-" else path))
    except OSError as error:
        raise argparse.ArgumentTypeError("cannot read %s (%s)" % (path, error.strerror))


def parser():
    top = Parser(prog="tickets", allow_abbrev=False, description="The tickets of this project, on GitHub.")
    commands = top.add_subparsers(dest="command", metavar="<command>", required=True)

    def command(name, about, *positional):
        one = commands.add_parser(name, help=about, description=about, allow_abbrev=False)
        for key in positional:
            one.add_argument(key, metavar="<%s>" % ("key" if key == "keys" else key), nargs="+" if key == "keys" else None)
        if name not in INTERNAL:
            one.add_argument("--json", action="store_true", help="print the whole reply as JSON")
        return one

    def body(one, **more):
        one.add_argument("--body-file", dest="body", type=text_of, metavar="<file|->", help="- is stdin", **more)

    def seen(one, what):
        one.add_argument("--seen", metavar="<id>", help="the `seen for %s` line of `tickets show`: refuse if the "
                                                        "text changed since" % what)

    one = command("list", "The tickets. Closed ones are shown only with --all or --json, or when you name a stage or an epic.")
    one.add_argument("--stage", choices=STAGES, metavar="<stage>", help=", ".join(STAGES))
    one.add_argument("--epic", metavar="<key>")
    one.add_argument("--not-delivered", action="store_true", help="merged, but in no release yet")
    one.add_argument("--all", action="store_true", help="also the closed ones")
    command("show", "One ticket with its text and comments.", "key")
    command("next", "The ticket of an epic to work on now, and why others were passed over.", "epic")

    one = command("create", "A new ticket. It is accepted at once if you are the project's owner.")
    one.add_argument("--title", required=True)
    one.add_argument("--type", required=True, help="feature, bug, improvement, research, internal or epic")
    one.add_argument("--epic", metavar="<key>")
    one.add_argument("--waits-for", nargs="+", action="extend", metavar="<key>")
    one.add_argument("--to-decide", action="store_true", help="leave it to the owner to accept it")
    one.add_argument("--once", metavar="<id>", help="names this request: repeated with the same id, it makes no "
                                                    "second ticket")
    body(one, required=True)

    one = command("make", "Make the tickets of a plan that was agreed on, or finish a plan that was stopped. Without an "
                          "option: the unfinished plans.").add_mutually_exclusive_group()
    one.add_argument("--plan", type=text_of, metavar="<file|->", help="JSON, see scripts/drafts.py; - is stdin")
    one.add_argument("--finish", metavar="<id>")
    one.add_argument("--drop", metavar="<id>", help="forget the plan; its tickets that were made stay")

    one = command("edit", "Change a ticket's title, type, epic or text.", "key")
    one.add_argument("--title")
    one.add_argument("--type")
    one.add_argument("--epic", metavar="<key>|none")
    body(one)
    seen(one, "edit")

    one = command("accept", "The owner agrees to the text, so work may start.", "key")
    one.add_argument("--epic", metavar="<key>")
    seen(one, "accept and move")

    one = command("move", "Move a ticket to to-decide, ready, in-progress, merged or dropped.", "key", "to")
    one.add_argument("--reason")
    seen(one, "accept and move")

    one = command("close-epic", "Close a finished epic.", "key")
    one.add_argument("--open-tickets", choices=("keep", "drop"), help="keep takes its open tickets out of the epic, "
                                                                      "drop drops them")
    command("hold", "Put a ticket on hold.", "key").add_argument("--reason", required=True)
    command("resume", "Take a ticket off hold.", "key")
    for name, about in (("block", "The ticket waits for others."), ("unblock", "The ticket no longer waits for them.")):
        command(name, about, "key").add_argument("--by", nargs="+", action="extend", required=True, metavar="<key>")

    one = command("order", "Change a ticket's place in its epic, or pin it.", "key").add_mutually_exclusive_group(required=True)
    one.add_argument("--before", metavar="<key>")
    one.add_argument("--after", metavar="<key>")
    one.add_argument("--pin", dest="pin", action="store_const", const=True)
    one.add_argument("--unpin", dest="pin", action="store_const", const=False)

    one = command("note", "Add a comment.", "key").add_mutually_exclusive_group(required=True)
    one.add_argument("--text")
    one.add_argument("--text-file", dest="text", type=text_of, metavar="<file|->", help="- is stdin")

    one = command("deliver", "Mark merged tickets as delivered.", "keys")
    one.add_argument("--release", required=True, metavar="<version>")
    one.add_argument("--note")

    command("rpc", "One request of the cs window, as JSON on stdin.")
    command("install-launcher", "Write a `tickets` command for normal terminals.").add_argument(
        "--dir", required=True, help="a folder on your PATH")
    return top


def chosen(rows, stage=None, epic=None, not_delivered=False, **_):
    return [row for row in rows if (not stage or row["stage"] == stage)
            and (not epic or row["epic"] == epic.strip().upper()) and (not not_delivered or row["stage"] == "merged")]


def as_line(answered):
    """The reply as JSON. Python leaves some characters raw that a terminal obeys; UNSAFE has none above U+FFFF."""
    escape = lambda found: "".join("\\u%04x" % ord(one) for one in found.group())
    return UNSAFE.sub(escape, json.dumps(answered, ensure_ascii=False))


# ---- for people ----

def plain(text):
    """One line that is safe on a terminal."""
    return UNSAFE.sub(" ", str(text)).strip()


def indented(text):
    """Text by others, moved in so that none of it can pose as a line of ours."""
    return ["  " + UNSAFE.sub(" ", row).rstrip() if row.strip() else "" for row in text.expandtabs(4).split("\n")]


def name_of(row):
    return row["key"] or "#%d" % row["number"]


def line_of(row):
    waits = [other["key"] or other.get("title", "") for other in row["waits_for"] if other["open"]]
    more = ["epic" if row["is_epic"] else "", "in " + row["epic"] if row["epic"] else "",
            "pinned" if row["pinned"] else "", "waits for " + ", ".join(waits) if waits and row["open"] else "",
            "on hold: " + row["hold"] if row["stage"] == "on-hold" and row["hold"] else "",
            "on " + row["claim"]["machine"] if row["claim"] else "",
            "text changed since it was accepted" if row["open"] and row["accepted"] == "changed" else "",
            "release " + row["release"] if row["release"] else "", row["problem"]]
    more = "; ".join(clean(part) for part in more if part)
    return plain("%-10s %-12s %s%s" % (name_of(row), row["stage"], clean(row["title"]), " (%s)" % more if more else ""))


def text_lines(text):
    rows = ["title: " + plain(text["title"]), "seen for edit: " + text["seen"], "text:"] + indented(text["body"] or "(none)")
    for comment in text["comments"]:
        rows += ["comment by %s, %s%s:" % (plain(comment["by"]) or "somebody", plain(comment["at"]),
                                           " (%s)" % comment["kind"] if comment["kind"] else "")] + indented(comment["text"])
    return rows


def lines_of(op, args, answered):
    """What a person reads for a reply that is ok."""
    if op == "list":
        rows = answered["board"]["tickets"]
        shown = rows if any(map(args.get, ("all", "stage", "epic", "not_delivered"))) else [r for r in rows if r["open"]]
        hidden = len(rows) - len(shown)
        return [line_of(row) for row in shown] + ([] if shown else ["No tickets."]) + (
            ["%d closed %s not shown: name a --stage or an --epic, or say --all." % (hidden, "ticket is" if hidden == 1 else "tickets are")]
            if hidden else [])
    if op == "show":
        row, text = answered["tickets"][0], answered["text"]
        return [line_of(row), "type: %s, accepted: %s" % (plain(row["type"]) or "none", row["accepted"]),
                "url: " + plain(row["url"])] + ["pull request: " + plain(url) for url in row["prs"]] + [
                "seen for accept and move: " + row["text_sha"]] + text_lines(text)
    if op == "make":
        rows = [plain("%s %s" % (row["key"], row["url"])) for row in answered["tickets"]]
        plans = [plain("unfinished plan %s of %s, %s: %d of %d made%s%s" % (
            one["id"], one["saved"], clean(one["title"]), len(one["made"]), one["of"],
            " (%s)" % ", ".join(one["made"]) if one["made"] else "",
            ", and maybe %s: look at `tickets list`" % clean(one["maybe"]) if one["maybe"] else "")) for one in answered["plans"]]
        return [plain(answered["message"])] * bool(answered["message"]) + rows + (
            plans or ([] if answered["message"] else ["No unfinished plans."]))
    rows = [plain(answered["message"])]
    if op == "next":
        rows += ["skipped %s: %s" % (skip["key"], plain(skip["why"])) for skip in answered["next"]["skipped"]]
    if op == "create":
        rows += [plain(row["url"]) for row in answered["tickets"]]
    return rows


# ---- the launcher for normal terminals ----

def launcher(root):
    """An installed plugin lives in a folder named after its version, so the launcher looks for the newest
    one each time it runs. A folder with `.orphaned_at` was replaced and is about to be deleted."""
    head = "#!/usr/bin/env bash\n%s\n" % LAUNCHER_MARK
    if not re.match(r"[0-9]+(\.[0-9]+)+$", root.name):
        return head + 'exec bash %s "$@"\n' % shlex.quote(slashed(root / "bin/tickets"))
    return head + """home=%s
version=$(for found in "$home"/*/bin/tickets; do
  found=${found%%/bin/tickets}
  case "${found##*/}" in *[!0-9.]*) continue ;; esac
  [ -e "$found/.orphaned_at" ] || printf '%%s\\n' "${found##*/}"
done | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1)
if [ -z "$version" ]; then
  echo "tickets: no installed version of notion-dev was found in $home" >&2
  exit 1
fi
exec bash "$home/$version/bin/tickets" "$@"
""" % shlex.quote(slashed(root.parent))


def install_launcher(folder, root=Path(__file__).resolve().parents[1]):
    folder = Path(os.path.abspath(os.path.expanduser(native(folder))))
    path, data = folder / "tickets", launcher(root).encode("utf-8")
    try:
        there = path.read_bytes() if os.path.lexists(str(path)) else None
        if there is not None and LAUNCHER_MARK.encode("utf-8") not in there.splitlines()[:2]:
            raise Refused("%s is there already and was not written by notion-dev: move it away, or name another "
                          "folder." % path)
        if there != data or not os.access(str(path), os.X_OK):
            folder.mkdir(parents=True, exist_ok=True)
            new = folder / ("tickets.%d.tmp" % os.getpid())
            new.write_bytes(data)
            new.chmod(0o755)
            os.replace(str(new), str(path))
    except OSError as error:
        raise Refused("The launcher %s could not be written (%s)." % (path, error.strerror))
    same = lambda one: os.path.normcase(os.path.normpath(one))
    on_path = same(str(folder)) in [same(part) for part in os.environ.get("PATH", "").split(os.pathsep) if part]
    return "`tickets` is installed in %s.%s" % (folder, "" if on_path else " Add that folder to your PATH.")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
    args = vars(parser().parse_args(argv))
    op, as_json = args.pop("command").replace("-", "_"), args.pop("json", False)
    args = {name: value for name, value in args.items() if value is not None}
    if op == "rpc":
        print(as_line(rpc(sys.stdin.buffer.read())))
        return 0
    if op == "install_launcher":
        try:
            print(install_launcher(args["dir"]))
            return 0
        except Refused as error:
            print("tickets: %s" % error, file=sys.stderr)
            return 1
        except Exception as error:
            print(plain(failed(error)), file=sys.stderr)
            return 3
    if op == "edit" and not set(args) - {"key", "seen"}:
        code, answered = 1, reply(False, "Say what to change: --title, --type, --epic or --body-file.")
    else:
        code, answered = answer(op, args)
    rows = []
    if code == 0 and not as_json:
        try:
            rows = lines_of(op, args, answered)
        except Exception as error:
            code, answered = 3, reply(False, failed(error))
    if as_json:
        print(as_line(answered))
    elif code == 0:
        print("\n".join(rows))
    else:
        rows = [plain(answered["message"])] + (["The text now:"] + text_lines(answered["text"]) if answered["text"] else [])
        print("\n".join(rows), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
