#!/usr/bin/env python3
"""A Slack source for the project card: new messages in chosen channels and DMs.

  slack_source.py read --since <YYYY-MM-DD> --team <id> [--channel <id>]... [--dm <user id>]...
  slack_source.py set-token --team <id>          # the token on stdin, never echoed
  slack_source.py resolve --team <id> "#channel" "@user" ...

`read` follows the source contract: one line per message, newest first, nothing when nothing is
new, exit 0; a failure is one line on stderr and exit 1. It reads with a user token kept in
`~/.claude/notion-dev/slack-<team>.token` (scopes: channels:history, groups:history, im:history,
mpim:history, channels:read, groups:read, im:read, users:read). No message this script prints
contains the token.

`read --full` is the report's form, not the card's: whole message texts with their lines indented, one
`== ` block per thread or lone message with its link, new replies in older threads, and `-- ` lines
saying what was left out. Standard library only; output is UTF-8 and LF on every platform.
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
RESOLVE_SECONDS = 60             # `resolve` runs from /notion-dev:setup, not from the card
PAGE = 200
TEXT_LIMIT = 120
FULL_DEADLINE_SECONDS = 60       # `read --full` is run by the report, outside the card's cap
BLOCKS_DEADLINE_SECONDS = 50    # under the 60 s facts_card.py gives a source
MESSAGE_LIMIT = 4000             # characters of one message in `--full`
TOTAL_LIMIT = 25000              # all of `--full`: Claude Code cuts a command's output near 30,000
NOTES_ROOM = 800                 # of that, kept for the `-- ` lines
LOOKBACK_DAYS = 30               # how far before `--since` a thread may start and still be read
MARKUP = re.compile(r"<([^<>\n]*)>")
CONTROL = re.compile(r"[\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f]")    # line breaks stay, `splitlines` takes them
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


class TimedOut(Failure):
    pass


def timed_out():
    return TimedOut("slack: timed out")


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
        self.late = False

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


def day_of(seconds):
    return datetime.fromtimestamp(seconds).strftime("%Y-%m-%d")


def moment(ts):
    return datetime.fromtimestamp(float(ts), timezone.utc).astimezone().isoformat(timespec="seconds")


def named(names, lookup, key):
    """The display name, or the id when it could not be looked up."""
    try:
        return " ".join(str(lookup(key)).split())
    except TimedOut:
        names.late = True
        return key
    except ApiError:
        return key


def readable(text, names):
    """Slack's markup as a person reads it: names for ids, links with their labels."""
    def replace(match):
        target, _, label = match.group(1).partition("|")
        if target.startswith("@"):
            return "@" + (label or named(names, names.user, target[1:]))
        if target.startswith("#"):
            return "#" + (label or named(names, names.channel, target[1:]))
        if target.startswith("!"):
            return label or "@" + target[1:].split("^")[0]
        if label and label != target:
            return "%s (%s)" % (label, target)
        return target

    text = MARKUP.sub(replace, str(text))
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def rendered(message, oldest, names, cut):
    """One message of a block. Its text is always indented, so it can never read as a header."""
    head = "  %s \u00b7 %s" % (moment(message["ts"]), named(names, lambda _: names.author(message), message.get("user") or "bot"))
    if float(message["ts"]) < oldest:
        head += " (before the period)"
    text = CONTROL.sub(" ", readable(message.get("text") or "", names)).strip()
    long = len(text) > MESSAGE_LIMIT
    if long:
        text = "%s \u2026 [cut: %d more characters]" % (text[:MESSAGE_LIMIT], len(text) - MESSAGE_LIMIT)
    row = "\n".join([head] + ["    " + part for part in (text or "(no text)").splitlines()])
    if long:
        cut.append(row)
    return row


def keep(found, item):
    if item.get("subtype") not in SKIPPED:
        found[item["ts"]] = item


def period(channel, oldest, token, deadline, found):
    """Fill `found` with the period's messages; what was read stays there after a timeout."""
    params = {"channel": channel, "oldest": "%.6f" % oldest, "inclusive": "true"}
    parents = []
    for item in pages("conversations.history", params, "messages", token, deadline):
        keep(found, item)
        if item.get("reply_count"):
            parents.append(item["ts"])
    for parent in parents:
        for item in pages("conversations.replies", dict(params, ts=parent), "messages", token, deadline):
            if float(item["ts"]) >= oldest:
                keep(found, item)


def older_threads(channel, oldest, start, token, deadline, found):
    """Threads started between `start` and the period with a reply in it: the parent, as context,
    and the new replies."""
    params = {"channel": channel, "oldest": "%.6f" % start, "latest": "%.6f" % oldest}
    for parent in pages("conversations.history", params, "messages", token, deadline):
        if not parent.get("reply_count") or float(parent.get("latest_reply") or 0) < oldest:
            continue
        replies = {"channel": channel, "ts": parent["ts"], "oldest": "%.6f" % oldest, "inclusive": "true"}
        for item in pages("conversations.replies", replies, "messages", token, deadline):
            if float(item["ts"]) >= oldest:
                keep(found, parent)
                keep(found, item)


def block(place, root, messages, link, oldest, names, cut):
    """(latest activity, header, rendered messages)."""
    threaded = any(m.get("thread_ts", m["ts"]) != m["ts"] or m.get("reply_count") for m in messages)
    kind = "thread started " + moment(root) if threaded else "message"
    header = " \u00b7 ".join(["== " + place, kind] + ([link] if link else []))
    return (float(messages[-1]["ts"]), header, [rendered(m, oldest, names, cut) for m in messages])


