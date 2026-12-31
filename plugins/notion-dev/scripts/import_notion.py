#!/usr/bin/env python3
"""One project's tickets from Notion to GitHub, once. `/notion-dev:setup --from-notion` drives it.

  import_notion.py set-token                 the token on stdin, never echoed
  import_notion.py preview --root <main>     reads Notion and says what will be made; writes nothing outside
                    [--map <file>]           this computer. The file: {"<Notion status>": "<one of TARGETS>"}
  import_notion.py run --root <main>         makes the issues; stop and repeat it at any point
  import_notion.py verify --root <main>      compares GitHub with Notion
  import_notion.py finish --root <main>      the new config, the plan out of the briefs, the token deleted

Notion is only read. `preview` saves what it read as the draft (import-draft.json), and `run` makes exactly
that. GitHub is the truth about what is made: every issue ends with a hidden line that names its Notion page,
every comment begins with one, so `run` looks first and writes what is missing. import.json holds what GitHub
does not show yet: the imports it is still working on, and a request whose answer was lost.

Text from Notion reaches GitHub only as request bodies, through notion_text.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import getpass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from urllib.parse import urlencode
import urllib.request

import card
import github as transport
from github import Rejected, Unavailable
import notion_text
from setup_project import audience, moved_config, origin, seen_by, short
import ticket_model as model
from ticket_store import CHILD_LIMIT, TEXT_LIMIT, TYPES, Refused, Store

API = "https://api.notion.com/v1/"
# The newest version whose queries return every property without naming each (2026-12-01 returns the title
# only). https://developers.notion.com/reference/versioning, read 2027-01-01.
NOTION_VERSION = "2026-03-11"
GAP = 0.34              # Notion allows about 3 requests a second
READERS = 4
TOKEN = re.compile(r"(?:ntn|secret)_[A-Za-z0-9_-]{20,200}")
TARGETS = {     # what a Notion status can become, and how the preview says it
    "merged": "merged", "delivered": "delivered", "dropped": "dropped", "started": "can start, with a note that work began",
    "ready": "can start", "open": "can start in an epic, to decide without one", "to-decide": "to decide"}
CLOSED = ("merged", "delivered", "dropped")
STATUS_MAP = {"inProgress": "In Progress", "implemented": "Implemented", "done": "Done", "cancelled": "Cancelled"}
FINISHED = ("done", "delivered", "released", "shipped", "closed", "complete", "completed")
OPEN = ("", "backlog", "not started", "to do", "to-do", "todo", "ready", "open", "planned")
DROPPED = re.compile(r"cancel|won.?t|drop|duplicate|abandon|reject", re.I)
TYPE_MAP = {"feature": "Feature", "bug": "Bug", "improvement": "Improvement", "research": "Research", "internal": "Internal"}
PROPERTIES = {"id": "ID", "status": "Status", "type": "Type", "pr": "PR", "phase": "Phase", "step": "Step",
              "creationDate": "Creation Date", "parentTask": "Parent task", "epicMarker": "Is Epic"}
A_MINUTE, AN_HOUR = 75, 480     # GitHub allows 80 and 500 requests that make content
ROOM = 90               # an open epic keeps ten places free for new tickets
COMMENT_LIMIT = 60000
LOST_LOOKS, LOST_PAUSE = 15, 2  # an import shows within 3 seconds; one that never arrived never does
WAITS = 300             # looks at an import that is still pending
HOLDS = re.compile(r"\b(?:block(?:s|ing)?|hold(?:s|ing)?|stop(?:s|ping)?)\b[^.;]*", re.I)
MENTIONS = re.compile(r"\bnotion\b(?!-dev)", re.I)


def say(text):
    print(text, file=sys.stderr, flush=True)


# ---- the token ----

def token_path():
    return Path(os.path.expanduser("~")) / ".claude" / "notion-dev" / "notion-import.token"


def command(name):
    words = [Path(sys.executable).as_posix(), Path(__file__).resolve().as_posix(), name]
    return " ".join(map(shlex.quote, words))


def read_token():
    try:
        token = token_path().read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        raise Refused("There is no Notion token on this computer yet. Run this in a terminal of your own: " + command("set-token"))
    except (OSError, UnicodeError) as error:
        raise Refused("The Notion token could not be read (%s). Store it again: %s" % (type(error).__name__, command("set-token")))
    if not TOKEN.fullmatch(token):
        raise Refused("The stored Notion token is damaged. Store it again: " + command("set-token"))
    return token


def set_token():
    from slack_source import echoing_terminal
    if sys.stdin.isatty():
        token = getpass.getpass("Notion token (input hidden): ").strip()
    elif echoing_terminal():
        raise Refused("This terminal would show the token. Run this instead, paste the token and press Enter: "
                      "read -rs T && printf '%%s\\n' \"$T\" | %s; unset T" % command("set-token"))
    else:
        token = sys.stdin.readline().strip()
    if not TOKEN.fullmatch(token):
        raise Refused("That is not a Notion token (it starts with ntn_ and has no spaces). Nothing was stored.")
    Notion(token).call("GET", "users/me")
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".notion-")      # created for this user only
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(token + "\n")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass        # Windows has no such bits: there the user profile's own protection holds
        os.replace(temporary, str(path))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print("The token works and is stored for you only. The move deletes it at the end.")


# ---- reading Notion ----

class Notion:
    """GET requests and data source queries, at most three a second over all threads."""

    def __init__(self, token, opener=None):
        from slack_source import OPENER      # follows no redirect, so the token goes nowhere else
        self.token, self.opener = token, opener or OPENER
        self.turn, self.next = threading.Lock(), 0.0

    def _wait(self, pause=0.0):
        """Take the next free turn; `pause`: nobody asks for that many seconds."""
        with self.turn:
            now = time.monotonic()
            self.next = max(now + pause, self.next)
            wait, self.next = self.next - now, self.next + GAP
        if wait > 0:
            time.sleep(wait)

    def call(self, method, path, body=None, **query):
        data = None if body is None else json.dumps(body).encode("utf-8")
        address = API + path + ("?" + urlencode(query) if query else "")
        pause, why = 0.0, ""
        for attempt in range(6):
            self._wait(pause)
            request = urllib.request.Request(address, data=data, method=method, headers={
                "Authorization": "Bearer " + self.token, "Notion-Version": NOTION_VERSION, "Content-Type": "application/json"})
            try:
                with self.opener.open(request, timeout=60) as response:
                    value = json.loads(response.read().decode("utf-8"))
                if isinstance(value, dict):
                    return value
                why = "an unexpected answer"
            except urllib.error.HTTPError as error:
                status, after = error.code, error.headers.get("Retry-After") if error.headers else None
                error.close()
                if status == 401:
                    raise Refused("Notion does not accept the token. Store a new one: " + command("set-token"))
                if status == 403:
                    raise Refused("The Notion token may not read this (%s): give its connection the capabilities to read "
                                  "content and comments." % path.split("/")[0])
                if status == 404:
                    raise Missing("Notion does not show %s to this token: open the ticket database in Notion and add the "
                                  "connection to it." % path)
                if status not in (409, 429) and status < 500:
                    raise Refused("Notion refused a request (%d, %s)." % (status, path.split("/")[0]))
                why, pause = "HTTP %d" % status, float(after) if str(after or "").isdigit() else 2.0 ** attempt
                continue
            except (OSError, ValueError) as error:
                why = type(error).__name__
            pause = 2.0 ** attempt
        raise Unavailable("Notion did not answer (%s). Try again in a few minutes." % why)

    def pages(self, method, path, **given):
        cursor = {}
        while True:
            given_now = dict(given, page_size=100, **cursor)
            found = self.call(method, path, given_now) if method == "POST" else self.call(method, path, **given_now)
            if (found.get("request_status") or {}).get("type") == "incomplete":
                raise Refused("Notion hands over at most 10,000 pages of a database, and this one has more.")
            yield from found["results"]
            if not found.get("has_more"):
                return
            cursor = {"start_cursor": found["next_cursor"]}

    def markdown(self, page):
        """(the page as Markdown, whether some of it is missing). Parts left out are asked for once more."""
        found = self.call("GET", "pages/%s/markdown" % page, markdown_version="v2")
        text, short = found["markdown"], False
        for part in found.get("unknown_block_ids") or []:
            try:
                more = self.call("GET", "pages/%s/markdown" % part, markdown_version="v2")
            except Missing:
                short = True
                continue
            tag = re.compile(r"<unknown [^>]*%s[^>]*/?>(?:</unknown>)?" % part.replace("-", ""))
            text, hits = tag.subn(lambda _: more["markdown"], text)
            short = short or not hits or bool(more.get("truncated"))
        return text, short or bool(found.get("truncated") and not found.get("unknown_block_ids"))


class Missing(Refused):
    pass


def plain(rich):
    """Notion's rich text in a comment, as Markdown."""
    parts = []
    for part in rich or []:
        text, code = part.get("plain_text") or "", (part.get("annotations") or {}).get("code")
        text = "`%s`" % text if code and text.strip() and "`" not in text else text
        parts.append(text + (" (%s)" % part["href"] if str(part.get("href") or "").startswith("http")
                             and part["href"] not in text else ""))
    return "".join(parts)


