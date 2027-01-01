"""The last review of each project, what the owner changed about it, and how the window shows it."""
import hashlib
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from cs_tool import facts as facts_of
from cs_tool import issues, judge, projects, store, summarize, topics

AGAIN_SECONDS = 30 * 60
APPLY_SECONDS = DONE_SECONDS = 24 * 3600
DUE_DAYS = 7
EMPTY = {"project": "", "review": None, "at": 0, "tried": 0, "problem": "",
         "cost": {},        # Claude calls, seconds and tokens of the review
         "rows": {},        # evidence id -> print of the fact at the review
         "seen": {},        # record -> its `updated` when the facts were collected
         "known": {},       # evidence id -> what the window says about it
         "digests": {},     # fix, or "verdict:<record>" -> {evidence id: its state}
         "based": {},       # fix that is applied at once -> its ticket or epic at the review
         "carried": {},     # "<from>><to>" -> {"stamps", "facts"}
         "moved": {}, "typed": {}, "dismissed": {},
         "applying": {},    # fix -> {"file", "at"}; no file: the change is under way in this process
         "done": {},        # fix that was applied at once -> {"text", "undo", "at"}
         "failed": {}}     # fix -> why; {"unsure": why}: it may have been applied all the same


def path(project):
    folder = store.home() / "reviews"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (hashlib.sha256(os.path.normcase(project).encode("utf-8")).hexdigest()[:16] + ".json")


