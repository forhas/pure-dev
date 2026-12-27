#!/usr/bin/env python3
"""The on-disk ticket list the project card reads (design 2026-12-27-project-card §6).

  tickets.py hook                    PostToolUse on the Notion MCP: the hook payload on stdin
  tickets.py show --root <checkout>  print the list

`<main checkout>/.claude/notion-dev/tickets.json` is written from the tool calls themselves, never
by instruction: ticket pages of the configured database are upserted, and a full query of its data
source sets `synced` and drops what it no longer returns. When in doubt a query is not full and
drops nothing. `hook` never fails and never writes to stdout; input it cannot read leaves the list
unchanged and records an issue-log entry. Standard library only, offline.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys

from card import config, dictionary, natural

LIST_NAME = "tickets.json"
LOCK_WAIT = 10                 # hooks.json gives the hook 20 s
PENDING_LIMIT = 50             # created pages still waiting for their number
TOOL_PREFIX = "mcp__notion__notion-"
SIGNATURE = "unexpected:ticket-list-unparseable"
TITLE_NAMES = ("Name", "Title", "Task name")
PAGE_ID = re.compile(r"[0-9a-f]{32}")


class Unreadable(ValueError):
    """A tool call that should carry ticket data and cannot be read."""


def page_id(value):
    """The 32-hex id in a page id, `collection://` url or page url (query string ignored), else None."""
    found = PAGE_ID.findall(str(value).split("?")[0].lower().replace("-", ""))
    return found[-1] if found else None


def decoded(value):
    """A JSON array or object that arrived as a string (SQL rows, create input), else the value."""
    if isinstance(value, str) and value[:1] in ("[", "{"):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def first(value):
    value = decoded(value)
    if isinstance(value, list):
        return value[0] if value else None
    return value


# ------------------------------------------------------------ settings

class Settings:
    def __init__(self, root):
        body = config(root)
        system = dictionary(body.get("ticketSystem"))
        self.key = dictionary(body.get("project")).get("key")
        self.database_id = system.get("databaseId")
        self.database = page_id(self.database_id) if self.database_id else None
        self.source = page_id(system["dataSourceId"]) if system.get("dataSourceId") else None
        self.id = system.get("idProperty") or "ID"
        self.status = system.get("statusProperty") or "Status"
        self.type = system.get("typeProperty") or "Type"
        self.parent = system.get("parentTaskProperty") or "Parent task"
        self.epic = system.get("epicMarkerProperty") or "Is Epic"
        self.scope = dictionary(system.get("scopeProperties"))
        self.configured = isinstance(self.key, str) and bool(self.key) and self.database is not None

    def sources(self, data):
        """The data source ids that are this project's tickets."""
        if self.source:
            return {self.source}
        return {value for value in (self.database, data.get("dataSource")) if value}

    def title_prefix(self, number="([0-9]+)"):
        return re.compile(r"^\\?\[\s*%s-%s\s*\\?\]\s*" % (re.escape(self.key), number), re.I)


# ------------------------------------------------------------ one page

def in_scope(properties, settings):
    for name, wanted in settings.scope.items():
        if name in properties:
            value = decoded(properties[name])
            if not (wanted in value if isinstance(value, list) else value == wanted):
                return False
    return True


def number_of(properties, settings):
    for name in ("userDefined:" + settings.id, settings.id):
        value = properties.get(name)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        found = re.search(r"([0-9]+)\s*$", value) if isinstance(value, str) else None
        if found:
            return int(found.group(1))
    return None


def title_of(properties, settings, data, explicit, number):
    """(bare title or None, number or None): the title property's name is not configured."""
    names = [data.get("titleProperty"), *TITLE_NAMES]
    text = explicit
    if not isinstance(text, str):
        prefix = settings.title_prefix("[0-9]+" if number is None else str(number))
        text = next((v for v in properties.values() if isinstance(v, str) and prefix.match(v)), None)
    if text is None:
        text = next((properties[n] for n in names if isinstance(properties.get(n), str)), None)
    if text is None:
        return None, number
    found = settings.title_prefix().match(text)
    if found:
        text = text[found.end():]
        number = int(found.group(1)) if number is None else number
    return re.sub(r"\\([\\`*_\[\]()<>~#|{}])", r"\1", text).strip(), number