def value_of(prop):
    """A property as one line, or "" for what says nothing by itself."""
    kind = (prop or {}).get("type")
    given = prop.get(kind) if kind else None
    if kind in ("title", "rich_text"):
        return " ".join("".join(part.get("plain_text") or "" for part in given or []).split())
    if kind in ("select", "status"):
        return (given or {}).get("name") or ""
    if kind == "multi_select":
        return ", ".join(option["name"] for option in given or [])
    if kind == "people":
        return ", ".join(person["name"] for person in given or [] if person.get("name"))
    if kind == "date":
        return " – ".join(filter(None, ((given or {}).get("start"), (given or {}).get("end"))))
    if kind == "unique_id":
        return str((given or {}).get("number") or "")
    if kind == "checkbox":
        return "yes" if given else ""
    if kind in ("number", "url", "email", "phone_number", "created_time"):
        return "" if given is None else ("%g" % given if isinstance(given, float) else str(given))
    return ""


class Source:
    """The project's part of the Notion database, as its config names it."""

    def __init__(self, notion, settings):
        self.notion, self.settings = notion, settings
        self.key = settings["project"]["key"]
        old = settings["ticketSystem"]
        self.names = {name: old.get(name + "Property") or default for name, default in PROPERTIES.items()}
        self.scope = {**(old.get("scopeProperties") or {})}
        self.statuses = {name: (old.get("statusMap") or {}).get(name) or default for name, default in STATUS_MAP.items()}
        self.types = {label.lower(): name for name, label in {**TYPE_MAP, **(old.get("typeMap") or {})}.items() if name in TYPES}
        given = str(old.get("dataSourceId") or "").replace("collection://", "").strip()
        self.sources = [given] if given else [one["id"] for one in notion.call(
            "GET", "databases/" + bare(old["databaseId"]))["data_sources"]]

    def rows(self):
        """The project's pages, oldest first, and how many of the database belong to other projects."""
        rows, others = [], 0
        for source in self.sources:
            for page in self.notion.pages("POST", "data_sources/%s/query" % source):
                if page.get("object") != "page" or page.get("in_trash") or page.get("archived"):
                    continue
                props = page["properties"]
                if any(value_of(props.get(name)) != wanted for name, wanted in self.scope.items()):
                    others += 1
                else:
                    rows.append(self.row(page, props))
        return sorted(rows, key=lambda row: (row["created"], row["page"])), others

    def row(self, page, props):
        get = lambda name: props.get(self.names[name]) or {}
        title = next((value_of(prop) for prop in props.values() if prop.get("type") == "title"), "")
        own = re.match(r"\s*\[?(%s)-([0-9]+)\]?" % re.escape(self.key), title)
        number = re.search(r"[0-9]+$", value_of(get("id")))
        number = int(number.group()) if number else int(own.group(2)) if own else 0
        known = {self.names[name] for name in PROPERTIES if name not in ("phase", "step")} | set(self.scope)
        more = ["%s: %s" % (name, value_of(prop)) for name, prop in props.items() if name not in known
                and prop.get("type") not in ("title", "unique_id", "created_time") and value_of(prop)]
        return {"page": bare(page["id"]), "url": page["url"], "number": number,
                "title": re.sub(r"^(?:\s*\[%s-%d\])+\s*" % (re.escape(self.key), number), "", title).strip(),
                "status": value_of(get("status")), "type": value_of(get("type")).split(", ")[0],
                "parent": bare(((get("parentTask").get("relation") or [{}])[0]).get("id")),
                "epic": get("epicMarker").get("checkbox") is True, "phase": value_of(get("phase")),
                "step": get("step").get("number") or 0, "pr": value_of(get("pr")), "more": more,
                "created": moment(value_of(get("creationDate"))) or moment(page["created_time"]),
                "edited": moment(page["last_edited_time"])}

    def groups(self):
        """{status in lower case: the name of its group in Notion} and the order of the phases."""
        groups, phases = {}, []
        for source in self.sources:
            props = self.notion.call("GET", "data_sources/" + source)["properties"]
            status = props.get(self.names["status"]) or {}
            shown = status.get("status") or {}
            named = {option["id"]: option["name"].lower() for option in shown.get("options") or []}
            for group in shown.get("groups") or []:
                groups.update({named[one]: group["name"].lower() for one in group["option_ids"] if one in named})
            phases += [option["name"] for option in ((props.get(self.names["phase"]) or {}).get("select") or {}).get("options") or []]
        return groups, phases

    def target(self, status, groups):
        """What a status becomes, or "" when nobody can tell."""
        name, mapped = status.lower(), {label.lower(): key for key, label in self.statuses.items()}
        known = {"implemented": "merged", "done": "delivered", "cancelled": "dropped", "inProgress": "started"}.get(mapped.get(name))
        if known:
            return known
        if name == "implemented":
            return "merged"
        group = groups.get(name, "")
        if DROPPED.search(name) and (not group or group.startswith("complete")):
            return "dropped"
        if name in FINISHED or group.startswith("complete"):
            return "delivered"
        if name in ("in progress", "started") or group == "in progress":
            return "started"
        return "open" if name in OPEN or group in ("to-do", "to do", "not started") else ""

    def read(self, row):
        """The text and the comments of a page."""
        row["text"], row["short"] = self.notion.markdown(row["page"])
        row["comments"] = [{"id": bare(one["id"]), "at": moment(one["created_time"]), "text": plain(one.get("rich_text")),
                            "by": (one.get("display_name") or {}).get("resolved_name") or "Somebody"}
                           for one in self.notion.pages("GET", "comments", block_id=row["page"])]
        return row


def bare(ident):
    return str(ident or "").replace("collection://", "").split("?")[0].rstrip("/").split("/")[-1].replace("-", "").lower()[-32:]


def moment(text):
    """An ISO time or date as GitHub writes it, or ""."""
    found = model._when(text) if text else None
    return model._stamp(found) if found else ""


# ---- the briefs ----

