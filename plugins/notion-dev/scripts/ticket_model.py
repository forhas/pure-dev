#!/usr/bin/env python3
"""What GitHub's issues mean: tickets, their stages, the Board and the next ticket. No I/O.

`parse` returns Ticket v1 dicts (FIELDS) plus `id` (the database id GitHub's link calls take),
`body` and `order` (an epic's ticket keys); `board` drops those three. Its callers give:
  settings  the config's `tickets` object plus the project key: {"repo", "owner", "delivers", "key"},
            and "code", the repository of the pull requests, when it is another one
  me        {"machine", "checkout"}; a claim with both the same is `mine`
  claims    key -> the claim: {"machine", "checkout", "run", "at"}
  activity  key -> time of the newest commit, session or pull request activity the caller knows of
  now       an aware datetime
The store adds "repo", "owner" and "delivers" to the Board.

An issue without `[KEY]` in its title is no ticket yet: it is to-decide while open, whatever else it
says, and never "merged" once closed, so old issues do not wait for a delivery.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import re

# ---- what is asked of GitHub ----

COMMENTS = """comments(first:50%s){pageInfo{hasNextPage endCursor}
  nodes{databaseId author{login} editor{login} body createdAt updatedAt lastEditedAt}}"""
ISSUE = """number databaseId title body state stateReason url author{login} createdAt updatedAt closedAt
  labels(first:100){nodes{name}} milestone{title} parent{number repository{nameWithOwner}} subIssues(first:100){nodes{number repository{nameWithOwner}}}
  blockedBy(first:100){nodes{number title state stateReason repository{nameWithOwner}}} """
QUERY = """query Tickets($owner:String!,$name:String!,$cursor:String){viewer{login}
  repository(owner:$owner,name:$name){id issues(first:100,after:$cursor,states:[OPEN,CLOSED]){
  pageInfo{hasNextPage endCursor} nodes{""" + ISSUE + COMMENTS % "" + "}}}}"
# One issue; $cursor pages its comments (see `incomplete`).
TICKET_QUERY = """query Ticket($owner:String!,$name:String!,$number:Int!,$cursor:String){
  repository(owner:$owner,name:$name){issue(number:$number){""" + ISSUE + COMMENTS % ",after:$cursor" + "}}}"



def look_query(numbers):
    """These issues, as "i31", and the 30 updated last, as "recent": what a change reads back."""
    asked = " ".join("i%d:issue(number:%d){%s%s}" % (number, number, ISSUE, COMMENTS % "") for number in numbers)
    return """query Look($owner:String!,$name:String!){repository(owner:$owner,name:$name){
  recent:issues(first:30,states:[OPEN,CLOSED],orderBy:{field:UPDATED_AT,direction:DESC}){nodes{%s%s}} %s}}""" % (
        ISSUE, COMMENTS % "", asked)


FIELDS = ("key", "number", "title", "type", "epic", "is_epic", "stage", "open", "accepted", "pinned", "waits_for",
          "hold", "questions", "release", "claim", "under_way", "prs", "last_activity", "url", "created", "updated", "closed",
          "text_sha", "problem")
WITHDRAWN = "withdrawn"  # the id of an acceptance comment the ticket's move to To decide took back
WORK_KINDS = ("claim", "pr", "implementation", "resolution", "delivery")  # comments that show work going on
STALE = timedelta(days=3)
DONE = ("merged", "delivered", "done")
RECENT = timedelta(days=14)
MANY_EPICS = 3
MAX_NUDGES = 2

# ---- text ----

SECTIONS = ("Requirements", "Acceptance criteria", "Context", "Open questions", "On hold", "Goal")
BULLET = r"(?:[-*+]|[0-9]{1,9}[.)])"
ITEM_RE = re.compile(BULLET + r"( +|$)")
HEADING_RE = re.compile(r"(#{1,6})(?: |$)")
FENCE_RE = re.compile(r"(`{3,}|~{3,})(.*)$")
IDENT = r"[A-Za-z0-9:._-]{1,200}"
MARKER_RE = re.compile(r"<!-- notion-dev:([a-z-]+) (" + IDENT + r") -->\s*$")
CREATE_RE = re.compile(r"<!-- notion-dev:create " + IDENT + r" -->\s*$")
TICK_RE = re.compile(r"^(\s*" + BULLET + r"\s+)\[[ xX]\](?=\s|$)")
DONE_TICKET_RE = re.compile(r"^- \[([A-Z][A-Z0-9]{1,9}-\d+)\] (resolved|verdict recorded)(?: — .*)?$")
DONE_EXTERNAL_RE = re.compile(r"^- external: (.+) — (met|open)$")
LISTED_RE = re.compile(r"\s*" + BULLET + r"(?:\s|$)")
KEY = r"[A-Z][A-Z0-9]{1,9}-[0-9]+"
STATE = r"[\s*_:\u2013\u2014-]+(?:resolved|verdict recorded)\b"
# What may not follow the list, and what may not hide in an item's indented continuation.
NAMED_RE = re.compile(r"\[" + KEY + r"\]|\b" + KEY + STATE)
BURIED_RE = re.compile(r"^\s*(?:[-*+]\s|[0-9]{1,9}[.)]\s+\[" + KEY + r"\])|\[" + KEY + r"\]" + STATE)


def marker(kind, ident):
    """The hidden line that names a comment's kind and run, or the request that created an issue. The id is
    1 to 200 of the characters A-Z a-z 0-9 : . _ - (a fingerprint for `accept`; 32 hex characters or an
    engine operation id for `create`)."""
    line = "<!-- notion-dev:%s %s -->" % (kind, ident)
    if not MARKER_RE.match(line):
        raise ValueError("not a marker: " + line)
    return line


def marked(text):
    """(kind, id) of a comment, from its first line; ("", "") for one a person wrote."""
    match = MARKER_RE.match((text or "").split("\n", 1)[0])
    return match.groups() if match else ("", "")


def typed(text):
    """The text as a person sees it: a follow-up has an invisible character after @ and # (`recording.quiet`), and
    who quotes it leaves that out."""
    return text.replace("\u200b", "")


def _lines(body):
    return (body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _shown(text):
    """The text without its closed HTML comments."""
    parts, at = [], 0
    while True:
        start = text.find("<!--", at)
        end = text.find("-->", start + 4) if start >= 0 else -1
        if end < 0:
            return "".join(parts) + text[at:]
        parts.append(text[at:start])
        at = end + 3


def _name(heading):
    heading = heading.strip()
    bare = heading.rstrip("#")
    heading = (bare if bare != heading and bare[-1:] in ("", " ", "\t") else heading).rstrip(" \t:")
    return next((name for name in SECTIONS if name.lower() == heading.lower()), heading)


def _spans(lines):
    """[(name, start, end)] of every section, heading line included.

    A section starts at a "#" or "##" heading outside lists, code fences and HTML comments. "On hold" is
    not accepted text, so it ends sooner: at any heading GitHub shows, underlined ones included."""
    heads, items = [], []       # items: the content columns of the list items we are in
    block, width = "", 0        # what closes the open fence or comment, and the column of its list item
    para, depth = None, 0       # first line of the open paragraph, and how many list items hold it
    for index, raw in enumerate(lines):
        line = raw.expandtabs(4).rstrip()
        at = len(line) - len(line.lstrip(" "))
        if not line:
            para = None
            continue
        if block and at >= width:
            text = line[at:]
            if "-->" in text if block == "-->" else (
                    at - width <= 3 and text.startswith(block) and not text.strip(block[0])):
                block = ""
            continue
        block = ""
        while items and at < items[-1]:
            items.pop()
        base, held = items[-1] if items else 0, bool(heads) and heads[-1][0] == "On hold"
        if para is not None and len(items) == depth and at - base <= 3 and set(line[at:]) in ({"-"}, {"="}):
            if held:
                heads.append((_name(lines[para]), para))
            para = None
            continue
        while at - base <= 3:
            item = ITEM_RE.match(line, at)
            if not item:
                break
            gap, para = len(item.group(1)), None
            base = item.end() if 1 <= gap <= 4 else item.end() - gap + 1
            items.append(base)
            at = item.end()
        text = line[at:]
        if at - base > 3 or not text:
            continue
        heading, fence = HEADING_RE.match(text), FENCE_RE.match(text)
        if text.startswith("<!--"):
            block, width, para = "" if "-->" in text else "-->", base, None
        elif fence and not (text[0] == "`" and "`" in fence.group(2)):
            block, width, para = fence.group(1), base, None
        elif heading:
            if held or len(heading.group(1)) <= 2 and not items:
                heads.append((_name(text[heading.end(1):]), index))
            para = None
        elif para is None:
            para, depth = index, len(items)
    ends = [index for _, index in heads[1:]] + [len(lines)]
    return [(name, start, end) for (name, start), end in zip(heads, ends)]


def sections(body):
    """Name -> text. Known names come back in our spelling; one that occurs twice is joined."""
    lines, found = _lines(body), {}
    for name, start, end in _spans(lines):
        text = "\n".join(line for line in lines[start + 1:end] if not CREATE_RE.match(line)).strip("\n").rstrip()
        found[name] = "\n\n".join(part for part in (found.get(name), text) if part)
    return found


def with_section(body, name, text):
    """The body with that section holding `text`, at the end if it is new; no text removes it."""
    lines, name, text = _lines(body), _name(name), "\n".join(_lines(text)).strip()
    spans = [(start, end) for found, start, end in _spans(lines) if found == name]
    if not spans and not text:
        return body
    first = spans[0][0] if spans else len(lines)
    taken = {index for start, end in spans for index in range(start, end)}
    before, after, hidden = [], [], []
    for index, line in enumerate(lines):
        if CREATE_RE.match(line):
            hidden.append(line)  # markers go last, also those that stood in the section
        elif index not in taken:
            (before if index < first else after).append(line)
    block = "## %s\n\n%s" % (name, text) if text else ""
    parts = ["\n".join(before).rstrip(), block, "\n".join(after).strip("\n").rstrip(), "\n".join(hidden)]
    made = "\n\n".join(part for part in parts if part)
    if text and sections(made).get(name) != text:
        raise ValueError('This cannot be saved as the "%s" section: a code fence (```) or hidden comment is not '
                         "closed, or the new text has headings of its own." % name)
    return made


def questions(body):
    """The open questions, one string each; "None", "-" and the like are none."""
    found, joined = [], False
    for line in _lines(typed(_shown(sections(body).get("Open questions", "")))):
        item = re.match(r"^ ?" + BULLET + r"(?:\s+|$)(.*)$", line)
        text = re.sub(r"^\[[ xX]\]\s+", "", (item.group(1) if item else line).strip())
        if not line.strip():
            joined = False
        elif joined and not item:
            found[-1] += " " + text
        else:
            found.append(text)
            joined = True
    return [text for text in found if text.strip(" .-*_–—").lower() not in ("", "none", "n/a")]


def tick(body, verdicts):
    """`verdicts` maps a criterion's exact text to met, not-met or unverified; the last changes nothing."""
    lines, verdicts, changed = _lines(body), {typed(text): verdict for text, verdict in verdicts.items()}, False
    left = set(verdicts)
    for name, start, end in _spans(lines):
        for index in range(start, end) if name == "Acceptance criteria" else ():
            box = TICK_RE.match(lines[index])
            text = typed(lines[index][box.end():].strip()) if box else None
            if text in verdicts:
                left.discard(text)
                mark = {"met": "x", "not-met": " "}.get(verdicts[text])
                if mark and lines[index][box.end() - 2].lower() != mark:
                    lines[index] = "%s[%s]%s" % (box.group(1), mark, lines[index][box.end():])
                    changed = True
    if left:
        raise ValueError("no such acceptance criterion: " + "; ".join(sorted(left)))
    return "\n".join(lines) if changed else body


def requirements(body):
    """The text the owner accepts and a run is bound to: the body without the "On hold" section and the
    `create` marker. Any other hidden comment is part of it."""
    lines = _lines(body)
    held = {index for name, start, end in _spans(lines) if name == "On hold" for index in range(start, end)}
    return "\n".join(line for index, line in enumerate(lines)
                     if index not in held and not CREATE_RE.match(line)).strip("\n")


def fingerprint(title, body):
    """Over the whole title, key included, and `requirements`. Ticks, line ends and blank lines do not count."""
    kept = [TICK_RE.sub(r"\1[ ]", line.rstrip()) for line in requirements(body).split("\n") if line.strip()]
    return hashlib.sha256("\n".join([title.strip()] + kept).encode("utf-8", "replace")).hexdigest()


# ---- "Done when" ----

def region(lines, heading):
    """(start, end) of the region headed by `heading`, end exclusive; (None, None) if absent."""
    start = None
    for i, ln in enumerate(lines):
        if ln.rstrip() == heading:
            start = i
            break
    if start is None:
        return None, None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    return start, end


def logical(lines):
    """Lines without the blank ones, each indented continuation joined to its item."""
    out = []
    for ln in lines:
        if ln.strip() == "":
            continue
        if ln[:1] in (" ", "\t") and out:
            out[-1] = out[-1] + " " + ln.strip()
        else:
            out.append(ln.rstrip())
    return out


def done_when(lines):
    """The `Done when:` list under `## Goal`: (items, errors), or (None, []) if absent.

    An indented line continues its item, and prose ends the list. A condition in any other place is an
    error: one that is not read must never count as met."""
    gs, ge = region(lines, "## Goal")
    if gs is None:
        return None, []
    body = lines[gs + 1:ge]
    start = next((i for i, ln in enumerate(body) if ln.strip() == "Done when:"), None)
    if start is None:
        return None, []
    items, errors, listed, ended = [], [], [], False
    for line in body[start + 1:]:
        if line.startswith("- ") and not ended:
            listed.append(line)
        elif line.strip() and line[:1] in (" ", "\t") and not ended:
            (errors if BURIED_RE.search(line) else listed).append(line)
        elif LISTED_RE.match(line) or NAMED_RE.search(line):
            errors.append(line)
        elif line.strip():
            ended = True
    errors = ["unparsed Done when item: %s" % line.strip()[:60] for line in errors]
    for s in logical(listed):
        m = DONE_TICKET_RE.match(s)
        if m:
            items.append({"kind": "ticket", "key": m.group(1), "required": m.group(2)})
            continue
        m = DONE_EXTERNAL_RE.match(s)
        if m:
            items.append({"kind": "external", "condition": m.group(1), "state": m.group(2)})
            continue
        errors.append("unparsed Done when item: %s" % s[:60])
    if not items and not errors:
        errors.append("Done when: has no items")
    return items, errors


def twice(tickets):
    """The numbers that more than one issue has."""
    return {key for key, count in Counter(t["key"] for t in tickets).items() if key and count > 1}


def goal_state(lines, state):
    """met | open | undefined (no ticket item) | invalid. Unknown is never met, and neither is a number
    that two issues have: `state["twice"]` names those with an issue outside the epic.

    Only ticket items gate: a merge is not a deployment, so an `external:` condition (a sign-off, a release, evidence from
    outside) is reported in `external_open` and never holds the epic open. Without a list, or with one
    naming no ticket, the goal is `undefined`: nothing closes the epic by itself, the owner does."""
    items, errors = done_when(lines)
    if items is None:
        return {"goal": "undefined", "done_when": [], "errors": [], "external_open": []}
    by_key = {c["key"]: c["status_class"] for c in state["children"]}
    by_key.update(dict.fromkeys(twice(state["children"]).union(state.get("twice", ())), "unknown"))
    for item in items:
        if item["kind"] == "ticket":
            # Only a finished ticket of this epic: a dropped one is not done, whoever dropped it takes
            # its line out of the list, and a condition outside the epic is written as `external:`.
            item["status"] = by_key.get(item["key"], "unknown")
            item["satisfied"] = item["status"] == "resolved"
        else:
            item["satisfied"] = item["state"] == "met"
    tickets = [i for i in items if i["kind"] == "ticket"]
    goal = ("invalid" if errors else "undefined" if not tickets else
            "met" if all(i["satisfied"] for i in tickets) else "open")
    return {"goal": goal, "done_when": items, "errors": errors,
            "external_open": [i["condition"] for i in items if i["kind"] == "external" and not i["satisfied"]]}


def goal_lines(body):
    """The goal of an epic's issue, in the form `goal_state` reads."""
    return ["## Goal"] + _lines(_shown(sections(body).get("Goal", "")))


def status_class(ticket):
    if ticket["open"]:
        return "in_progress" if ticket.get("stage") == "in-progress" else "open"
    return "dropped" if ticket.get("stage") == "dropped" else "resolved"


def goal(body, tickets, twice=()):
    """An epic's goal text and the state of its "Done when" list. `tickets` are the epic's own: no
    other ticket can satisfy a line. `twice`: the numbers that more than one issue of the Board has."""
    lines = goal_lines(body)
    children = [{"key": t["key"], "status_class": status_class(t)} for t in tickets]
    found = goal_state(lines, {"children": children, "twice": twice})
    text = []
    for line in lines[1:]:
        if line.strip() == "Done when:":
            break
        text += line.split()
    return {"goal": " ".join(text), "state": found["goal"], "external_open": found["external_open"],
            "errors": found["errors"],
            "done_when": [{"kind": item["kind"], "key": item.get("key", ""),
                           "text": item.get("required") or item.get("condition"), "met": item["satisfied"]}
                          for item in found["done_when"]]}


# ---- one issue ----

def _split(title, project_key):
    """(key, title without it)."""
    match = re.match(r"\s*\[(%s-[1-9][0-9]*)\]\s*(.*)" % re.escape(project_key), title, re.S)
    return match.groups() if match else ("", title)


def _number(key):
    return int(key.rsplit("-", 1)[1]) if key else float("inf")


def _login(person):
    return ((person or {}).get("login") or "").lower()


def _foreign(linked, node):
    """A link can lead to an issue of another repository, whose number and key mean nothing here."""
    there = (linked.get("repository") or {}).get("nameWithOwner")
    return bool(there) and not node["url"].lower().startswith("https://github.com/%s/" % there.lower())


def _blocker(linked, node, project_key):
    key, title = ("", linked["title"]) if _foreign(linked, node) else _split(linked["title"], project_key)
    return {"key": key, "title": title, "open": linked["state"] == "OPEN",
            "dropped": linked["state"] != "OPEN" and linked["stateReason"] in ("NOT_PLANNED", "DUPLICATE")}


def acceptances(node, owner):
    """(comment, fingerprint) of every acceptance the owner wrote; "" for one somebody else edited since."""
    found = []
    for comment in node["comments"]["nodes"]:
        kind, ident = marked(comment["body"])
        if kind == "accept" and owner and _login(comment["author"]) == owner.lower():
            editor = _login(comment.get("editor"))
            valid = editor == owner.lower() or not editor and not comment.get("lastEditedAt")
            found.append((comment, ident if valid else ""))
    return found


def _acceptance(node, owner):
    """yes, no or changed. Only a comment written, and last edited, by the owner counts."""
    given = {ident for _, ident in acceptances(node, owner) if ident not in ("", WITHDRAWN)}
    if not given:
        return "no"
    return "yes" if fingerprint(node["title"], node["body"]) in given else "changed"


def incomplete(nodes, settings):
    """Numbers of the open tickets that have more comments than were read and no matching acceptance
    among them. For each, ask TICKET_QUERY from the node's comments `endCursor`, append the comments to
    the node and take over its `pageInfo`, until this no longer names it; then parse."""
    found = []
    for node in nodes:
        try:
            if (node["state"] == "OPEN" and node["comments"]["pageInfo"]["hasNextPage"]
                    and _split(node["title"], settings["key"])[0]
                    and _acceptance(node, settings["owner"]) != "yes"):
                found.append(node["number"])
        except (AttributeError, KeyError, TypeError):
            pass  # parse gives it a row that says so
    return found


def _stage(ticket, labels, reason, delivers):
    dropped = reason in ("NOT_PLANNED", "DUPLICATE")
    if not ticket["open"]:
        if dropped or ticket["is_epic"] or not ticket["key"] or not delivers:
            return "dropped" if dropped else "done"
        return "delivered" if "delivered" in labels else "merged"
    if ticket["is_epic"]:
        return "open"
    if "in progress" in labels and ticket["key"]:
        return "in-progress"
    if ticket["accepted"] != "yes":
        return "to-decide"
    if "on hold" in labels:
        return "on-hold"
    if any(blocker["open"] for blocker in ticket["waits_for"]):
        return "blocked"
    return "needs-detail" if ticket["questions"] else "can-start"


def _read(node, claims, settings, me):
    if node["state"] not in ("OPEN", "CLOSED"):
        raise ValueError("no state")
    labels = [label["name"].lower() for label in node["labels"]["nodes"]]
    comments = [(marked(c["body"])[0], c) for c in node["comments"]["nodes"]]
    key, title = _split(node["title"], settings["key"])
    held, hold = claims.get(key) if key else None, sections(node["body"]).get("On hold", "")
    # Also those of `repo`: it can be the new name of the repository that `code` still names by its old one.
    pull = r"https://github\.com/(?:%s)/pull/[0-9]+" % "|".join(re.escape(settings[name]) for name in ("repo", "code"))
    times = [c["updatedAt"] for kind, c in comments if kind in WORK_KINDS] + ([held["at"]] if held else [])
    ticket = {
        "key": key, "number": node["number"], "title": title,
        "type": next((name[5:].strip() for name in labels if name.startswith("type:")), ""),
        "epic": "", "is_epic": bool(key) and "epic" in labels, "stage": "", "open": node["state"] == "OPEN",
        "accepted": _acceptance(node, settings["owner"]) if key else "no", "pinned": "pinned" in labels,
        "waits_for": [_blocker(b, node, settings["key"]) for b in node["blockedBy"]["nodes"]],
        "hold": hold if "on hold" in labels else "",
        "questions": questions(node["body"]), "release": (node["milestone"] or {}).get("title") or "",
        "claim": {"machine": held["machine"], "at": held["at"],
                  "mine": all(held[name] == me[name] for name in ("machine", "checkout"))} if held else None,
        "prs": list(dict.fromkeys(link for kind, c in comments if kind == "pr"
                                  for link in re.findall(pull, c["body"], re.I))),
        "under_way": False,
        "last_activity": _newest(times), "url": node["url"], "created": node["createdAt"],
        "updated": node["updatedAt"], "closed": node["closedAt"] or "",
        "text_sha": fingerprint(node["title"], node["body"]), "problem": "",
        "id": node["databaseId"], "body": node["body"] or "", "order": []}
    if hold and "on hold" not in labels and ticket["accepted"] == "yes":
        ticket["accepted"] = "changed"  # the fingerprint does not cover that section
    ticket["stage"] = _stage(ticket, labels, node["stateReason"], settings["delivers"])
    # A claim is work that has begun, also when the label is missing. The stage is the label's alone: a move sets it.
    ticket["under_way"] = ticket["open"] and (ticket["stage"] == "in-progress" or bool(held))
    if ticket["open"] and "delivered" in labels:
        ticket["problem"] = "It is marked as delivered but still open."
    parent = node["parent"] and not _foreign(node["parent"], node) and node["parent"]["number"] or None
    children = [c["number"] for c in node["subIssues"]["nodes"] if not _foreign(c, node)]
    return ticket, parent, children


def _unreadable(node, settings):
    """The row of an issue whose fields are not what they should be. It can never start."""
    node = node if isinstance(node, dict) else {}
    text = lambda name: node[name] if isinstance(node.get(name), str) else ""
    key, title = _split(text("title"), settings["key"])
    ticket = dict.fromkeys(FIELDS, "")
    ticket.update(key=key, title=title, number=node.get("number"), url=text("url"), is_epic=False,
                  open=node.get("state") != "CLOSED", accepted="no", pinned=False, waits_for=[], questions=[],
                  claim=None, under_way=False, prs=[], id=node.get("databaseId"), body=text("body"), order=[],
                  created=text("createdAt"), updated=text("updatedAt"), closed=text("closedAt"),
                  problem="This issue could not be read: open it on GitHub.")
    ticket["stage"] = "to-decide" if ticket["open"] else "done"
    return ticket


def parse(nodes, claims, settings, me, now):
    """The tickets of the issues QUERY returned. One that cannot be read is a row with a `problem`."""
    settings = dict({name: settings[name] for name in ("repo", "owner", "delivers", "key")},  # a gap is no broken issue
                    code=settings.get("code") or settings["repo"])
    tickets, links = [], []
    for node in nodes:
        try:
            ticket, parent, children = _read(node, claims, settings, me)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            ticket, parent, children = _unreadable(node, settings), None, []
        tickets.append(ticket)
        links.append((ticket, parent, children))
    by_number = {ticket["number"]: ticket for ticket in tickets}
    for ticket, parent, _ in links:
        above = by_number.get(parent)
        ticket["epic"] = above["key"] if above and above["is_epic"] else ""
    users = {}
    for ticket, _, children in links:
        found = [by_number[n] for n in children if n in by_number]
        ticket["order"] = [t["key"] for t in found if t["key"] and t["epic"] == ticket["key"] and not t["is_epic"]]
        users.setdefault(ticket["key"], []).append(ticket)
    for key, same in users.items():
        for ticket in same if key and len(same) > 1 else ():
            ticket["problem"] = "%d issues have the number %s." % (len(same), key)
    return tickets


def next_key(tickets, project_key):
    return "%s-%d" % (project_key, 1 + max([_number(t["key"]) for t in tickets if t["key"]], default=0))


def surface(body):
    """The files a ticket says it touches, as globs; [] when it does not say so in a way that can be read,
    which makes it run alone."""
    globs = []
    for line in _lines(_shown(sections(body).get("Surface", ""))):
        item = re.match(r"\s*" + BULLET + r"\s+(.*\S)", line)
        quoted = re.findall(r"`([^`]+)`", item.group(1)) if item else []
        if quoted:
            globs += quoted
        elif item and " " not in item.group(1) and re.search(r"[/*]|\.\w", item.group(1)) \
                and item.group(1).lower().rstrip(".") != "n/a":      # a bare word, "none" say, names no file
            globs.append(item.group(1))
        elif line.strip():
            return []
    return globs


# ---- the Board ----

def _when(text):
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _stamp(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _newest(times):
    known = [moment for moment in map(_when, times) if moment]
    return _stamp(max(known)) if known else ""


def _plural(count, noun):
    return "%d %s%s" % (count, noun, "" if count == 1 else "s")


def board(tickets, activity, now):
    """The Board without the three facts of the config: the store adds repo, owner and delivers."""
    order = lambda t: (_number(t["key"]), t["number"] or 0)
    rows = [dict({name: ticket[name] for name in FIELDS},
                 last_activity=_newest([ticket["last_activity"], activity.get(ticket["key"], "")]))
            for ticket in sorted(tickets, key=order)]
    epics, complete, same = [], [], twice(rows)
    for ticket in sorted((t for t in tickets if t["is_epic"]), key=order):
        inside = [row for row in rows if row["epic"] == ticket["key"]]
        plan, work = goal(ticket["body"], inside, same), [row for row in inside if not row["is_epic"]]
        epics.append({
            "key": ticket["key"], "title": ticket["title"], "goal": plan["goal"], "done_when": plan["done_when"],
            "goal_state": plan["state"], "goal_errors": plan["errors"],
            "order": ticket["order"], "done": sum(row["stage"] in DONE for row in work),
            "total": sum(row["stage"] != "dropped" for row in work),
            "active": ticket["open"] and any(_active(row, now) for row in work),
            "url": ticket["url"], "stage": ticket["stage"]})
        if ticket["open"] and plan["state"] == "met":
            complete.append(ticket["key"])
    return {"version": 2, "synced": _stamp(now), "tickets": rows, "epics": epics,
            "start_next": _start_next(rows, epics), "nudges": _nudges(rows, epics, complete, now)}


def _active(row, now):
    closed = _when(row["closed"])
    return row["stage"] == "in-progress" or bool(row["stage"] in DONE and closed and now - closed <= RECENT)


def _elsewhere(row):
    return bool(row["claim"]) and not row["claim"]["mine"]


def _start_next(rows, epics):
    by_key, waiting = {epic["key"]: epic for epic in epics}, {}
    for row in rows:
        for blocker in row["waits_for"] if row["open"] else ():
            waiting[blocker["key"]] = waiting.get(blocker["key"], 0) + 1

    def rank(row):
        epic = by_key.get(row["epic"])
        place = ((epic["total"] - epic["done"], _number(epic["key"]), epic["order"].index(row["key"])
                  if row["key"] in epic["order"] else len(epic["order"])) if epic else (float("inf"), 0, 0))
        return (not row["pinned"], -waiting.get(row["key"], 0)) + place + (_number(row["key"]),)

    found, last = [], {}
    for row in sorted((r for r in rows if r["stage"] == "can-start" and not r["problem"] and not r["under_way"]),
                      key=rank):
        epic, count = by_key.get(row["epic"]), waiting.get(row["key"], 0)
        if row["pinned"]:
            reason = "Pinned"
        elif count:
            reason = "%s for it" % ("1 ticket waits" if count == 1 else "%d tickets wait" % count)
        elif not epic:
            reason = "No epic, nothing waits for it"
        elif row["epic"] in last:
            reason = "In %s, after %s" % (row["epic"], last[row["epic"]])
        else:
            reason = "Next in %s, which has %s left" % (row["epic"], _plural(epic["total"] - epic["done"], "ticket"))
        if epic and not row["pinned"] and not count:
            last[row["epic"]] = row["key"]
        found.append({"key": row["key"], "reason": reason})
    return found


def _nudges(rows, epics, complete, now):
    """Stale tickets come last: the window takes one back when it knows of a newer session."""
    found, active = [], [epic["key"] for epic in epics if epic["active"]]
    if len(active) > MANY_EPICS:
        found.append(("epics", "", "%d epics are active at once: %s." % (len(active), ", ".join(active)), ""))
    found += [("epic-complete", key, 'Everything under "Done when" of %s is done. Close it?' % key, "")
              for key in complete]
    stale = []
    for row in rows:
        since = row["last_activity"] or row["updated"]
        moment = _when(since)
        if row["under_way"] and moment and now - moment >= STALE:
            text = "%s is in progress, but nothing has happened for %s." % (
                row["key"], _plural((now - moment).days, "day"))
            stale.append((moment, ("stale", row["key"], text, since)))
    found += [nudge for _, nudge in sorted(stale, key=lambda pair: pair[0])]
    return [dict(zip(("kind", "key", "text", "since"), nudge)) for nudge in found[:MAX_NUDGES]]


def _why_not(row):
    """Why a run may not take this open ticket on its own; "" if it may."""
    if row["problem"]:
        return row["problem"]
    if _elsewhere(row):
        return "in progress on %s since %s" % (row["claim"]["machine"], row["claim"]["at"])
    if row["accepted"] == "changed":
        return "its text changed since you accepted it"
    if row["accepted"] == "no":
        return "not accepted yet" if row["key"] else "it has no number yet"
    if row["stage"] == "needs-detail":
        return "it has %s" % _plural(len(row["questions"]), "open question")
    if row["stage"] == "blocked":
        return "waits for " + " and ".join(b["key"] or '"%s"' % b["title"]
                                           for b in row["waits_for"] if b["open"])
    if row["stage"] == "on-hold":
        return "on hold" + (": " + row["hold"] if row["hold"] else "")
    if row["stage"] == "in-progress" and not row["claim"]:
        return "in progress, but no machine holds it"
    return ""


def in_order(board, epic):
    """The epic's tickets, in its order of work."""
    order = next((e["order"] for e in board["epics"] if e["key"] == epic), [])
    place = {key: index for index, key in enumerate(order)}
    return sorted((t for t in board["tickets"] if t["epic"] == epic and not t["is_epic"]),
                  key=lambda t: (place.get(t["key"], len(place)), _number(t["key"])))


def closed_to_work(board, epic):
    """Why no ticket of this epic may be taken; "" if they may."""
    row = next((e for e in board["epics"] if e["key"] == epic), None)
    if not row or row["stage"] != "open":
        return "%s is %s" % (epic, row["stage"] if row else "not an epic")
    return next((t["problem"] for t in board["tickets"] if t["key"] == epic and t["problem"]), "")


def together(board, epic, begun=(), passed={}):
    """(the tickets of `epic` that may be started, or could once others of them are done, in order;
    why each other open one may not). `begun` names those that go on, which come first, and `passed` gives
    the reason for each one that is passed over whatever the Board says."""
    if closed_to_work(board, epic):
        return [], []
    rows = in_order(board, epic)
    first, taken, found = [t for t in rows if t["key"] in begun], set(begun), None
    inside = [t for t in rows if t["open"] and t["key"] not in taken]

    def why_not(row):
        waits = [b["key"] for b in row["waits_for"] if b["open"]]
        if row["stage"] == "blocked" and not row["questions"] and taken.issuperset(waits):
            row = dict(row, stage="can-start")
        return passed.get(row["key"]) or _why_not(row)
    while found != len(taken):
        found = len(taken)
        taken.update(row["key"] for row in inside if not why_not(row))
    return (first + [row for row in inside if row["key"] in taken],
            [{"key": row["key"], "why": why_not(row)} for row in inside if row["key"] not in taken])


def next_in(board, epic):
    """The ticket of `epic` to work on, and why each one before it in the epic's order was passed over."""
    closed = closed_to_work(board, epic)
    if closed:
        return {"key": "", "skipped": [], "reason": closed}
    inside, skipped = [t for t in in_order(board, epic) if t["open"]], []
    for ticket in sorted(inside, key=lambda t: t["stage"] != "in-progress" or bool(_why_not(t))):
        why = _why_not(ticket)
        if not why:
            return {"key": ticket["key"], "skipped": skipped, "reason": "in progress on this machine"
                    if ticket["stage"] == "in-progress" else "next in the order of " + epic}
        skipped.append({"key": ticket["key"], "why": why})
    return {"key": "", "skipped": skipped, "reason": "no ticket of %s can start" % epic if skipped else
            "%s has no open tickets" % epic}
