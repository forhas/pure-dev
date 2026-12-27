#!/usr/bin/env python3
"""A Slack source for the project card: new messages in chosen channels and DMs.

  slack_source.py read --since <YYYY-MM-DD> --team <id> [--channel <id>]... [--dm <user id>]...
  slack_source.py set-token --team <id>          # the token on stdin, never echoed
  slack_source.py resolve --team <id> "#channel" "@user" ...

`read` follows the source contract: one line per message, newest first, nothing when nothing is
new, exit 0; a failure is one line on stderr and exit 1. It reads with a user token kept in
`~/.claude/notion-dev/slack-<team>.token` (scopes: channels:history, groups:history, im:history,
mpim:history, channels:read, groups:read, im:read, users:read). No message this script prints
contains the token. Standard library only; output is UTF-8 and LF on every platform.
"""
import argparse
import getpass
import json
import os
import re
import shlex
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

API = "https://slack.com/api/"
DEADLINE_SECONDS = 12            # inside the card's 15 s cap on a source
RESOLVE_SECONDS = 60             # `resolve` runs from /notion-dev:init, not from the card
PAGE = 200
TEXT_LIMIT = 120
SKIPPED = ("channel_join", "channel_leave", "group_join", "group_leave")
AUTH_ERRORS = ("invalid_auth", "not_authed", "token_revoked", "token_expired", "account_inactive")
TOKEN = re.compile(r"xox[!-~]+")          # printable ASCII, no spaces: safe in an HTTP header
TEAM = re.compile(r"[A-Za-z0-9]+")        # it names a file
PTY_PIPE = re.compile(r"\\(msys|cygwin)-[0-9a-f]+-pty[0-9]+-")   # mintty's stdin, as Windows names it


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would carry the Authorization header to wherever a redirect points."""

    def redirect_request(self, *args):
        return None


OPENER = urllib.request.build_opener(NoRedirect)      # tests replace these two
SLEEP = time.sleep


class Failure(Exception):
    """A reason safe to print."""


class ApiError(Failure):
    def __init__(self, method, code):
        super().__init__("slack: %s: %s" % (method, code))
        self.method, self.code = method, code


def timed_out():
    return Failure("slack: timed out")


def call(method, params, token, deadline, opener=None):
    """One Web API method, waiting out 429s; `deadline` is a `time.monotonic()` value."""
    request = urllib.request.Request(API + method + ("?" + urlencode(params) if params else ""),
                                     headers={"Authorization": "Bearer " + token})
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise timed_out()
        try:
            with (opener or OPENER).open(request, timeout=remaining) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            try:
                if error.code != 429:
                    raise ApiError(method, "HTTP %d" % error.code)
                try:
                    wait = max(float(error.headers.get("Retry-After")), 0)
                except (TypeError, ValueError):
                    wait = 1.0
            finally:
                error.close()           # it holds the response; unclosed, Python 3.14 warns
            if wait >= deadline - time.monotonic():
                raise timed_out()
            SLEEP(wait)
            continue
        except socket.timeout:
            raise timed_out()
        except urllib.error.URLError as error:
            if isinstance(error.reason, socket.timeout):
                raise timed_out()
            raise ApiError(method, error.reason)
        except OSError as error:
            raise ApiError(method, type(error).__name__)
        except ValueError:
            raise ApiError(method, "invalid response")
        if not isinstance(body, dict) or not body.get("ok"):
            code = body.get("error") if isinstance(body, dict) else None
            raise ApiError(method, code or "invalid response")
        return body


def pages(method, params, key, token, deadline):
    """Every item under `key`, following `next_cursor` until the deadline."""
    cursor = ""
    while True:
        query = dict(params, limit=PAGE)
        if cursor:
            query["cursor"] = cursor
        body = call(method, query, token, deadline)
        yield from body.get(key) or []
        cursor = (body.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            return


def token_path(team):
    if not TEAM.fullmatch(team):
        raise Failure("slack: not a team id: " + team)
    return Path(os.path.expanduser("~")) / ".claude" / "notion-dev" / ("slack-%s.token" % team)


def set_token_command(team):
    """`set-token` with this interpreter and script, as a shell takes it."""
    words = [Path(sys.executable).as_posix(), Path(__file__).resolve().as_posix()]
    return " ".join([shlex.quote(word) for word in words] + ["set-token", "--team", shlex.quote(team)])


def pipe_name(handle):
    """Windows' name for the pipe or file behind a handle, or "" when it has none."""
    import ctypes
    from ctypes import wintypes

    class FileNameInfo(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("name", wintypes.WCHAR * 1024)]

    query = ctypes.WinDLL("kernel32").GetFileInformationByHandleEx
    query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    query.restype = wintypes.BOOL
    info = FileNameInfo()
    if not query(handle, 2, ctypes.byref(info), ctypes.sizeof(info)):      # 2: FileNameInfo
        return ""
    return info.name[:info.length // 2]                                    # the length is in bytes


def echoing_terminal():
    """Is stdin an MSYS or Cygwin terminal that native Python sees as a plain pipe? Such a
    terminal shows what is typed, and `isatty()` is False there."""
    if os.name != "nt":
        return False
    try:
        import msvcrt
        name = pipe_name(msvcrt.get_osfhandle(sys.stdin.fileno()))
    except (OSError, ValueError, AttributeError):
        return False
    return bool(PTY_PIPE.search(name))


def read_token(team):
    try:
        token = token_path(team).read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        raise Failure("slack: no token for team %s; run %s" % (team, set_token_command(team)))
    except (OSError, UnicodeError) as error:
        raise Failure("slack: unreadable token file (%s); run %s" % (type(error).__name__, set_token_command(team)))
    if not TOKEN.fullmatch(token):
        raise Failure("slack: damaged token file; run " + set_token_command(team))
    return token


def set_token(team):
    path = token_path(team)
    if sys.stdin.isatty():
        token = getpass.getpass("Slack user token (xoxp-..., input hidden): ").strip()
    elif echoing_terminal():
        raise Failure("slack: this terminal would show the token; run this, paste the token, press Enter: "
                      "read -rs T && printf '%%s\\n' \"$T\" | %s; unset T" % set_token_command(team))
    else:
        token = sys.stdin.readline().strip()
    if not TOKEN.fullmatch(token):
        raise Failure("slack: that is not a Slack token (it starts with xox and has no spaces); nothing stored")
    found = call("auth.test", {}, token, time.monotonic() + DEADLINE_SECONDS).get("team_id")
    if found != team:
        raise Failure("slack: that token belongs to team %s, not %s; nothing stored" % (found, team))
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=str(path.parent), prefix=".slack-")    # created owner-only
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(token + "\n")
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass                                    # Windows has no such bits
        os.replace(temp, str(path))
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    print("token stored for team " + team)