def stopped(text):
    """{ticket: the open thread of a brief that stops it}. What only follows "Unblocked by:", or is only
    mentioned, is not stopped."""
    lines, found = text.replace("\r\n", "\n").split("\n"), {}
    start, end = model.region(lines, "## Open threads")
    threads = [one[2:].strip() for one in (model.logical(lines[start + 1:end]) if start is not None else []) if one.startswith("- ")]
    for thread in threads:
        said = re.split(r"\bUnblocked by\b", thread, flags=re.I)[0]
        ended = re.match(r"\*\*\[(%s)\] stopped at" % model.KEY, said)
        keys = [ended.group(1)] if ended else [key for part in HOLDS.findall(said) for key in re.findall(model.KEY, part)]
        for key in keys:
            found.setdefault(key, thread)
    start, end = model.region(lines, "## Next")
    for one in model.logical(lines[start + 1:end]) if start is not None else []:
        for key in re.findall(model.KEY, one) if one.startswith("Blocked:") else ():
            found.setdefault(key, next((t for t in threads if re.search(re.escape(key) + r"\b", t)),
                                       "The epic's brief listed it as blocked, without a reason."))
    return found


def planned(text):
    """The tickets of a brief's `## Next`, in its order."""
    lines = text.replace("\r\n", "\n").split("\n")
    start, end = model.region(lines, "## Next")
    rows = model.logical(lines[start + 1:end]) if start is not None else []
    return [found.group(1) for found in (re.match(r"[0-9]+\. \W*(%s)\b" % model.KEY, row) for row in rows) if found]


def briefs(root):
    """{epic: (path, text)}. A corrected goal in import/<epic>.md goes before the brief's."""
    return {card.epic_key(path): (path, path.read_bytes().decode("utf-8-sig")) for path in card.brief_paths(root)}


def goal_of(text):
    """The `## Goal` section of a brief as the epic's issue has it, or ""."""
    from knowledge import brief_plan_out
    plan = brief_plan_out(text.replace("\r\n", "\n"))[0]
    listed = ["Done when:"] + plan["done_when"] if plan["done_when"] else []
    return notion_text.inert("\n\n".join(filter(None, (plan["goal"].strip(), "\n".join(listed).strip()))))


# ---- the draft ----

def without(body, name):
    """(the body without that section, the section's text or None)."""
    lines, taken, text = body.split("\n"), set(), None
    for found, start, end in model._spans(lines):
        if found.lower() == name.lower():
            taken.update(range(start, end))
            text = "\n".join(filter(None, (text, "\n".join(lines[start + 1:end]).strip())))
    return "\n".join(line for i, line in enumerate(lines) if i not in taken).strip("\n"), text


def renamed(body, name):
    """A heading whose name means something here, while in Notion it was only a heading."""
    lines = body.split("\n")
    for found, start, _ in model._spans(lines):
        if found == name:
            lines[start] = "## %s (from Notion)" % name
    return "\n".join(lines)


def with_rest(text, rest):
    return "\n\n".join(part.strip("\n") for part in (text, rest) if part and part.strip())


def split(text, limit):
    """The text in parts of at most `limit` characters, cut between lines where that is possible."""
    parts = []
    while len(text) > limit:
        at = text.rfind("\n", 1, limit)
        at = at if at > 0 else limit
        parts.append(text[:at])
        text = text[at:].lstrip("\n")
    return parts + [text]