def load(project) -> dict:
    try:
        data = json.loads(store._retry(lambda: path(project).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        data = None
    entry = {**json.loads(json.dumps(EMPTY)), "project": project}
    if isinstance(data, dict):
        entry.update({k: v for k, v in data.items() if k in EMPTY and
                      isinstance(v, (dict, type(None)) if k == "review" else (int, float) if k in ("at", "tried") else type(EMPTY[k]))})
    return entry


def change(project, fn) -> dict:
    """Apply fn to the project's entry under its lock."""
    file = path(project)
    with store._lock(file.with_suffix(".lock")):
        entry = load(project)
        fn(entry)
        store.write_json(file, entry)
    return entry


def due(entry, facts, now, asked) -> bool:
    """Whether to ask Claude: something changed, and the owner asked or the last call is 30 minutes ago. The owner
    needs no change while something cannot be read, or if the last review missed something."""
    unread = facts.get("unread") or []
    if entry["review"] and not facts_of.changes(entry["rows"], facts_of.row_prints(facts, entry["rows"])):
        missed = (entry["review"].get("cut") or {}).get("unread") or []
        if not (asked and (unread or missed)):
            return False
    return bool(asked) or not set(unread) & set(facts_of.STOPS) and now - max(entry["at"], entry["tried"]) >= AGAIN_SECONDS


def _carry_text(source, target, run=None) -> list:
    from cs_tool import merge
    return judge.carry(merge.source_text(source), target, run)


def _pinned(entry, matters) -> dict:
    """The matters the owner typed in or moved a session to."""
    return {m["id"]: {"title": m["title"], "members": m["members"], "typed": entry["typed"].get(m["id"], {})}
            for m in matters if m["id"] in {*entry["typed"], *entry["moved"].values()}}


def run(project, facts, now, ask=None, carry_text=None) -> dict:
    """Review the facts and store the result. A failure keeps the last review and says so."""
    entry = load(project)
    previous = _matters(entry)
    pinned = _pinned(entry, previous)
    used, start = [], time.monotonic()

    def claude(prompt, **options):
        return summarize.run_claude(prompt, usage=used, **options)

    ask = ask or (lambda *a: judge.ask(*a, run=claude))
    carry_text = carry_text or (lambda *a: _carry_text(*a, run=claude))
    try:
        review = judge.check(ask(facts, previous, pinned), facts, previous, pinned)
    except Exception as error:
        kind = _failure(error)
        issues.record("review:" + kind, "degraded", "review", "a review of the project", type(error).__name__,
                      "the window shows the last review")
        why = {"timeout": "Claude did not answer in time", "bad-reply": "Claude's answer could not be used"}.get(
            kind, "Claude could not be asked")
        return change(project, lambda e: e.update(tried=now, problem="The review failed: %s." % why))
    carried = _carries(review, entry["carried"], carry_text)
    cost = {"calls": len(used), "seconds": round(time.monotonic() - start), **{k: sum(u[k] for u in used) for k in ("input", "output")}}
    known, digests = facts_of.evidence(facts), {}
    for rec, row in review["verdicts"].items():
        digests["verdict:" + rec] = {i: _digest(i, known, facts, True) for i in row["evidence"]}
    for fix in review["fixes"]:
        digests[fix["id"]] = {i: _digest(i, known, facts, False) for i in fix["evidence"]}

    def apply(e):
        if e["typed"] or e["moved"]:
            # What the owner placed after the facts were collected is not in them.
            known_recs = {r["rec"] for r in facts["sessions"] + facts["notes"]}
            late = [{"id": "rec:" + r, "rec": r, "text": "", "due": "", "updated": 0} for r in e["moved"] if r not in known_recs and _open(r)]
            judge.restore(review, {**facts, "notes": facts["notes"] + late}, _matters(e), _pinned(e, _matters(e)))
        _reworded(e, review)
        cited = {i for rows in (review["matters"], review["verdicts"].values(), review["fixes"]) for r in rows for i in r["evidence"]}
        cited |= {m["next"]["target"] for m in review["matters"]}       # the window names and links these too
        cited |= {kind + f["args"]["key"] for f in review["fixes"] if "key" in f["args"] for kind in ("ticket:", "epic:")}
        ids = {m["id"]: m for m in review["matters"]}
        e.update(review=review, rows=facts_of.row_prints(facts, e["rows"]), at=now, tried=now, problem="", carried=carried, cost=cost,
                 known={i: known[i] for i in cited if i in known}, digests=digests, based={f["id"]: _based(f, facts) for f in review["fixes"] if f["kind"] in ("set_ticket_status", "close_epic")},
                 seen={r["rec"]: r["updated"] for r in facts["sessions"] + facts["notes"]})
        e["typed"] = {m: t for m, t in e["typed"].items() if m in ids}
        e["moved"] = {r: m for r, m in e["moved"].items() if m in ids and _open(r)}
        e["done"] = {i: d for i, d in e["done"].items() if now - d["at"] < DONE_SECONDS}
        fixes = {f["id"] for f in review["fixes"]}
        # What a ticket was refused for rests on the last review; what a session said still holds.
        e["failed"] = {i: why for i, why in e["failed"].items() if i in fixes and i not in e["based"]}

    return change(project, apply)


def _open(rec) -> bool:
    found = store.load(rec)
    return bool(found) and found["state"] == "open"


def _failure(error) -> str:
    return ("timeout" if isinstance(error, subprocess.TimeoutExpired) else
            "bad-reply" if isinstance(error, ValueError) else "claude-failed")


def _based(fix, facts) -> dict:
    """What `fixes` compares with the ticket list before it applies the fix."""
    key = fix["args"]["key"]
    if fix["kind"] == "set_ticket_status":
        row = next(t for t in facts["tickets"] if t["key"] == key)
        return {"stage": row["status"], "begun": row["claimed"], "text_sha": row.get("text_sha") or ""}
    epic = next(e for e in facts["epics"] if e["key"] == key)
    return {"tickets": [t["key"] for t in facts["tickets"] if t["epic"] == key], "goal_state": epic.get("goal_state") or "",
            "open": " ".join(line for line in epic["next"] if line.startswith("Done when"))}


def _digest(ident, known, facts, turns):
    """What must change before a dismissed proposal returns. For a fix, more work in a session is no news."""
    if ident.startswith("rec:"):
        return next((str(r["updated"]) for r in facts["sessions"] + facts["notes"] if r["id"] == ident), "") if turns else ""
    if ident.startswith("src:"):        # a thread keeps its id when a reply comes in
        item = next(i for i in facts["items"] if i["id"] == ident)
        return hashlib.sha256(json.dumps([item["state"], item["time"], item["text"]]).encode("utf-8")).hexdigest()[:12]
    return known[ident]["state"]


def _reworded(entry, review):
    """The same fact in other words has another id: its dismissal moves along."""
    fixes = {f["id"]: f for f in review["fixes"]}
    for ident, row in list(entry["dismissed"].items()):
        if row.get("source") and ident not in fixes:
            match = next((f for f in fixes.values() if f["kind"] == "add_fact" and f["args"]["source"] == row["source"]
                          and f["id"] not in entry["dismissed"]), None)
            if match:
                entry["dismissed"][match["id"]] = entry["dismissed"].pop(ident)


def _carries(review, cache, carry_text) -> dict:
    """Fill the details of every merge. Nothing to carry: a close. Details that cannot be read: keep."""
    merges = [(rec, row) for rec, row in review["verdicts"].items() if row["verdict"] == "merge"]
    out = {}

    def one(pair):
        rec, row = pair
        source, target = store.load(rec), store.load(row["target"])
        key = "%s>%s" % (rec, row["target"])
        stamps = [source["updated"], target["updated"]]
        old = cache.get(key)
        return key, stamps, old["facts"] if old and old["stamps"] == stamps else carry_text(source, target)

    with ThreadPoolExecutor(3) as pool:
        jobs = [(row, pool.submit(one, (rec, row))) for rec, row in merges]
        for row, job in jobs:
            try:
                key, stamps, found = job.result()
            except Exception as error:
                issues.record("review:carry-" + _failure(error), "degraded", "details for a merge", "at most 8 details",
                              type(error).__name__, "the session is not offered for closing")
                row.update(verdict="keep", target="")
                continue
            out[key] = {"stamps": stamps, "facts": found}
            row.update(carry=found) if found else row.update(verdict="close", target="")
    return out


def _matters(entry) -> list:
    """The matters of the last review with the owner's moves."""
    if not entry["review"]:
        return []
    out = [dict(m, members=[r for r in m["members"] if entry["moved"].get(r, m["id"]) == m["id"]])
           for m in entry["review"]["matters"]]
    for m in out:
        m["members"] += [r for r, to in entry["moved"].items() if to == m["id"] and r not in m["members"]]
    return out


# ---- the owner's corrections


def _real(entry, matter):
    found = next((m for m in _matters(entry) if m["id"] == matter and matter != judge.UNSORTED), None)
    if not found:
        raise ValueError("no such matter")
    return found


def add_note(project, matter, text, due) -> dict:
    """A note that the owner put in a matter: reviews leave it there, like a moved session."""
    note = {}

    def apply(entry):
        _real(entry, matter)
        note.update(store.add_note(text, due=due, project=project))
        entry["moved"][note["id"]] = matter

    change(project, apply)
    return note


def move(project, rec, matter):
    def apply(entry):
        _real(entry, matter)
        found = store.load(rec)
        if not found or found["state"] != "open" or projects.of(found) != project:
            raise ValueError("no such session")
        entry["moved"][rec] = matter

    change(project, apply)


def type_next(project, matter, text, move, person):
    """The owner's own next step and move for a matter. All empty: the review decides again."""
    text, person = " ".join(text.split()), " ".join(person.split())
    if move not in ("", *judge.MOVES):
        raise ValueError("no such move")

    def apply(entry):
        _real(entry, matter)
        entry["typed"].pop(matter, None)
        if text or move:
            entry["typed"][matter] = {"next": text, "move": move, "person": person if move == "person" else ""}

    change(project, apply)


def dismiss(project, ident, back=False):
    """The owner does not want this proposal. It returns only with evidence that is new since now."""
    def apply(entry):
        if back:
            entry["dismissed"].pop(ident, None)
            return
        if ident not in entry["digests"]:
            raise ValueError("no such proposal")
        fix = next((f for f in entry["review"]["fixes"] if f["id"] == ident), None)
        source = fix["args"]["source"] if fix and fix["kind"] == "add_fact" else ""
        entry["dismissed"][ident] = {"seen": entry["digests"][ident], "source": source}

    change(project, apply)


def _dismissed(entry, ident) -> bool:
    row = entry["dismissed"].get(ident)
    return bool(row) and all(row["seen"].get(i) == d for i, d in entry["digests"].get(ident, {}).items())


# ---- what the window shows


def present(entry, facts, records, states, today=None, now=0) -> dict:
    """The page of one project. `facts` are the newest collected ones, or None; `records` may hold other projects'."""
    today = today or date.today()
    mine = {r["id"]: r for r in records if r["state"] == "open" and projects.of(r) == entry["project"]}
    views = {i: topics.view(r, states, today) for i, r in mine.items()}
    if not entry["review"]:
        return _plain(mine, views, today)
    checker = judge._Check(facts) if facts else None
    review, matters = entry["review"], []
    quoted = facts_of.evidence(facts, quote=True) if facts else {}
    known = {i: dict(k, label=quoted[i]["label"]) if i.startswith("src:") and i in quoted else k for i, k in entry["known"].items()}
    placed = set()
    for m in _matters(entry):
        if m["id"] == judge.UNSORTED:
            continue
        ended = m["members"] and not any(r in mine for r in m["members"])
        m["members"] = [r for r in m["members"] if r in mine]
        placed.update(m["members"])
        if ended and m["next"]["kind"] not in ("read_draft", "open_pr", "start_ticket", "finish_run"):
            continue
        matters.append(m)
    rest = sorted((r for r in mine if r not in placed), key=lambda r: mine[r]["updated"], reverse=True)
    if rest:
        matters.append(judge.unsorted(rest))
    home = {r: m["id"] for m in matters for r in m["members"]}
    out = []
    for m in matters:
        typed = entry["typed"].get(m["id"])
        step, move, person = m["next"], m["move"], m["person"]
        if checker:
            step = checker.next_step(step)
        if step["kind"] == "open_session" and step["target"][len("rec:"):] not in mine:
            step = dict(step, kind="none", target="")
        if m["id"] == judge.UNSORTED:
            groups = {views[r]["group"] for r in m["members"]}
            move = "you" if "you" in groups else "parked"
        if typed:
            step = {"text": typed["next"], "kind": "none", "target": ""} if typed["next"] else step
            move, person = (typed["move"], typed["person"] or "someone") if typed["move"] else (move, person)
        mark, now_due = _due([mine[r] for r in m["members"]], today)
        move = "you" if now_due else move
        out.append(dict(m, next=step, move=move, person=person if move == "person" else "", due=mark, typed=bool(typed), typed_next=bool(typed and typed["next"]),
                        members=[_row(r, entry, mine, views, home) for r in m["members"]]))
    direct = facts["apply"].get("direct") if facts else None
    fixes, away, direct = [], [], direct if isinstance(direct, list) else []
    for fix in review["fixes"]:
        # Applied after the facts of this review were collected: it still rests on the old ones.
        if fix["id"] in entry["done"] and entry["done"][fix["id"]]["at"] >= entry["at"]:
            continue
        if checker and not checker.possible(fix["kind"], fix["args"]):
            continue
        row = dict(fix, text=_fix_text(fix, known), state="", note="", direct=fix["kind"] in direct)
        applying = entry["applying"].get(fix["id"])
        if _dismissed(entry, fix["id"]):
            away.append({"id": fix["id"], "text": row["text"], "reason": fix["reason"]})
            continue
        if applying and now - applying["at"] < APPLY_SECONDS:
            row["state"] = "applying"
        elif fix["id"] in entry["failed"]:
            why = entry["failed"][fix["id"]]
            row.update(state="failed", note=why["unsure"] if isinstance(why, dict) else why, unsure=isinstance(why, dict))
        row["matter"] = row["matter"] if any(m["id"] == row["matter"] for m in out) else ""
        fixes.append(row)
    away += [{"id": "verdict:" + r, "text": 'Close "%s"' % views[r]["title"], "reason": v["reason"]}
             for r, v in review["verdicts"].items()
             if r in mine and v["verdict"] in ("close", "merge") and _dismissed(entry, "verdict:" + r)]
    return {"reviewed": True, "overview": review["overview"], "matters": out, "groups": _groups(out), "fixes": fixes,
            "dismissed": away, "evidence": known,
            "applied": [{"id": i, "text": d["text"], "undo": bool(d["undo"])} for i, d in entry["done"].items()
                        if now - d["at"] < DONE_SECONDS]}


def outdated(entry, rec, runtime) -> bool:
    """A proposal to close `rec` no longer holds: it went on since the review, or Claude may be working in it."""
    return rec["updated"] > entry["seen"].get(rec["id"], 0) or rec["kind"] == "session" and runtime in ("running", "unknown")


def _row(rec, entry, mine, views, home) -> dict:
    """A session or note of a matter, with the verdict as far as it still holds."""
    row = dict(entry["review"]["verdicts"].get(rec) or judge._keep(), id=rec)
    target = row["target"]
    if row["verdict"] in ("close", "merge") and (outdated(entry, mine[rec], views[rec]["runtime"])
                                                 or _dismissed(entry, "verdict:" + rec)):
        row["verdict"] = "keep"
    if row["verdict"] == "merge" and (target not in mine or home.get(target) != home[rec]):
        row["verdict"] = "keep"
    return row if row["verdict"] == "merge" else dict(row, target="", carry=[])


def _due(records, today):
    """(what the matter says about its notes' dates, whether one has come). A rule, not a judgement."""
    dates = [r["due"] for r in records if r["kind"] == "note" and r["due"]]
    first = min(dates, default="")
    if not first or first > (today + timedelta(DUE_DAYS)).isoformat():
        return "", False
    if first > today.isoformat():
        return "due " + first, False
    return ("due today" if first == today.isoformat() else "overdue since " + first), True


def _groups(matters) -> list:
    out = [{"title": "Your move", "move": "you", "matters": [m["id"] for m in sorted(
        (m for m in matters if m["move"] == "you"), key=lambda m: not m["due"])]}]
    people = {}
    for m in matters:
        if m["move"] == "person":
            people.setdefault(m["person"].lower(), (m["person"], []))[1].append(m["id"])
    out += [{"title": "Waiting for " + name, "move": "person", "matters": ids} for name, ids in people.values()]
    out.append({"title": "Parked", "move": "parked", "matters": [m["id"] for m in matters if m["move"] == "parked"]})
    return [g for g in out if g["matters"]]


def _plain(mine, views, today) -> dict:
    """Without a review: every session and note by itself, in the groups of the terminal list."""
    matters, groups = [], []
    for (group, title), move in zip(topics.GROUPS, ("you", "person", "parked")):
        rows = sorted((v for v in views.values() if v["group"] == group), key=lambda v: v["updated"], reverse=True)
        for v in rows:
            matters.append(dict(judge.unsorted([dict(judge._keep(), id=v["id"])]), id="rec:" + v["id"], title=v["title"],
                                state=v["context"], move=move, person=v["person"], due=_due([mine[v["id"]]], today)[0],
                                typed=False, typed_next=False, next={"text": v["action"], "kind": "none" if v["kind"] == "note" else "open_session",
                                                   "target": "" if v["kind"] == "note" else "rec:" + v["id"]}))
        if rows:
            groups.append({"title": title, "move": move, "matters": ["rec:" + v["id"] for v in rows]})
    return {"reviewed": False, "overview": "", "matters": matters, "groups": groups, "fixes": [], "dismissed": [],
            "applied": [], "evidence": {}}


def _fix_text(fix, known) -> str:
    args = fix["args"]
    if fix["kind"] == "add_fact":
        return "Add to the project's knowledge: " + args["fact"]
    prefix = "epic:" if fix["kind"] == "close_epic" else "ticket:"
    title = known.get(prefix + args["key"], {}).get("label") or args["key"]
    return {"set_ticket_status": "Mark %s as %s" % (title, args.get("status")),
            "close_epic": "Close the epic %s" % title,
            "clear_run": "Clear the stopped run of %s" % title}[fix["kind"]]