def fields_of(properties, settings, title):
    """Only what this view of the page carries: a partial view never erases."""
    fields = {}
    if title:
        fields["title"] = title
    for name, key in ((settings.status, "status"), (settings.type, "type")):
        if name in properties:
            value = first(properties[name])
            if isinstance(value, str) and value:
                fields[key] = value
    if settings.epic in properties:
        fields["isEpic"] = properties[settings.epic] in ("__YES__", True)
    if settings.parent in properties:
        parent = first(properties[settings.parent])
        fields["epicPage"] = page_id(parent) if parent else None
    return fields


def apply(data, key, fields, now):
    """Upsert one ticket; `statusChanged` only when a listed ticket's status differs."""
    old = data["tickets"].get(key)
    new = dict(old or {})
    for name, value in fields.items():
        if name == "epicPage":
            new.pop("epic", None)
            new.pop("epicPage", None)
            if value:
                new["epicPage"] = value
        elif name == "isEpic" and not value:
            new.pop(name, None)
        else:
            new[name] = value
    if old and "status" in fields and old.get("status") != fields["status"]:
        new["statusChanged"] = now
    resolve_epics(data, {key: new})
    if new != old:
        new["updated"] = now
    data["tickets"][key] = new


def resolve_epics(data, only=None):
    """`epic` holds the epic's KEY (card.py matches brief filenames); a parent page the list has not
    seen yet stays in `epicPage` until it is recorded."""
    pages = dict(data["epics"])                # kept after a full query drops the epic itself
    pages.update((t["page"], k) for k, t in data["tickets"].items() if t.get("page"))
    for ticket in (only or data["tickets"]).values():
        if ticket.get("epicPage") in pages:
            ticket["epic"] = pages[ticket.pop("epicPage")]
        elif ticket.get("epic") and "epicPage" in ticket:
            del ticket["epicPage"]


def record(data, settings, page, url, properties, now, explicit=None, create=True):
    """One view of a page of the configured data source; its ticket key, or None."""
    listed = next((k for k, t in data["tickets"].items() if t.get("page") == page), None)
    waiting = data["pending"].get(page)
    if not in_scope(properties, settings):
        return None
    number = number_of(properties, settings)
    title, number = title_of(properties, settings, data, explicit, number)
    fields = fields_of(properties, settings, title)
    fields["page"] = page
    if url:
        fields["url"] = str(url).split("?")[0]
    key = "%s-%d" % (settings.key, number) if number is not None else listed
    if key is None:
        if waiting is not None:
            waiting.update(fields)
        elif create:
            data["pending"][page] = fields
            for old in list(data["pending"])[:-PENDING_LIMIT]:
                del data["pending"][old]
        return None
    if key not in data["tickets"]:
        if waiting is None and not (create and ("title" in fields or "status" in fields)):
            return None
        if waiting is None and any(name not in properties for name in settings.scope):
            return None                                   # a shared database: unproven is not ours
        fields = dict(waiting or {}, **fields)
    data["pending"].pop(page, None)
    apply(data, key, fields, now)
    if data["tickets"][key].get("isEpic"):
        data["epics"][page] = key
    resolve_epics(data)
    return key


# ------------------------------------------------------------ the tools

def failed(value):
    """An explicit error flag."""
    return bool(value.get("isError") or value.get("is_error"))


def answered(handler, payload):
    """The body to apply, or None for nothing. A successful update-page can arrive with a null or
    unreadable response and needs only its input; the other tools have then read nothing."""
    if failed(payload):
        return None
    response = payload.get("tool_response")
    if handler is not on_update:
        return None if response is None else response_body(response)
    try:
        return {} if response is None else response_body(response)
    except Unreadable:
        return {}