class Draft:
    """Everything the move makes, as plain data; no network."""

    def __init__(self, source, rows, groups, phases, given, brief, fixed, branches, delivers, owner, existing=None):
        self.key, self.delivers, self.owner = source.key, delivers, owner
        self.notes, self.problems, self.stops = [], [], []      # look different; to look at; must be settled first
        self.brief, self.fixed, self.branches, self.phases = brief, fixed, branches, phases
        self.map = {}
        for status in sorted({row["status"] for row in rows}):
            self.map[status] = given.get(status) or source.target(status, groups)
        for name in given:
            if name not in self.map:
                self.problems.append('The map names the status "%s", which no ticket has.' % name)
        unknown = [name for name, target in self.map.items() if not target]
        if unknown:
            self.stops.append("Say what these statuses mean here, in a file for --map: " + ", ".join('"%s"' % n for n in unknown))
        self.number(rows, existing or {})
        self.types, self.by_page = source.types, {row["page"]: row for row in rows}
        self.keys = {row["page"]: row["key"] for row in rows}
        self.rows = {row["key"]: row for row in rows}
        self.place()
        self.items = {row["key"]: self.item(row) for row in rows}
        self.goals()
        self.holds()
        self.order()
        self.waits()
        self.finish()

    def number(self, rows, existing):
        """Every page gets one key of its own; a page that was moved before keeps the one it got."""
        taken, last = set(), max([row["number"] for row in rows] + [int(k.rsplit("-", 1)[1]) for k in existing.values()] + [0])
        for row in rows:
            key = existing.get(row["page"]) or ("%s-%d" % (self.key, row["number"]) if row["number"] else "")
            if not key or key in taken:
                last += 1
                new = "%s-%d" % (self.key, last)
                self.problems.append('"%s" has %s in Notion: it becomes %s.' % (
                    row["title"] or "A page without a title", "the number %s, like another ticket" % key if key else "no number", new))
                key = new
            taken.add(key)
            row["key"] = key

    def place(self):
        """The epic of each ticket."""
        inside = {}
        for key, row in self.rows.items():
            above = self.by_page.get(row["parent"])
            row["in"] = above["key"] if above and above["epic"] and not row["epic"] and above is not row else ""
            if row["in"]:
                inside.setdefault(row["in"], []).append(key)
            elif row["parent"]:
                self.notes.append("%s was under %s in Notion%s: here it stands alone." % (
                    key, above["key"] if above else "a page outside this project",
                    ", which is not an epic" if above and not above["epic"] else ""))
        for epic, keys in inside.items():
            is_open = self.map[self.rows[epic]["status"]] not in CLOSED
            opened = [k for k in keys if self.map[self.rows[k]["status"]] not in CLOSED]
            room = min(CHILD_LIMIT, max(ROOM, len(opened))) if is_open else CHILD_LIMIT
            if len(keys) > room:
                named = set(re.findall(r"\[(%s)\]" % model.KEY, self.goal_text(epic)))
                rank = lambda k: (k not in named, k not in opened, -model._number(k))
                left = sorted(sorted(keys, key=rank)[room:], key=model._number)
                for key in left:
                    self.rows[key]["in"] = ""
                self.notes.append("%s has %d tickets and GitHub allows %d in an epic: %d of them stay outside, each with a "
                                  "line that names the epic (%s)." % (epic, len(keys), CHILD_LIMIT, len(left), short(left)))
                for key in left:
                    self.rows[key]["more"].append("Epic: " + epic)

    def goal_text(self, epic):
        if epic in self.fixed:
            text = self.fixed[epic]
            return goal_of(text if re.search(r"(?m)^## Goal\s*$", text) else "## Goal\n\n" + text)
        return goal_of(self.brief[epic][1]) if epic in self.brief else ""

    def item(self, row):
        key, target = row["key"], self.map[row["status"]] or "open"
        try:
            body, left = notion_text.convert(row["text"], row["url"], self.keys)
        except ValueError as error:
            self.problems.append("%s: %s, so its text comes over as one block of code." % (key, error))
            body, left = "~~~~~~\n%s\n~~~~~~" % row["text"].replace("~~~~~~", "~~~~~"), {}
        if row["short"]:
            self.problems.append("%s: Notion did not hand over its whole text. Compare it with the page: %s" % (key, row["url"]))
        for kind, sentence in (("unknown", "Notion did not hand over %d part(s); the text has a link there"),
                               ("files", "%d file(s) or picture(s) stay in Notion; the text has a link there"),
                               ("pages", "%d page(s) inside it stay in Notion; the text has a link there")):
            if left.get(kind):
                (self.problems if kind == "unknown" else self.notes).append("%s: %s." % (key, sentence % left[kind]))
        # The old plugin's own box above the questions would count as a question.
        body = re.sub(r"(?m)^> .*Unresolved before implementation.*\n?", "", body)
        body = renamed(renamed(body, "On hold"), "Surface" if row["epic"] else "On hold")
        title = " ".join(notion_text.CONTROL_RE.sub("", row["title"]).split())
        if not title:
            title = "A ticket without a title"
            self.problems.append("%s has no title in Notion." % key)
        merged = re.search(r"Merged at\W+(\d{4}-\d\d-\d\d(?:T[\d:]+Z)?)", body)
        closed = moment(merged.group(1)) if merged else ""
        item = {"page": row["page"], "url": row["url"], "key": key, "title": title, "epic": row["epic"], "in": row["in"],
                "status": row["status"], "to": target, "body": body, "labels": [], "closed": target in CLOSED,
                "dropped": target == "dropped", "created": row["created"], "updated": max(row["edited"], row["created"]),
                "closed_at": closed if row["created"] <= closed <= row["edited"] else max(row["edited"], row["created"]),
                "comments": [], "waits_for": [], "order": []}
        item["accepted"] = row["epic"] or target in CLOSED + ("started", "ready") or target == "open" and bool(row["in"])
        kind = self.types.get(row["type"].lower())
        if row["epic"]:
            item["labels"].append("epic")
        elif kind:
            item["labels"].append("type: " + kind)
        elif row["type"]:
            row["more"].append("Type: " + row["type"])
        if target == "delivered" and self.delivers and not row["epic"]:
            item["labels"].append("delivered")
        self.comments(item, row)
        return item

    def comments(self, item, row):
        about = ["Moved from Notion: " + row["url"],
                 "Created %s, last changed %s. Its status there was %s." % (
                     row["created"][:10], row["edited"][:10], row["status"] or "empty")]
        if item["to"] == "started" and not row["epic"]:
            branch = next((name for name in self.branches if name.startswith("ticket/%s-" % item["key"])), "")
            about.append("Work on it had begun." + (" Its branch `%s` is still there." % branch if branch else ""))
        pull = re.match(r"https://github\.com/[\w.-]+/[\w.-]+/pull/[0-9]+", row["pr"])
        if row["pr"] and not pull:
            row["more"].append("Pull request: " + row["pr"])
        if row["more"]:
            about.append(" · ".join(row["more"]))
        add = lambda kind, ident, text, at: item["comments"].append({"kind": kind, "ident": ident, "text": text, "at": at})
        add("import", "page", "\n".join([about[0]] + [notion_text.inert(line) for line in about[1:]]), row["edited"])
        if pull:
            add("pr", "import", "Pull request: " + pull.group(), row["edited"])
        for one in row["comments"]:
            head = "%s wrote on %s:\n\n" % (notion_text.inert(one["by"]), one["at"][:10])
            for part, text in enumerate(split(notion_text.closed(notion_text.inert(one["text"])), COMMENT_LIMIT)):
                add("import", "c-%s%s" % (one["id"], "-%d" % part if part else ""), head + text, one["at"])

    def goals(self):
        """An epic's issue: the goal from the brief, then its page without what other places hold now."""
        for key, item in self.items.items():
            if not item["epic"]:
                continue
            body, log = without(item["body"], "Resolution Log")
            body, tasks = without(body, "Tasks")
            kept = [line for line in (tasks or "").split("\n")
                    if line.strip() and not re.match(r"\s*[-*] (?:\[[ xX]\] )?\[?%s\b|\W*Snapshot as of|\s*>?\s*-{3,}\s*$" % model.KEY, line)]
            if kept:
                body = with_rest(body, "## Tasks\n\n" + "\n".join(kept))
            goal = self.goal_text(key)
            if goal:
                body = with_rest("## Goal\n\n" + goal, renamed(body, "Goal"))
            item["body"] = body
            entries = [part.strip().rstrip("-").strip() for part in re.split(r"(?m)^(?=#{3,4} )", log or "")]
            for number, entry in enumerate(filter(None, entries), 1):
                dated = re.search(r"\d{4}-\d\d-\d\d(?:T[\d:]+Z)?", entry.split("\n")[0])
                for part, text in enumerate(split(entry, COMMENT_LIMIT)):
                    item["comments"].append({"kind": "epic-log", "ident": "notion-%d%s" % (number, "-%d" % part if part else ""),
                                             "text": text, "at": dated and moment(dated.group()) or item["updated"]})

    def holds(self):
        for epic, (_, text) in sorted(self.brief.items()):
            if epic not in self.items or self.items[epic]["closed"]:
                continue
            for key, thread in stopped(text).items():
                item = self.items.get(key)
                if item and not item["closed"] and not item["epic"] and "on hold" not in item["labels"]:
                    item["labels"].append("on hold")
                    item["hold"] = notion_text.inert(" ".join(thread.split()))

    def order(self):
        """Closed tickets first, then the brief's own order, then phase, step and number."""
        for epic, item in self.items.items():
            named = planned(self.brief[epic][1]) if epic in self.brief else []

            def rank(key):
                row, other = self.rows[key], self.items[key]
                phase = self.phases.index(row["phase"]) if row["phase"] in self.phases else len(self.phases)
                place = named.index(key) if key in named else len(named)
                return (not other["closed"], place if not other["closed"] else 0, phase, row["step"], model._number(key))
            item["order"] = sorted((k for k, r in self.rows.items() if r["in"] == epic), key=rank) if item["epic"] else []

    def waits(self):
        """"Blocked by" becomes links. A line that names no ticket of this project stays in the text."""
        for key, item in self.items.items():
            body, text = without(item["body"], "Blocked by")
            kept = []
            for line in (text or "").split("\n"):
                there = re.findall(r"\b%s-[0-9]+\b" % re.escape(self.key), line)[:1]
                if there and there[0] in self.items and there[0] != key:
                    item["waits_for"] += [k for k in there if k not in item["waits_for"]]
                elif line.strip(" -*>"):
                    kept.append(line)
            if text is None:
                continue
            item["body"] = with_rest(body, "## Blocked by\n\n" + "\n".join(kept)) if kept else body
            if kept:
                self.problems.append('%s: a line under "Blocked by" names no ticket here and stays in the text: "%s"' % (
                    key, " ".join(kept[0].split())[:80]))
        for key in sorted(self.items, key=model._number):
            for other in list(self.items[key]["waits_for"]):
                if self.reaches(other, key):
                    self.items[key]["waits_for"].remove(other)
                    self.problems.append("%s and %s wait for each other: only %s waits for %s here." % (key, other, other, key))

    def reaches(self, start, end):
        seen, waiting = set(), [start]
        while waiting:
            key = waiting.pop()
            if key == end:
                return True
            if key not in seen:
                seen.add(key)
                waiting += self.items[key]["waits_for"]
        return False

    def finish(self):
        """The hold, the length, the hidden line, and what the goals look like when all is there."""
        for key, item in self.items.items():
            hold = item.pop("hold", "")
            mark = model.marker("create", "notion-" + item["page"])
            room = TEXT_LIMIT - len(mark) - len(hold) - 500
            body, *rest = split(re.sub(r"(?:\n\s*-{3,}\s*)+$", "", item["body"]).strip("\n"), room)
            if rest:
                body = notion_text.closed(body) + "\n\nThe rest of this text is in the comments, because it is too long for GitHub."
                self.notes.append("%s: its text is longer than GitHub takes; the rest is in its comments." % key)
                for number, text in enumerate(split("\n".join(rest), COMMENT_LIMIT), 1):
                    item["comments"].append({"kind": "import", "ident": "rest-%d" % number, "text": text, "at": item["updated"]})
            if hold:
                body = model.with_section(body, "On hold", hold)
            item["body"] = with_rest(body, mark)
        board = self.board()
        for epic in board["epics"]:
            item = self.items[epic["key"]]
            if item["closed"]:
                inside = [k for k in item["order"] if not self.items[k]["closed"]]
                if inside:
                    self.problems.append("%s is closed in Notion and still has open tickets: %s." % (epic["key"], short(inside)))
                continue
            children = [t for t in board["tickets"] if t["epic"] == epic["key"]]
            goal = model.goal(item["body"], children)
            where = "import/%s.md" % epic["key"] if epic["key"] in self.fixed else (
                self.brief[epic["key"]][0].name if epic["key"] in self.brief else "its page in Notion")
            for error in goal["errors"]:
                self.problems.append('%s, "Done when" in %s: a line that cannot be read, so the epic never counts as met: %s' % (
                    epic["key"], where, error.split(": ", 1)[-1]))
            for line in goal["done_when"]:
                child = next((t for t in children if t["key"] == line["key"]), None)
                if line["kind"] == "ticket" and (not child or child["stage"] == "dropped"):
                    self.problems.append('%s, "Done when" in %s: %s %s, so its line is never met.' % (
                        epic["key"], where, line["key"], "is dropped" if child else "is not a ticket of this epic"))

    def nodes(self):
        """The issues as GitHub will show them, so that the ticket model itself says what they are."""
        numbers = {key: i for i, key in enumerate(creation_order(self.items), 1)}
        state = lambda item: {"state": "CLOSED" if item["closed"] else "OPEN",
                              "stateReason": ("NOT_PLANNED" if item["dropped"] else "COMPLETED") if item["closed"] else None}
        me = {"login": self.owner}
        return [dict(state(item), number=numbers[key], databaseId=numbers[key], title=titled(item), body=item["body"], url="", author=me,
                     createdAt=item["created"], updatedAt=item["updated"], closedAt=item["closed_at"] if item["closed"] else None,
                     labels={"nodes": [{"name": name} for name in item["labels"]]}, milestone=None,
                     parent={"number": numbers[item["in"]]} if item["in"] else None,
                     subIssues={"nodes": [{"number": numbers[k]} for k in item["order"]]},
                     blockedBy={"nodes": [dict(state(self.items[k]), number=numbers[k], title=titled(self.items[k]))
                                          for k in item["waits_for"]]},
                     comments={"pageInfo": {"hasNextPage": False}, "nodes": [
                         {"databaseId": n, "author": me, "editor": None, "body": text, "createdAt": at, "updatedAt": at}
                         for n, (_, text, at) in enumerate(comments_of(item))]}) for key, item in self.items.items()]

    def board(self):
        settings = {"repo": "a/b", "owner": self.owner, "delivers": self.delivers, "key": self.key}
        now = datetime.now(timezone.utc)
        return model.board(model.parse(self.nodes(), {}, settings, {"machine": "", "checkout": ""}, now), {}, now)


