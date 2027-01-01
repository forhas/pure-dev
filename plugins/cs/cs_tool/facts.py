"""Everything a review of one project may rest on: cs's own records and what the repository prints."""
import hashlib
import json
import time

from cs_tool import card, issues, projects, summarize, topics

TIMEOUT = 90
CLOSED_DAYS = 14
PROMPT_CHARS = 200000
FIELD_CHARS = 2000
SECTIONS = {  # section -> (text fields, true/false fields) that cs reads
    "tickets": (("id", "key", "title", "status", "epic", "url", "blocked"), ("resolved", "claimed")),
    "epics": (("id", "key", "title", "brief_date"), ("open",)),
    "runs": (("id", "key", "state", "phase"), ("live", "pr_merged", "clearable")),
    "prs": (("id", "title", "state", "branch", "url"), ("draft",)),
    "items": (("id", "source", "state", "time", "people", "subject", "text", "link"), ()),
}
PREFIX = {"tickets": "ticket:", "epics": "epic:", "runs": "run:", "prs": "pr:", "items": "src:"}      # of the ids
NAMES = {"prs": "pull requests", "items": "messages", "done": "finished work"}
BRIEF = ("brief_date", "threads")       # of an epic: what comes from its brief, not from GitHub
STOPS = ("tickets", "epics", "runs", "prs")     # no review starts by itself while one of these could not be read
RESET = ("runs", "prs")     # while unread, their rows say less than they did, not only fewer things
VOLATILE = ("age_days", "live", "running", "text_sha")
UPDATE = "This project's notion-dev is too old to report tickets, mail and runs here. Update it, then start a session there."


def collect(project, records, states, since) -> dict:
    found, problem = _provided(project, since)
    found["warnings"] = found["warnings"] + ([problem] if problem else [])
    mine = [r for r in records if projects.of(r) == project]
    now = time.time()
    found.update(sessions=[], notes=[], closed=[], since=since)
    for rec in sorted(mine, key=lambda r: r["updated"], reverse=True):
        v = topics.view(rec, states)
        if rec["state"] == "done":
            if now - rec["closed_at"] < CLOSED_DAYS * 86400:
                found["closed"].append(v["title"])
        elif rec["kind"] == "note":
            found["notes"].append({"id": "rec:" + rec["id"], "rec": rec["id"], "text": rec["first_prompt"],
                                   "due": rec["due"], "updated": rec["updated"]})
        else:
            found["sessions"].append({
                "id": "rec:" + rec["id"], "rec": rec["id"], "title": v["title"], "topic": rec["topic"],
                "status": rec["manual_status"] or rec["status"], "person": v["person"],
                "action": rec["action"] or rec["next_step"], "later": rec["later"], "context": v["context"],
                "refs": rec["refs"], "received": [f for c in rec["carry"] for f in c.get("facts", [])], "typed_next": rec["manual_next"], "updated": rec["updated"],
                "running": v["runtime"] == "running",
                "unread": summarize.needs_refresh(rec)})     # newer turns that the summary does not know
    return found


def _provided(project, since):
    """(Facts v1, what went wrong or "")"""
    empty = {"version": 1, "project": projects.name(project), "generated": "", "tickets_synced": "", "done": [],
             "warnings": [], "unread": [], "prompts": {}, "apply": {}, **{name: [] for name in SECTIONS}}
    if not card.has_provider(project):
        return empty, ""
    argv, problem = card.command(project, "facts")
    kind = "provider"
    if argv:
        result, kind, problem = card.execute(project, argv + ["--since", since, "--root", str(project)], TIMEOUT)
        if not problem:
            if _valid(result):
                return {**empty, **result}, ""
            kind, problem = "invalid-facts", "it printed something else than facts"
    elif not problem:
        return empty, UPDATE
    # The problem may quote the command's output, which quotes the owner's work: the log gets the kind only.
    issues.record("facts:" + kind, "failed", "facts command of the provider", "the project's facts", kind,
                  "the review knows only cs's own records")
    return {**empty, "unread": [*SECTIONS]}, "Tickets, mail and runs could not be read: %s" % problem