def fitted(blocks, room):
    """(text of the blocks that fit, newest activity first; blocks and messages left out; messages left out inside a thread)."""
    out, used, trimmed = [], 0, 0
    for index, (_, header, rows) in enumerate(blocks):
        text = "\n".join([header] + rows)
        if used + len(text) + 1 > room:
            if index:
                left = blocks[index:]
                return out, len(left), sum(len(b[2]) for b in left), trimmed
            # One thread larger than everything: its parent and its newest messages.
            tail, size = [], len(header) + len(rows[0]) + 100
            for row in reversed(rows[1:]):
                if size + len(row) + 1 > room:
                    break
                tail.insert(0, row)
                size += len(row) + 1
            trimmed = len(rows) - 1 - len(tail)
            note = "  [%d earlier messages omitted]" % trimmed
            text = "\n".join([header, rows[0], note] + tail)
        out.append(text)
        used += len(text) + 1
    return out, 0, 0, trimmed


def as_block(channel, place, root, messages, link, oldest, names, me):
    """(latest activity, text) of one thread in the source block format of `facts_card.parse_blocks`."""
    flat = lambda value: " ".join(CONTROL.sub(" ", str(value)).split()).replace(" \u00b7 ", " - ")
    people = ", ".join(dict.fromkeys(flat(named(names, lambda _, m=m: names.author(m), m.get("user") or "bot"))
                                     for m in messages))
    state = "sent" if me and messages[-1].get("user") == me else "received"
    header = "== " + " \u00b7 ".join(["%s-%s" % (channel, root), state, moment(messages[-1]["ts"]),
                                      "%s: %s" % (flat(place), people),
                                      ""])        # a chat has no subject, and cs stores subjects: no text goes there
    rows = [rendered(m, oldest, names, []) for m in messages]
    return float(messages[-1]["ts"]), "\n".join([header] + (["link: " + link] if link else []) + rows)


def read_full(team, since, channels, dms, seconds, lookback, as_blocks=False):
    deadline = time.monotonic() + seconds
    token = read_token(team)
    oldest = since.timestamp()
    start = oldest - lookback * 86400
    names = Names(token, deadline)
    collected, incomplete, base, me = [], None, "", ""
    try:
        account = call("auth.test", {}, token, deadline)
        base, me = str(account.get("url") or ""), str(account.get("user_id") or "")
        places = [(channel, None) for channel in channels] + dm_channels(dms, token, deadline)
        # Every place's period first, then old threads, so a timeout reaches those last.
        for channel, user in places:
            found = {}
            collected.append((channel, user, found))
            period(channel, oldest, token, deadline, found)
        for channel, _, found in collected:
            older_threads(channel, oldest, start, token, deadline, found)
    except TimedOut:
        if not any(found for _, _, found in collected):
            raise
        incomplete = "-- incomplete: timed out; some messages or threads were not read"
    blocks, cut = [], []
    for channel, user, found in collected:
        if not found:
            continue
        place = "@" + named(names, names.user, user) if user else "#" + named(names, names.channel, channel)
        threads = {}
        for message in sorted(found.values(), key=lambda m: float(m["ts"])):
            threads.setdefault(message.get("thread_ts") or message["ts"], []).append(message)
        for root, messages in threads.items():
            link = base and "%s/archives/%s/p%s" % (base.rstrip("/"), channel, root.replace(".", ""))
            blocks.append(as_block(channel, place, root, messages, link, oldest, names, me) if as_blocks
                          else block(place, root, messages, link, oldest, names, cut))
    blocks.sort(key=lambda b: b[0], reverse=True)
    if as_blocks:                               # facts_card.py applies the size limit over all sources
        out = [text for _, text in blocks] + ([incomplete] if incomplete else [])
        if out:
            print("\n".join(out))
        return
    out, left_blocks, left_messages, trimmed = fitted(blocks, TOTAL_LIMIT - NOTES_ROOM)
    shortened = sum(any(row in text for text in out) for row in cut)
    if shortened or trimmed:
        out.append("-- shortened: %d messages cut at %d characters, %d earlier messages left out of a long thread"
                   % (shortened, MESSAGE_LIMIT, trimmed))
    if left_blocks:
        out.append("-- omitted: %d older blocks (%d messages) over the size limit, latest activity %s"
                   % (left_blocks, left_messages, moment(blocks[-left_blocks][0])))
    if incomplete:
        out.append(incomplete)
    if names.late:
        out.append("-- incomplete: timed out looking up names; some show as ids")
    out.append("-- not covered: attachments and files; replies in threads started before " + day_of(start))
    print("\n".join(out))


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
    reading.add_argument("--full", action="store_true", help="whole messages by thread, for the report")
    reading.add_argument("--blocks", action="store_true", help="whole threads in the format of a source's `review`")
    reading.add_argument("--lookback-days", type=int, default=LOOKBACK_DAYS,
                         help="with --full: how old a thread may be and still show new replies")
    reading.add_argument("--deadline", type=float, help="seconds for the whole read")
    storing = commands.add_parser("set-token")
    resolving = commands.add_parser("resolve")
    resolving.add_argument("names", nargs="+", help='"#channel" or "@user"')
    for command in (reading, storing, resolving):
        command.add_argument("--team", required=True, help="Slack team id")
    args = parser.parse_args(argv)
    if args.command == "read" and not (args.channel or args.dm):
        parser.error("nothing to read: give --channel or --dm")
    try:
        if args.command == "read" and (args.full or args.blocks):
            read_full(args.team, args.since, args.channel, args.dm,
                      args.deadline or (BLOCKS_DEADLINE_SECONDS if args.blocks else FULL_DEADLINE_SECONDS),
                      args.lookback_days, args.blocks)
        elif args.command == "read":
            read(args.team, args.since, args.channel, args.dm, args.deadline or DEADLINE_SECONDS)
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