def titled(item):
    return "[%s] %s" % (item["key"], item["title"])


def comments_of(item, now=""):
    """[((kind, id), text with its hidden line, time)] of an issue; the owner's acceptance comes last."""
    made = [((c["kind"], c["ident"]), model.marker(c["kind"], c["ident"]) + "\n" + c["text"], c["at"]) for c in item["comments"]]
    if item["accepted"]:
        wanted = model.fingerprint(titled(item), item["body"])
        made.append((("accept", wanted), model.marker("accept", wanted) + "\nAccepted.", now or item["updated"]))
    return made


def creation_order(items):
    """By number, but an epic comes before its first ticket."""
    done = []
    for key in sorted(items, key=model._number):
        for one in (items[key]["in"], key):
            if one and one not in done:
                done.append(one)
    return done


# ---- what stands in the way ----

def paths(root):
    folder = Path(root) / ".claude/notion-dev"
    return folder / "import-draft.json", folder / "import.json", folder / "import"


def save(path, value):
    from runtime import atomic_json
    from workflow import local_dir
    local_dir(path.parents[2])
    atomic_json(path, value)


def runs(root):
    """(runs that are live here, those that stopped), each as a sentence."""
    now, live, still = datetime.now(timezone.utc), [], []
    for item in card.inflight(root, now)["items"]:
        name = item.get("ticket") or item.get("epic")
        if str(item.get("note") or "").startswith("running in"):
            live.append(name)
        elif item["kind"] in ("ticket-run", "epic-run"):
            still.append(name)
    return live, still


def must_be_quiet(root):
    live, _ = runs(root)
    if live:
        raise Refused("%s is being worked on in this checkout right now: let that finish, or stop it, before the move." % short(live))


def old_config(root):
    settings = card.config(root)
    if not card.dictionary(settings.get("ticketSystem")).get("databaseId"):
        raise Refused("This project's tickets are on GitHub already." if settings.get("tickets") else
                      "This project has no tickets in Notion: run /notion-dev:setup.")
    return settings


def page_of(node, viewer):
    """The Notion page an issue was made from, if the signed-in login made it."""
    mark = re.search(r"(?m)^<!-- notion-dev:create notion-([0-9a-f]{32}) -->\s*$", node.get("body") or "")
    return mark.group(1) if mark and ((node.get("author") or {}).get("login") or "").lower() == viewer.lower() else ""


def made_of(nodes, viewer):
    """{page: issue number}; the older one where a page has two."""
    found = {}
    for number in sorted(nodes, reverse=True):
        page = page_of(nodes[number], viewer)
        if page:
            found[page] = number
    return found


# ---- preview ----

def preview(root, given=None, repo="", owner="", delivers=None, token=None, notion=None):
    root = Path(root)
    must_be_quiet(root)
    settings, (draft_path, state_path, fixes) = old_config(root), paths(root)
    before = card.read_object(draft_path) or {}
    repo = repo or before.get("repo") or origin(root)
    if not repo:
        raise Refused("Which repository on GitHub? This checkout has no `origin` there: name it with --repo owner/name.")
    github = transport.GitHub(repo, root)
    viewer = github.viewer()
    owner = owner or before.get("owner") or viewer
    given = before.get("given") or {} if given is None else given
    wrong = [name for name, target in given.items() if target not in TARGETS]
    if wrong:
        raise Refused("The map gives %s a meaning that does not exist: use one of %s." % (short(wrong), ", ".join(TARGETS)))
    visibility, people = audience(github)
    source = Source(notion or Notion(token or read_token()), settings)
    say("Reading the list of tickets in Notion…")
    rows, others = source.rows()
    groups, phases = source.groups()
    done = []
    with ThreadPoolExecutor(READERS) as pool:
        for row in pool.map(source.read, rows):
            done.append(row)
            if len(done) % 20 == 0 or len(done) == len(rows):
                say("Read %d of %d tickets" % (len(done), len(rows)))
    guess = any(row["status"].lower() in ("delivered", "released", "shipped") for row in rows)
    delivers = before.get("delivers", guess) if delivers is None else delivers
    nodes, tickets = Store(root, github, tickets={"repo": repo, "owner": owner, "delivers": delivers}).everything()
    made = made_of(nodes, viewer)
    existing = {page: next(t["key"] for t in tickets if t["number"] == number) for page, number in made.items()}
    branches = [name.split("origin/", 1)[-1] for name in card.git(
        ["for-each-ref", "--format=%(refname:short)", "refs/heads/ticket/", "refs/remotes/origin/ticket/"], root)[1].split("\n")]
    fixed = {path.stem: path.read_text(encoding="utf-8-sig") for path in sorted(fixes.glob("*.md"))} if fixes.is_dir() else {}
    draft = Draft(source, done, groups, phases, given, briefs(root), fixed, branches, delivers, owner,
                  {page: key for page, key in existing.items() if key})
    for ticket in tickets:
        if ticket["key"] in draft.items and ticket["number"] not in made.values():
            draft.stops.append("The repository has an issue [%s] already, which this move did not make: %s" % (ticket["key"], ticket["url"]))
    for key, item in draft.items.items():
        node = nodes.get(made.get(item["page"]))
        if node and node["body"].replace("\r\n", "\n").strip() != item["body"].strip():
            draft.problems.append("%s is on GitHub already, with another text than it would get now. GitHub's stays: compare it "
                                  "with %s" % (key, item["url"]))
    if not github.rest("GET", "").get("has_issues", True):
        draft.stops.append("Issues are switched off in %s: switch them on in its settings." % repo)
    if viewer.lower() != owner.lower():
        draft.stops.append("`gh` is signed in as %s, but the owner is %s: only the owner can move the tickets." % (viewer, owner))
    _, still = runs(root)
    draft.problems += ["%s has an unfinished run here. Its branch stays: `/notion-dev:work %s` goes on after the move, or says "
                       "what is in the way." % (name, name) for name in still]
    branch = card.dictionary(settings.get("git")).get("prTargetBranch") or card.dictionary(settings.get("git")).get("baseBranch") or "main"
    card.git(["fetch", "-q", "origin", branch], root)
    ok, behind, _ = card.git(["rev-list", "--count", "HEAD..origin/" + branch], root)
    if ok and behind != "0":
        draft.problems.append("This checkout is %s commits behind origin/%s, so the epic briefs may be old: pull, then look again." % (behind, branch))
    save(draft_path, {"version": 1, "repo": repo, "owner": owner, "delivers": delivers, "given": given, "read": model._stamp(
        datetime.now(timezone.utc)), "stops": draft.stops, "items": draft.items})
    state = card.read_object(state_path)
    if state:                   # a page that is new since then is still to be made
        save(state_path, dict(state, done="", verified=""))
    return "\n".join(summary(draft, seen_by(repo, visibility, people), visibility, others, len(made)))