def response_body(response):
    """The JSON object a tool answered: a content-block list, a string, or already parsed."""
    value = response
    for _ in range(5):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                raise Unreadable("the tool response is not JSON")
        elif isinstance(value, list) and value and all(isinstance(b, dict) and b.get("type") == "text" for b in value):
            value = "".join(str(b.get("text", "")) for b in value)
        elif isinstance(value, dict) and "content" in value and "metadata" not in value and "results" not in value:
            if failed(value):
                return None
            value = value["content"]
        else:
            break
    if not isinstance(value, dict):
        raise Unreadable("the tool response is not an object")
    if failed(value) or ("code" in value and "message" in value):
        return None                                        # an MCP error: nothing was read or written
    return value


def on_fetch(data, settings, args, body, now):
    kind = dictionary(body.get("metadata")).get("type")
    text = body.get("text")
    if kind != "page":
        if kind in ("database", "data_source") and not settings.source \
                and page_id(body.get("url")) == settings.database:
            found = set(re.findall(r'<data-source url="collection://([^"]+)"', str(text)))
            if len(found) == 1:
                data["dataSource"] = page_id(found.pop())
        return
    if not isinstance(text, str):
        raise Unreadable("a page without text")
    head = text.split("<properties>")[0]
    source = re.search(r'<parent-data-source url="collection://([^"]+)"', head)
    if source is None:
        return                                             # not a database row
    source = page_id(source.group(1))
    databases = {page_id(u) for u in re.findall(r'<(?:parent|ancestor-\d+)-database url="([^"]+)"', head)}
    if settings.source:
        if source != settings.source:
            return
    elif settings.database in databases:
        data["dataSource"] = source
    elif source not in settings.sources(data):
        return
    block = re.search(r"<properties>\s*(.*?)\s*</properties>", text, re.S)
    page = re.search(r'<page\s+url="([^"]+)"', head)
    try:
        properties = json.loads(block.group(1)) if block and page else None
    except ValueError:
        properties = None
    if not isinstance(properties, dict):
        raise Unreadable("a page without readable properties")
    title = body.get("title")
    if isinstance(title, str):
        plain = title_of({}, settings, data, title, None)[0]
        for name, value in properties.items():
            if isinstance(value, str) and title_of({}, settings, data, value, None)[0] == plain:
                data["titleProperty"] = name
                break
    record(data, settings, page_id(page.group(1)), page.group(1), properties, now, explicit=title)


COLUMN = r'(?:\w+\.)?(?:"((?:[^"]|"")+)"|(\w+))'
SELECT_ITEM = re.compile(r"\s*%s(?:\s+AS\s+(?:\"([^\"]+)\"|(\w+)))?\s*(?:,|$)" % COLUMN, re.I)
STATEMENT = re.compile(r'\s*SELECT\s+(?P<columns>.+?)\s+FROM\s+"collection://(?P<source>[^"]+)"'
                       r'(?:\s+WHERE\s+(?P<where>.+?))?(?:\s+ORDER\s+BY\s+[^()?]+?)?'
                       r'(?:\s+LIMIT\s+(?P<limit>[0-9]+))?\s*;?\s*', re.I | re.S)
LITERAL = r"'(?:[^']|'')*'"
CONDITION = re.compile(r"\s*%s\s*(?:=\s*(%s)|\s+IN\s*\(\s*(%s(?:\s*,\s*%s)*)\s*\))\s*"
                       % (COLUMN, LITERAL, LITERAL, LITERAL), re.I)


def aliases(columns):
    """{result key: column} for a plain column list; {} for `*` or anything computed."""
    found, at = {}, 0
    while at < len(columns):
        item = SELECT_ITEM.match(columns, at)
        if not item:
            return {}
        column = item.group(1).replace('""', '"') if item.group(1) else item.group(2)
        found[item.group(3) or item.group(4) or column] = column
        at = item.end()
    return found


def status_filter(where, settings):
    """(True, statuses or None for all, pinned scope) when `where` narrows by status and scope only;
    else (False, None, {})."""
    statuses, pinned, at = None, {}, 0
    while where:
        condition = CONDITION.match(where, at)
        if not condition:
            return False, None, {}
        column = condition.group(1) or condition.group(2)
        literals = re.findall(LITERAL, condition.group(3) or condition.group(4))
        values = {v[1:-1].replace("''", "'") for v in literals}
        scope = {name.lower(): (name, value) for name, value in settings.scope.items()}
        if column.lower() == settings.status.lower():
            statuses = values if statuses is None else statuses & values
        elif column.lower() in scope and values == {scope[column.lower()][1]}:
            pinned.update([scope[column.lower()]])
        else:
            return False, None, {}
        at = condition.end()
        if at == len(where):
            break
        joined = re.compile(r"AND\b", re.I).match(where, at)
        if not joined:
            return False, None, {}
        at = joined.end()
    return True, statuses, pinned