def _valid(result) -> bool:
    if not isinstance(result, dict) or result.get("version") != 1:
        return False
    texts = lambda value: isinstance(value, list) and all(isinstance(v, str) for v in value)
    return (all(isinstance(result.get(name), list) and all(
                    isinstance(row, dict) and all(isinstance(row.get(k), str) for k in text)
                    and all(isinstance(row.get(k), bool) for k in flags) for row in result[name])
                for name, (text, flags) in SECTIONS.items())
            and all(texts(e.get("next")) and texts(e.get("threads")) for e in result["epics"])
            and all(texts(result.get(k)) for k in ("done", "warnings"))
            and texts(result.get("unread", []))
            and all(isinstance(result.get(k, {}), dict) for k in ("prompts", "apply"))
            and all(isinstance(result.get(k, ""), str) for k in ("project", "generated", "tickets_synced")))


def _print(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def names(sections) -> str:
    return ", ".join(NAMES.get(name, name) for name in sections)


def missed(sections, warnings) -> str:
    """The line of the window. The reasons stand in `warnings`, which it shows as well. An older notion-dev gives none
    for the finished work: then `git fetch` failed."""
    hint = " Run \"git fetch\" in the project's folder to see why." if sections == ["done"] and not warnings else ""
    return "The last review did not see everything. This could not be read: %s.%s" % (names(sections), hint)


def _bare(epic) -> bool:
    return not any(epic[k] for k in BRIEF)


def filled(found, last):
    """What the window shows: where something could not be read now, what the last facts said about it."""
    unread = found.get("unread") or []
    if not (last and unread):
        return found
    out = {**found, **{k: found[k] or last[k] for k in ("prompts", "apply")}}       # the offer outlives the connection
    for name in unread:
        if name in SECTIONS:
            now, then = ({r["id"]: r for r in f[name]} for f in (found, last))
            if name == "epics":     # what GitHub says is new, the brief is missing
                now = {i: {**r, **{k: then[i][k] for k in BRIEF}} if _bare(r) and i in then else r for i, r in now.items()}
            out[name] = list(({**now, **then} if name in RESET else {**then, **now}).values())
    return out


def row_prints(facts, old=None) -> dict:
    """Id -> what of the row a review could judge differently when it changes. A ticket's text is there only as
    its `text_sha`, after a colon: how much of the text is told depends on the other tickets and the connection.

    What could not be read now is taken from `old`: texts, the rows that are missing in a section of `unread`, all
    rows of RESET, and epics without their brief. A later look finds what changed meanwhile, and an outage is no change."""
    old, unread = old or {}, facts.get("unread") or []
    new = {row["id"]: _print({k: v for k, v in row.items() if k not in VOLATILE and not (name == "tickets" and k == "text")})[:12]
           + (":" + str(row["text_sha"])[:12] if row.get("text_sha") else "")
           for name in (*SECTIONS, "sessions", "notes") if not (name in unread and name in RESET)
           for row in facts[name]}
    new = {i: p if ":" in p else p + "".join(old.get(i, "").partition(":")[1:]) for i, p in new.items()}
    gone = tuple(PREFIX[name] for name in unread if name in PREFIX)
    bare = {e["id"] for e in facts["epics"] if _bare(e)} if "epics" in unread else ()
    return {**new, **{i: p for i, p in old.items() if i.startswith(gone) and (i not in new or i in bare)}}


def _same(old, new) -> bool:
    """A print without the text's part says nothing about the text."""
    (row, _, text), (other, _, now) = (p.partition(":") for p in (old, new))
    return row == other and (text == now or not text or not now)


def changes(old, new) -> int:
    """How many rows differ between two results of `row_prints`."""
    return sum(i not in old or i not in new or not _same(old[i], new[i]) for i in old.keys() | new.keys())


def evidence(facts, quote=False) -> dict:
    """Every id a review may cite, with what the window says about it. `quote`: a message without a subject
    shows its first line; never store that."""
    def day(seconds):
        return time.strftime("%Y-%m-%d", time.localtime(seconds))

    out = {}
    def put(row, kind, label, date="", state="", link=""):
        out[row["id"]] = {"kind": kind, "date": date, "label": " ".join(label.split()), "state": state, "link": link}

    for t in facts["tickets"]:
        put(t, "ticket", "%s %s" % (t["key"], t["title"]), state=t["status"], link=t["url"])
    for e in facts["epics"]:
        put(e, "epic", "%s %s" % (e["key"], e["title"]), e["brief_date"], "open" if e["open"] else "closed")
    for r in facts["runs"]:
        put(r, "run", r["key"], state=r["state"])
    for p in facts["prs"]:
        put(p, "pull request", "#%s %s" % (p.get("number"), p["title"]), state="draft" if p["draft"] else p["state"].lower(),
            link=p["url"])
    for i in facts["items"]:
        first = quote and next((s.strip() for s in i["text"].splitlines() if s.strip()), "")[:160]
        put(i, i["source"], (i["subject"] or first or "message") + (" (%s)" % i["people"] if i["people"] else ""), i["time"], i["state"], i["link"])
    for s in facts["sessions"]:
        put(s, "session", s["title"], day(s["updated"]))
    for n in facts["notes"]:
        put(n, "note", n["text"][:160], day(n["updated"]))
    return out


def for_prompt(facts):
    """(the facts as JSON text, what was left out: {"records": ids, "sources": those without any message, "unread": sections, "notes"}).
    Resolved tickets go first, then the oldest sessions down to 50, then the oldest messages, then more sessions."""
    def lean(row):
        return {k: v[:FIELD_CHARS] if isinstance(v, str) and k != "text" else v for k, v in row.items()
                if v not in ("", [], None) and k not in ("url", "link", "rec", "updated", "kind", "text_sha")}

    def size(row):
        return len(json.dumps(row, ensure_ascii=False)) + 2

    stamp = lambda s: time.strftime("%Y-%m-%d %H:%M", time.localtime(s["updated"]))
    body = {k: facts[k] for k in ("project", "tickets_synced", "warnings")}
    body.update({k: facts[k][:100] for k in ("done", "closed")})
    body.update({k: [lean(row) for row in facts[k]] for k in ("epics", "runs", "prs", "tickets")})
    body["notes"] = [dict(lean(n), last_change=stamp(n)) for n in facts["notes"]]
    sessions = sorted(facts["sessions"], key=lambda s: s["updated"], reverse=True)
    body["sessions"] = [dict(lean(s), last_active=stamp(s)) for s in sessions]
    body["items"] = [lean(i) for i in sorted(facts["items"], key=lambda i: i["time"].replace("T", " "), reverse=True)]
    over = size(body) + 1000 - PROMPT_CHARS       # room for the notes
    left = {"tickets": [], "sessions": [], "items": []}

    def drop(name, keep=0, rows=None):
        nonlocal over
        rows = body[name] if rows is None else rows
        while over > 0 and len(rows) > keep:
            row = rows.pop()
            over -= size(row)
            left[name].append(row)

    finished = [t for t in body["tickets"] if t.get("resolved")]
    total = {"tickets": len(finished), "sessions": len(sessions)}
    drop("tickets", rows=finished)
    gone = {t["id"] for t in left["tickets"]}
    body["tickets"] = [t for t in body["tickets"] if t["id"] not in gone]
    drop("sessions", keep=50)
    drop("items")
    drop("sessions")
    notes = ["%d of %d %s" % (len(left[name]), total[name], what)
             for name, what in (("sessions", "sessions"), ("tickets", "finished tickets")) if left[name]]
    sources = {}
    for row in left["items"]:
        sources[row["source"]] = sources.get(row["source"], 0) + 1
    all_of = {name: sum(i["source"] == name for i in facts["items"]) for name in sources}
    back_to = {row["source"]: row.get("time", "")[:10] for row in body["items"]}        # the last one is the oldest that stays
    notes += ["%d of %d messages or threads from %s%s" % (n, all_of[name], name, " (read back to %s)" % back_to[name] if back_to.get(name) else "")
              for name, n in sources.items()]
    notes = ["The project is too large for one review: %s were left out." % ", ".join(notes)] if notes else []
    unread = facts.get("unread") or []
    if unread:
        notes.insert(0, "The review did not see everything. This could not be read: %s." % names(unread))
    body["warnings"] = body["warnings"] + notes
    return json.dumps(body, ensure_ascii=False), {
        "records": [row["id"][len("rec:"):] for row in left["sessions"]],
        "sources": [name for name, n in sources.items() if n == all_of[name]], "unread": unread, "notes": notes}