STAGES = (("in-progress", "In progress"), ("can-start", "Can start"), ("blocked", "Blocked by another ticket"), ("on-hold", "On hold"),
          ("needs-detail", "Needs detail: it has open questions"), ("to-decide", "To decide: it starts only when you accept it"),
          ("merged", "Merged, not delivered"), ("delivered", "Delivered"), ("done", "Done"), ("dropped", "Dropped"))


def summary(draft, seen, visibility, others, made):
    board = draft.board()
    tickets = [t for t in board["tickets"] if not t["is_epic"]]
    out = ["%d tickets and %d epics come from Notion. Nothing was written to GitHub yet." % (len(tickets), len(board["epics"])), seen]
    if made:
        out.append("%d of them are there already from an earlier run and keep the text they have." % made)
    if others:
        out.append("%d page(s) of the database belong to other projects and stay out." % others)
    out += ["", "WHERE THE TICKETS LAND"]
    for stage, name in STAGES:
        keys = [t["key"] for t in tickets if t["stage"] == stage]
        if keys:
            out.append("  %4d  %s%s" % (len(keys), name, ": " + short(keys, 12) if stage in ("to-decide", "needs-detail") else ""))
    out += ["", "HOW EACH NOTION STATUS IS READ" + ("" if draft.delivers else " (this project does not deliver, so merged and delivered are both done)")]
    for status, target in draft.map.items():
        count = sum(1 for item in draft.items.values() if item["status"] == status)
        out.append("  %4d  %s → %s" % (count, status or "(empty)", TARGETS.get(target, "?")))
    out += ["", "EPICS"]
    for epic in board["epics"]:
        key = epic["key"]
        goal = ("goal corrected by you" if key in draft.fixed else "goal from its brief" if key in draft.brief else "no brief") + (
            ", %d lines under Done when" % len(epic["done_when"]) if epic["done_when"] else ", no Done when list")
        out.append("  %s %s: %d of %d done, %s%s" % (key, card.clean(epic["title"], 80), epic["done"], epic["total"], goal,
                                                    "" if epic["stage"] == "open" else ", closed"))
    held = [(key, t["hold"]) for t in tickets if t["hold"] for key in (t["key"],)]
    parts = [("ON HOLD, BECAUSE A BRIEF SAYS WHAT STOPS THEM", ["%s: %s" % (key, " ".join(hold.split())) for key, hold in held]),
             ("WHAT WILL LOOK DIFFERENT", ["Written by `gh`'s login, with the real author and date in the text. Comments that hang on "
                                           "a line of the text, or were resolved, stay in Notion."] + draft.notes),
             ("PLEASE LOOK AT", draft.problems), ("THIS HAS TO BE SETTLED FIRST", draft.stops)]
    if visibility == "public":
        parts[-1][1].append("The repository is public. Go on only if everybody may read the tickets.")
    for title, lines in parts:
        if lines:
            out += ["", title] + ["  - " + card.clean(line, 400) for line in lines]
    return out


# ---- run ----

class Pace:
    """Keeps under GitHub's limits for requests that make content."""

    def __init__(self):
        self.times = []

    def __call__(self):
        for count, span in ((A_MINUTE, 60), (AN_HOUR, 3600)):
            if len(self.times) >= count:
                wait = span - (time.monotonic() - self.times[-count])
                if wait > 0:
                    if wait > 90:
                        say("GitHub takes about 500 of these an hour: going on in %d minutes." % (wait / 60 + 1))
                    time.sleep(wait)
        self.times.append(time.monotonic())