def on_query(data, settings, args, body, now):
    sources = decoded(args.get("data_source_urls"))
    if not isinstance(sources, list) or len(sources) != 1 or page_id(sources[0]) not in settings.sources(data):
        return False
    rows = body.get("results")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise Unreadable("a query result without rows")
    sql = str(args.get("query") or "")
    if re.search(r"\b(JOIN|UNION)\b|\(\s*SELECT\b", sql, re.I):
        return False                                       # columns of two tables: trust nothing
    statement = STATEMENT.fullmatch(sql)
    columns = aliases(statement.group("columns")) if statement else {}
    plain, statuses, pinned = status_filter(statement.group("where"), settings) if statement else (False, None, {})
    seen, complete = set(), True
    for row in rows:
        properties = dict(pinned, **{columns.get(name, name): value for name, value in row.items()})
        page = page_id(properties.get("url") or "") or page_id(row.get("id", ""))
        explicit = next((row[name] for name in row if name.lower() == "title" and name in columns), None)
        if page is None or number_of(properties, settings) is None:
            complete = False
            if page is None:
                continue
        key = record(data, settings, page, properties.get("url"), properties, now, explicit=explicit)
        if in_scope(properties, settings):
            seen.add(key or "%s-%s" % (settings.key, number_of(properties, settings)))
    if not statement or not complete or args.get("params") or page_id(statement.group("source")) != page_id(sources[0]):
        return False
    if statement.group("columns").strip() != "*" and not columns:
        return False                                       # aggregates, DISTINCT, expressions
    if body.get("has_more") or body.get("next_cursor") or body.get("truncated"):
        return False
    limit = statement.group("limit")
    if (len(rows) >= int(limit)) if limit else body.get("has_more") is not False:
        return False
    if not plain:
        return False
    for key in [k for k, t in data["tickets"].items()
                if k not in seen and (statuses is None or t.get("status") in statuses)]:
        del data["tickets"][key]
    data["synced"] = now
    return True


def on_create(data, settings, args, body, now):
    parent = dictionary(decoded(args.get("parent")))
    target = parent.get("data_source_id") or parent.get("database_id")
    if not target or page_id(target) not in settings.sources(data) | {settings.database}:
        return
    pages, sent = body.get("pages"), decoded(args.get("pages"))
    if not isinstance(pages, list) or not isinstance(sent, list):
        raise Unreadable("a create result without pages")
    for page, request in zip(pages, sent):
        identity = page_id(dictionary(page).get("id") or "")
        if identity:
            properties = dict(dictionary(dictionary(request).get("properties")), **dictionary(page.get("properties")))
            record(data, settings, identity, page.get("url"), properties, now)


def on_update(data, settings, args, body, now):
    """Applies what was sent to a page the list already knows; never creates a ticket by itself."""
    identity = page_id(args.get("page_id") or "")
    properties = dict(dictionary(decoded(args.get("properties"))), **dictionary(body.get("properties")))
    if not identity or not properties:
        return
    if identity not in data["pending"] and not any(t.get("page") == identity for t in data["tickets"].values()):
        return
    record(data, settings, identity, None, properties, now, create=False)


HANDLERS = {"fetch": on_fetch, "query-data-sources": on_query, "create-pages": on_create,
            "update-page": on_update}


# ------------------------------------------------------------ the file

def empty(settings):
    return {"version": 1, "database": settings.database_id, "synced": None, "tickets": {}, "pending": {}, "epics": {}}