class Names:
    """Display names, each looked up once."""

    def __init__(self, token, deadline):
        self.token, self.deadline, self.found = token, deadline, {}

    def user(self, user):
        if user not in self.found:
            try:
                body = call("users.info", {"user": user}, self.token, self.deadline)["user"]
            except ApiError as error:
                if error.code != "user_not_found":      # a shared channel's outsider
                    raise
                body = {}
            profile = body.get("profile") or {}
            self.found[user] = (profile.get("display_name") or profile.get("real_name")
                                or body.get("real_name") or body.get("name") or user)
        return self.found[user]

    def channel(self, channel):
        if channel not in self.found:
            body = call("conversations.info", {"channel": channel}, self.token, self.deadline)
            self.found[channel] = body["channel"].get("name") or channel
        return self.found[channel]

    def author(self, message):
        if message.get("user"):
            return self.user(message["user"])
        return message.get("username") or (message.get("bot_profile") or {}).get("name") or "bot"


def dm_channels(users, token, deadline):
    """The DM with each user. Listed, not opened: the app has no `im:write`."""
    found = {}
    if users:
        for channel in pages("conversations.list", {"types": "im"}, "channels", token, deadline):
            found[channel.get("user")] = channel.get("id")
            if all(user in found for user in users):
                break
    missing = [user for user in users if user not in found]
    if missing:
        raise Failure("slack: conversations.list: no DM with " + ", ".join(missing))
    return [(found[user], user) for user in users]


def messages(channel, oldest, token, deadline):
    """{ts: message} since `oldest`, with the thread replies of the parents among them."""
    params = {"channel": channel, "oldest": oldest, "inclusive": "true"}
    found, parents = {}, []
    for item in pages("conversations.history", params, "messages", token, deadline):
        found[item["ts"]] = item
        if item.get("reply_count"):
            parents.append(item["ts"])
    for parent in parents:
        for item in pages("conversations.replies", dict(params, ts=parent), "messages", token, deadline):
            if float(item["ts"]) >= float(oldest):
                found[item["ts"]] = item
    return found