class Move:
    def __init__(self, root, public_ok=False):
        self.root = Path(root)
        self.draft_path, self.state_path, self.fixes = paths(root)
        self.settings = old_config(root)
        self.draft = card.read_object(self.draft_path)
        if not self.draft:
            raise Refused("There is no preview yet: run `preview` first.")
        self.items, self.public_ok = self.draft["items"], public_ok
        self.github = transport.GitHub(self.draft["repo"], self.root)
        self.store = Store(self.root, self.github, tickets={name: self.draft[name] for name in ("repo", "owner", "delivers")})
        self.state = card.read_object(self.state_path) or {}
        if self.state.get("repo") != self.draft["repo"]:
            self.state = {"version": 1, "repo": self.draft["repo"], "pages": {}, "plain": False, "done": "", "verified": ""}
        self.pages, self.pace, self.failed = self.state["pages"], Pace(), {}

    def save(self):
        save(self.state_path, self.state)

    def check(self):
        """Everything that must be so before the first write."""
        must_be_quiet(self.root)
        if self.draft["stops"]:
            raise Refused("The preview names what has to be settled first: " + self.draft["stops"][0])
        self.viewer = self.github.viewer()
        if self.viewer.lower() != self.draft["owner"].lower():
            raise Refused("`gh` is signed in as %s, but %s owns the tickets: sign in with `gh auth login` first." % (
                self.viewer, self.draft["owner"]))
        if self.github.visibility() == "public" and not self.public_ok:
            raise Refused("%s is public, so everybody could read the tickets. Nothing was written." % self.draft["repo"])

    def look(self):
        self.nodes, self.tickets = self.store.everything()
        self.made = made_of(self.nodes, self.viewer)

    def write(self, method, path, body):
        """One change, within the limits. A limit GitHub names is waited for: the request was not taken."""
        while True:
            self.pace()
            try:
                return self.github.rest(method, path, body)
            except Unavailable as error:
                left = (error.until - datetime.now(timezone.utc)).total_seconds() + 2 if error.until else 0
                if not 0 < left < 3900:
                    raise
                say("GitHub asks for a break until %s; going on then." % error.until.astimezone().strftime("%H:%M"))
                time.sleep(left)

    def run(self):
        self.check()
        if self.state["done"]:
            return "All %d tickets and epics are there already." % len(self.items)
        for attempt in range(3):        # every pass looks first, so it is safe after a lost answer
            try:
                self.failed = {}
                self.look()
                foreign = [t for t in self.tickets if t["key"] in self.items and page_of(
                    self.nodes[t["number"]], self.viewer) != self.items[t["key"]]["page"]]
                if foreign:
                    raise Refused("The repository has an issue [%s] that this move did not make: %s" % (foreign[0]["key"], foreign[0]["url"]))
                self.create()
                self.collect()
                self.look()
                self.dress()
                break
            except transport.Broken as error:
                if attempt == 2:
                    raise
                say("%s. Looking again in a moment." % error)
                time.sleep(5)
        if self.failed:
            raise Refused("%d of %d are not complete:\n%s\nRun it again: what is there is not made twice." % (
                len(self.failed), len(self.items), "\n".join("  - %s: %s" % one for one in sorted(self.failed.items(), key=lambda f: model._number(f[0])))))
        self.state["done"] = model._stamp(datetime.now(timezone.utc))
        self.save()
        return "All %d tickets and epics are on GitHub." % len(self.items)

    # -- issues --

    def create(self):
        order = creation_order(self.items)
        for count, key in enumerate(order, 1):
            item = self.items[key]
            page = self.pages.setdefault(item["page"], {})
            if item["page"] in self.made:
                page["number"] = self.made[item["page"]]
            elif page.get("number") and not self.gone(page["number"]) or page.get("import"):
                pass
            elif not page.get("asked") or not self.arrived(item, page):
                self.ask(item, page)
            if count % 20 == 0 or count == len(order):
                say("Sent %d of %d to GitHub" % (count, len(order)))

    def gone(self, number):
        try:
            self.github.rest("GET", "issues/%d" % number)
        except Rejected as error:
            if error.status in (404, 410):
                return True
            raise
        return False

    def arrived(self, item, page):
        """Whether a request whose answer was lost made its issue after all."""
        for _ in range(LOST_LOOKS):
            self.look()
            if item["page"] in self.made:
                page["number"] = self.made[item["page"]]
                self.save()
                return True
            time.sleep(LOST_PAUSE)
        page.clear()
        return False

    def ask(self, item, page):
        page.clear()
        page["asked"] = model._stamp(datetime.now(timezone.utc))
        self.save()
        try:
            if not self.state["plain"]:
                try:
                    page["import"] = self.write("POST", "import/issues", self.packet(item))["id"]
                except Rejected as error:
                    if error.status not in (404, 410, 415):
                        raise
                    say("GitHub's import is not available, so the issues are made one by one, with the old dates in their text.")
                    self.state["plain"] = True
            if self.state["plain"]:
                page["number"] = self.write("POST", "issues", {
                    "title": titled(item), "body": item["body"], "labels": item["labels"]})["number"]
            del page["asked"]
        except Rejected as error:
            page.clear()
            self.failed[item["key"]] = "GitHub refused it: " + error.message
        except Unavailable as error:
            if not isinstance(error, transport.Broken):
                page.clear()        # refused before it was read
            raise
        finally:
            self.save()

    def packet(self, item):
        issue = {"title": titled(item), "body": item["body"], "labels": item["labels"], "created_at": item["created"],
                 "updated_at": item["updated"], "closed": item["closed"]}
        if item["closed"]:
            issue["closed_at"] = item["closed_at"]
        comments, size = [], len(item["body"])
        for _, text, at in comments_of(item, model._stamp(datetime.now(timezone.utc))):
            size += len(text)
            if size > 200000:       # a request may have one megabyte; `dress` adds the others
                break
            comments.append({"created_at": at, "body": text})
        return {"issue": issue, "comments": comments}

    def collect(self):
        """Wait for the imports GitHub is still working on."""
        keys = {item["page"]: key for key, item in self.items.items()}
        for turn in range(WAITS):
            waiting = [(page, entry) for page, entry in self.pages.items() if entry.get("import") and page in keys]
            if not waiting:
                return
            if turn:
                time.sleep(1)
            with ThreadPoolExecutor(READERS) as pool:
                found = list(pool.map(lambda one: self.imported(one[1]["import"]), waiting))
            for (page, entry), (status, number, why) in zip(waiting, found):
                if status == "imported":
                    entry.clear()
                    entry["number"] = number
                elif status == "failed":
                    entry.clear()
                    self.failed[keys[page]] = "GitHub could not import it" + why
            self.save()
        for page, entry in self.pages.items():
            if entry.get("import") and page in keys:
                self.failed[keys[page]] = "GitHub is still working on it"

    def imported(self, ident):
        try:
            answer = self.github.rest("GET", "import/issues/%d" % ident)
        except Rejected as error:
            return "failed", 0, " (%s)" % error.message
        number = int(answer["issue_url"].rsplit("/", 1)[1]) if answer["status"] == "imported" else 0
        errors = ["%s %s" % (e.get("field") or "", e.get("code") or "") for e in answer.get("errors") or []]
        return answer["status"], number, " (%s)" % "; ".join(e.strip() for e in errors) if errors else ""

    # -- what an issue still lacks --

    def dress(self):
        for _ in range(5):      # GitHub's list can be a moment behind
            missing = [item for key, item in self.items.items() if item["page"] not in self.made and key not in self.failed]
            if not missing:
                break
            time.sleep(LOST_PAUSE)
            self.look()
        for item in missing:
            self.failed[item["key"]] = "GitHub made it but does not show it yet"
        order = [key for key in creation_order(self.items) if self.items[key]["page"] in self.made]
        for count, key in enumerate(order, 1):
            for part in (self.comments, self.close, self.children, self.blockers):
                try:
                    part(self.items[key], self.nodes[self.made[self.items[key]["page"]]])
                except Rejected as error:
                    self.failed[key] = "GitHub refused a part of it: " + error.message
            if count % 20 == 0 or count == len(order):
                say("Checked and linked %d of %d" % (count, len(order)))

    def number(self, key):
        return self.made.get(self.items[key]["page"])

    def comments(self, item, node):
        there = {model.marked(c["body"]) for c in node["comments"]["nodes"]
                 if ((c["author"] or {}).get("login") or "").lower() == self.viewer.lower()}
        given = any(kind == "accept" for kind, _ in there)      # changed since, or taken back: the owner's
        for mark, text, _ in comments_of(item):
            if mark not in there and not (mark[0] == "accept" and given):
                self.write("POST", "issues/%d/comments" % node["number"], {"body": text})

    def close(self, item, node):
        reason = "not_planned" if item["dropped"] else "completed"
        if item["closed"] and (node["state"] != "CLOSED" or item["dropped"] and node["stateReason"] != "NOT_PLANNED"):
            self.write("PATCH", "issues/%d" % node["number"], {"state": "closed", "state_reason": reason})

    def children(self, item, node):
        """The tickets of an epic, in its order. One that somebody has put elsewhere stays there."""
        wanted = [self.number(key) for key in item["order"] if self.number(key)]
        there = [child["number"] for child in node["subIssues"]["nodes"]]
        for number in wanted:
            if number not in there and not self.nodes[number]["parent"]:
                self.write("POST", "issues/%d/sub_issues" % node["number"], {"sub_issue_id": self.nodes[number]["databaseId"]})
                there.append(number)
        wanted = [number for number in wanted if number in there]
        ours = [number for number in there if number in wanted]
        for at in range(1, len(wanted)):
            if ours.index(wanted[at]) != ours.index(wanted[at - 1]) + 1:
                self.write("PATCH", "issues/%d/sub_issues/priority" % node["number"], {
                    "sub_issue_id": self.nodes[wanted[at]]["databaseId"], "after_id": self.nodes[wanted[at - 1]]["databaseId"]})
                ours.remove(wanted[at])
                ours.insert(ours.index(wanted[at - 1]) + 1, wanted[at])

    def blockers(self, item, node):
        there = {blocker["number"] for blocker in node["blockedBy"]["nodes"]}
        for number in filter(None, map(self.number, item["waits_for"])):
            if number not in there:
                self.write("POST", "issues/%d/dependencies/blocked_by" % node["number"], {"issue_id": self.nodes[number]["databaseId"]})

    # ---- verify ----

    def verify(self, notion=None):
        """(the lines to show, whether all is equal)."""
        self.viewer = self.github.viewer()
        rows, _ = Source(notion or Notion(read_token()), self.settings).rows()
        self.look()
        tickets, wrong = {t["number"]: t for t in self.tickets}, []
        pages = [page_of(node, self.viewer) for node in self.nodes.values()]
        ours = [page for page in pages if page]
        if len(ours) != len(rows):
            wrong.append("Notion has %d tickets and epics, GitHub has %d of them." % (len(rows), len(ours)))
        drafted = {item["page"]: item for item in self.items.values()}
        for row in rows:
            if row["page"] not in drafted:
                wrong.append('"%s" is new in Notion since the preview: %s' % (card.clean(row["title"], 80), row["url"]))
            elif row["edited"] > self.draft["read"]:
                wrong.append("%s was changed in Notion after the preview: %s" % (drafted[row["page"]]["key"], row["url"]))
        for key in creation_order(self.items):
            item = self.items[key]
            if ours.count(item["page"]) > 1:
                numbers = [n for n in sorted(self.nodes) if page_of(self.nodes[n], self.viewer) == item["page"]]
                wrong.append("%s is there twice: delete %s on GitHub." % (key, ", ".join(self.nodes[n]["url"] for n in numbers[1:])))
            if item["page"] not in self.made:
                wrong.append("%s is missing on GitHub." % key)
                continue
            node = self.nodes[self.made[item["page"]]]
            ticket = tickets[node["number"]]
            waits, bodies = {blocker["key"] for blocker in ticket["waits_for"]}, [c["body"] for c in node["comments"]["nodes"]]
            lost = [k for k in item["waits_for"] if k not in waits]
            for bad, text in ((ticket["key"] != key, "has the number %s on GitHub" % (ticket["key"] or "(none)")),
                              (ticket["epic"] != item["in"], "is in %s, not in %s" % (ticket["epic"] or "no epic", item["in"] or "no epic")),
                              (lost, "does not wait for %s" % ", ".join(lost)),
                              (not any(item["url"] in body for body in bodies), "has lost its link to Notion"),
                              (ticket["open"] == item["closed"], "is %s on GitHub" % ("open" if ticket["open"] else "closed")),
                              (item["accepted"] and ticket["accepted"] != "yes", "is not accepted as it stands")):
                if bad:
                    wrong.append("%s %s." % (key, text))
        self.state["verified"] = "" if wrong else model._stamp(datetime.now(timezone.utc))
        self.save()
        head = "Notion: %d. GitHub: %d." % (len(rows), len(ours))
        return ([head, "Every number, epic, link and acceptance is as it should be."] if not wrong else
                [head, "Different:"] + ["  - " + line for line in wrong]), not wrong