def load(path, settings):
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return empty(settings)
    try:
        data = json.loads(raw)
    except ValueError:
        raise Unreadable("the list on disk is not JSON")
    if not (isinstance(data, dict) and data.get("version") == 1 and isinstance(data.get("tickets"), dict)):
        raise Unreadable("the list on disk is not a version 1 ticket list")
    if data.get("database") != settings.database_id:
        return empty(settings)                             # reconfigured: another database's tickets
    data["tickets"] = {k: v for k, v in data["tickets"].items() if isinstance(v, dict)}
    data["pending"] = dictionary(data.get("pending"))
    data["epics"] = dictionary(data.get("epics"))
    return data


def update_list(root, settings, handler, args, body):
    """Read, apply and replace under one lock: sessions fire this hook side by side."""
    from runtime import atomic_json, state_lock
    from workflow import local_dir
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = root / ".claude" / "notion-dev" / LIST_NAME
    probe = empty(settings)
    handler(probe, settings, args, body, now)
    if probe == empty(settings) and not path.exists():
        return                                             # nothing of ours: create nothing
    local_dir(root)
    with state_lock(path.with_suffix(".lock"), LOCK_WAIT):
        try:
            data = load(path, settings)
        except Unreadable:
            data = empty(settings)
            if handler is not on_query or not handler(data, settings, args, body, now):
                raise                                      # only a full query may rebuild it
            atomic_json(path, data)
            return
        before = json.dumps(data, sort_keys=True)
        handler(data, settings, args, body, now)
        if json.dumps(data, sort_keys=True) != before:
            atomic_json(path, data)


# ------------------------------------------------------------ the hook

def log_issue(root, observed):
    """Identifiers and shapes only: never the tool's content."""
    try:
        import issue_log
        issue_log.record(str(root), SIGNATURE, "unexpected", "tickets hook",
                         {"expected": "Notion tool call with readable ticket data", "observed": observed,
                          "effect": "ticket list left unchanged"})
    except Exception:
        pass


def hook(raw):
    cwd, root = os.getcwd(), None
    try:
        try:
            payload = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            payload = None
        cwd = dictionary(payload).get("cwd") or cwd
        from workflow import primary
        root = primary(cwd)
        settings = Settings(root)
        if not settings.configured:
            return
        if not isinstance(payload, dict):
            raise Unreadable("the hook payload is not a JSON object")
        tool = str(payload.get("tool_name", ""))
        handler = HANDLERS.get(tool[len(TOOL_PREFIX):]) if tool.startswith(TOOL_PREFIX) else None
        if handler is None:
            return
        args = dictionary(decoded(payload.get("tool_input")))
        args = dictionary(decoded(args["data"])) if "data" in args else args
        body = answered(handler, payload)
        if body is not None:
            update_list(root, settings, handler, args, body)
    except Unreadable as error:
        log_issue(root, "%s: %s" % (tool_of(raw), error))
    except Exception as error:
        try:
            configured = root is not None and Settings(root).configured
        except Exception:
            configured = False          # the config itself is what broke
        if configured:
            log_issue(root, "%s: %s" % (tool_of(raw), type(error).__name__))


def tool_of(raw):
    found = re.search(rb"notion-[a-z-]+", raw)
    return found.group(0).decode("ascii") if found else "unknown tool"


def show(root):
    path = Path(root) / ".claude" / "notion-dev" / LIST_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        found = dictionary(data.get("tickets"))
    except (OSError, ValueError, AttributeError) as error:
        print("no ticket list: %s" % error)
        return 1
    print("synced: %s" % (data.get("synced") or "never"))
    for key in sorted(found, key=natural):
        ticket = dictionary(found[key])
        parts = [key, str(ticket.get("status") or "?"), str(ticket.get("title") or "")]
        if ticket.get("isEpic"):
            parts.append("epic container")
        if ticket.get("epic"):
            parts.append("epic " + str(ticket["epic"]))
        print(" \u00b7 ".join(parts))
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("hook", help="PostToolUse payload on stdin")
    commands.add_parser("show", help="print the list").add_argument("--root", required=True)
    args = parser.parse_args(argv)
    if args.command == "show":
        return show(args.root)
    hook(sys.stdin.buffer.read())
    return 0


if __name__ == "__main__":
    sys.exit(main())