def line(ts, place, author, text):
    stamp = datetime.fromtimestamp(float(ts), timezone.utc).astimezone().isoformat(timespec="seconds")
    text = " ".join(str(text).split())[:TEXT_LIMIT]
    return " \u00b7 ".join((stamp, place, " ".join(str(author).split()), text or "(no text)"))


def read(team, since, channels, dms, seconds):
    deadline = time.monotonic() + seconds
    token = read_token(team)
    oldest = "%.6f" % since.timestamp()         # a naive time is local: the start of that day here
    names = Names(token, deadline)
    places = [(channel, None) for channel in channels] + dm_channels(dms, token, deadline)
    rows = []
    for channel, user in places:
        found = messages(channel, oldest, token, deadline)
        kept = [m for m in found.values() if m.get("subtype") not in SKIPPED]
        if not kept:
            continue
        place = "@" + names.user(user) if user else "#" + names.channel(channel)
        rows += [(float(m["ts"]), line(m["ts"], place, names.author(m), m.get("text") or "")) for m in kept]
    for _, row in sorted(rows, key=lambda row: row[0], reverse=True):
        print(row)


def resolve(team, wanted):
    deadline = time.monotonic() + RESOLVE_SECONDS
    token = read_token(team)
    channels, users = {}, []
    if any(name.startswith("#") for name in wanted):
        for channel in pages("conversations.list", {"types": "public_channel,private_channel"},
                             "channels", token, deadline):
            channels[str(channel.get("name")).lower()] = channel.get("id")
    if any(name.startswith("@") for name in wanted):
        users = [u for u in pages("users.list", {}, "members", token, deadline) if not u.get("deleted")]

    def user_id(name):
        # The handle is unique; display and real names count only when one person has them.
        for field in ("name", "display_name", "real_name"):
            ids = [u["id"] for u in users
                   if name in (str(u.get(field) or "").lower(), str((u.get("profile") or {}).get(field) or "").lower())]
            if ids:
                return ids[0] if len(ids) == 1 else None
        return None

    found, unmatched = [], []
    for argument in wanted:
        name = argument[1:].lower()
        match = channels.get(name) if argument[:1] == "#" else user_id(name) if argument[:1] == "@" else None
        found.append((argument, match))
        if not match:
            unmatched.append(argument)
    if unmatched:
        raise Failure("slack: no match for: " + ", ".join(unmatched))
    for argument, match in found:
        print("%s %s" % (json.dumps(argument, ensure_ascii=False), match))


def day(text):
    return datetime.strptime(text, "%Y-%m-%d")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    reading = commands.add_parser("read")
    reading.add_argument("--since", required=True, type=day, help="YYYY-MM-DD")
    reading.add_argument("--channel", action="append", default=[], help="channel id; repeatable")
    reading.add_argument("--dm", action="append", default=[], help="user id; repeatable")
    reading.add_argument("--deadline", type=float, default=DEADLINE_SECONDS, help="seconds for the whole read")
    storing = commands.add_parser("set-token")
    resolving = commands.add_parser("resolve")
    resolving.add_argument("names", nargs="+", help='"#channel" or "@user"')
    for command in (reading, storing, resolving):
        command.add_argument("--team", required=True, help="Slack team id")
    args = parser.parse_args(argv)
    if args.command == "read" and not (args.channel or args.dm):
        parser.error("nothing to read: give --channel or --dm")
    try:
        if args.command == "read":
            read(args.team, args.since, args.channel, args.dm, args.deadline)
        elif args.command == "set-token":
            set_token(args.team)
        else:
            resolve(args.team, args.names)
    except Failure as failure:
        reason = str(failure)
        if args.command != "set-token" and getattr(failure, "code", None) in AUTH_ERRORS:
            reason = "slack: %s; run %s" % (failure.code, set_token_command(args.team))
        print(" ".join(reason.splitlines()), file=sys.stderr)      # a printed command keeps its spaces
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as error:      # the type only: an exception's text can carry the request's token
        print("slack: unexpected " + type(error).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