# ---- finish ----

def mentions(root):
    """Files of the project that still speak of Notion; the knowledge bundle is history and only counted."""
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True).stdout.decode("utf-8", "replace")
    folder = (card.dictionary(card.config(root).get("knowledge")).get("dir") or "knowledge").rstrip("/") + "/"
    files, history = [], 0
    for name in filter(None, listed.split("\0")):
        path = Path(root) / name
        try:
            text = path.read_text(encoding="utf-8") if path.stat().st_size < 1000000 else ""
        except (OSError, ValueError):
            continue
        if MENTIONS.search(text):
            if name.startswith(folder):
                history += 1
            else:
                files.append(name)
    return files, history


def finish(root, anyway=False):
    """Safe to repeat: the config is written after the briefs, and the token goes last."""
    import primary_sync
    from knowledge import brief_plan_out
    from runtime import atomic_json
    root = Path(root)
    draft_path, state_path, fixes = paths(root)
    out = []
    if card.config(root).get("ticketSystem"):
        move = Move(root)
        if not move.state["done"]:
            raise Refused("The move is not finished: run `run` first.")
        if not move.state["verified"] and not anyway:
            raise Refused("GitHub was not compared with Notion yet, or differs: run `verify` first.")
        session = "setup-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + os.urandom(2).hex()
        taken = primary_sync.take(root, session, "setup", wait=60)
        if not taken["taken"]:
            raise Refused("The main checkout is not ready: %s. Nothing was changed; settle that and run `finish` again." % taken["cause"])
        try:
            for path in card.brief_paths(root):
                text = path.read_bytes().decode("utf-8")
                left = brief_plan_out(text)[1]
                name = path.relative_to(root).as_posix()
                if card.epic_key(path) not in move.items:
                    out.append("%s stays as it is: its epic was not moved." % name)
                elif left != text:
                    path.write_bytes(left.encode("utf-8"))
                    out.append("%s: the goal and the plan are on GitHub now." % name)
            config = root / ".claude/notion-dev.config.json"
            atomic_json(config, moved_config(card.config(root), move.store.settings))
            out.append(".claude/notion-dev.config.json: the Notion settings are gone, the tickets are in %s." % move.draft["repo"])
            card.publish(root)
        finally:
            primary_sync.release(root, session)
    elif not card.config(root).get("tickets"):
        raise Refused("This project is not set up: run /notion-dev:setup.")
    if token_path().exists():
        token_path().unlink()
        out.append("The Notion token is deleted here. Delete its connection in Notion too.")
    if draft_path.exists():
        draft_path.unlink()
    shutil.rmtree(str(fixes), ignore_errors=True)
    files, history = mentions(root)
    if files:
        out += ["These files still mention Notion:"] + ["  - " + name for name in files]
    if history:
        out.append("%d files of the knowledge bundle mention it too: that is history and can stay." % history)
    return out


def main(argv=None):
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("set-token")
    for name in ("preview", "run", "verify", "finish"):
        one = commands.add_parser(name)
        one.add_argument("--root", required=True, help="the project's main checkout")
        if name == "preview":
            one.add_argument("--map", help="a JSON file: Notion status -> " + ", ".join(TARGETS))
            one.add_argument("--repo", default="", help="owner/name; default: this checkout's origin")
            one.add_argument("--owner", default="", help="the GitHub login that accepts tickets; default: gh's")
            one.add_argument("--delivers", choices=("yes", "no"), help="whether merged work is delivered in releases")
        if name == "run":
            one.add_argument("--public-ok", action="store_true", help="the owner said that everybody may read the tickets")
        if name == "finish":
            one.add_argument("--anyway", action="store_true", help="the owner accepted what `verify` found")
    args = parser.parse_args(argv)
    try:
        if args.command == "set-token":
            set_token()
        elif args.command == "preview":
            given = json.loads(Path(args.map).read_text(encoding="utf-8-sig")) if args.map else None
            if given is not None and not isinstance(given, dict):
                raise Refused("The map is a JSON object: Notion status -> meaning.")
            print(preview(args.root, given, args.repo, args.owner, None if args.delivers is None else args.delivers == "yes"))
        elif args.command == "run":
            print(Move(args.root, args.public_ok).run())
        elif args.command == "verify":
            lines, equal = Move(args.root).verify()
            print("\n".join(lines))
            return 0 if equal else 1
        else:
            print("\n".join(finish(args.root, args.anyway)))
    except Unavailable as error:
        print("%s\nRun it again: it goes on where it stopped." % error, file=sys.stderr)
        return 2
    except (Refused, Rejected, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
