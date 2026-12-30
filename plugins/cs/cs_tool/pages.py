"""The project pages of the window: collect facts, review them when that is due, and compose what is shown."""
import threading
import time

from cs_tool import card, facts, fixes, issues, projects, review, store

COLLECT_SECONDS = 60    # window focus and repeated looks collect at most this often per project
WAIT_SECONDS = 100      # for a collect that a click needs


class Pages:
    """One entry per project the owner looked at. `summarize(project)` brings session summaries up to date."""

    def __init__(self, summarize, wake, clock=time.time):
        self.summarize, self.wake, self.clock = summarize, wake, clock
        self.lock, self.entries = threading.Condition(), {}

    # ---- collecting and reviewing

    def look(self, project, states, asked=False, judge=True):
        """The owner looks at the project. `asked`: they want it fresh. `judge` False: never start a review."""
        since = projects.visit(project, self.clock()) if judge else None
        with self.lock:
            entry = self.entries.get(project)
            if entry is None:
                if not judge:
                    return
                entry = self.entries[project] = {"state": "idle", "facts": None, "at": None, "asked": False, "judge": False,
                                                 "since": since}
            entry["since"] = since or entry["since"]
            entry["asked"] = entry["asked"] or asked
            entry["judge"] = entry["judge"] or judge
            fresh = entry["at"] is not None and self.clock() - entry["at"] < COLLECT_SECONDS
            if entry["state"] != "idle" or (fresh and not asked):
                return
            entry["state"] = "collecting"
        threading.Thread(target=self._work, args=(project, entry, states), daemon=True).start()
        self.wake()

    def _work(self, project, entry, states):
        try:
            if entry["judge"]:
                self.summarize(project)
            found = facts.collect(project, store.all_records()[0], states(), entry["since"])
            now = self.clock()
            fixes.results(project, now)
            with self.lock:
                entry.update(facts=found, at=now)
                self.lock.notify_all()
                go = entry["judge"] and review.due(review.load(project), facts.fingerprint(found), now, entry["asked"])
                entry["state"] = "reviewing" if go else "collecting"
            self.wake()
            if go:
                review.run(project, found, now)
        except Exception as e:
            issues.crash("window-review", e, "the project page keeps its last state")
        finally:
            with self.lock:
                entry.update(state="idle", asked=False, judge=False)
                self.lock.notify_all()
            self.wake()

    def ready(self, project, states):
        """The newest facts, collected now if there are none (the server was restarted). None if that fails."""
        self.look(project, states)
        with self.lock:
            entry = self.entries[project]
            self.lock.wait_for(lambda: entry["facts"] or entry["state"] == "idle", WAIT_SECONDS)
            return entry["facts"]

    def busy(self) -> bool:
        with self.lock:
            return any(entry["state"] != "idle" for entry in self.entries.values())

    # ---- showing

    def views(self, records, states) -> dict:
        with self.lock:
            entries = {p: dict(e) for p, e in self.entries.items()}
        return {project: self.view(project, entry, records, states) for project, entry in entries.items()}

    def view(self, project, entry, records, states):
        found, now = entry["facts"], self.clock()
        stored = review.load(project)
        if stored["applying"]:
            fixes.results(project, now)
            stored = review.load(project)
        page = review.present(stored, found, records, states, now=now)
        closed = [line["text"] for s in card.cs_sections(project, entry["since"], records) if s["title"] == "Closed topics"
                  for line in s["lines"]]
        page.update(
            state=entry["state"], reviewed=projects._iso(stored["at"]) if stored["review"] else "",
            changes=_changes(stored, found), warnings=(found["warnings"] if found else []) + list(filter(None, [stored["problem"]])),
            plan=plan(found, page["parked"]) if found else [], tickets_synced=found["tickets_synced"] if found else "",
            done=(found["done"] if found else []) + closed, since=entry["since"],
            talk=bool(found and found["prompts"].get("talk")))
        cut = (stored["review"] or {}).get("cut") or {"notes": [], "sources": []}
        page["warnings"] += cut["notes"]
        page["with"] = [s for s in dict.fromkeys(i["source"] for i in found["items"]) if s not in cut["sources"]] if found else []
        return page


def _changes(stored, found) -> int:
    """How many facts differ from those of the last review."""
    if not (stored["review"] and found):
        return 0
    new, old = facts.row_prints(found), stored["rows"]
    return sum(new.get(i) != old.get(i) for i in new.keys() | old.keys())


def summary(known, records, states, now) -> list:
    """All projects, from their last reviews. Asks and collects nothing."""
    out = []
    for project in known:
        stored = review.load(project)
        groups = review.present(stored, None, records, states, now=now)["groups"]
        out.append({"project": project, "moves": sum(len(g["matters"]) for g in groups if g["move"] == "you"),
                    "waiting": [g["title"].replace("Waiting for ", "") for g in groups if g["move"] == "person"] if stored["review"] else [],
                    "reviewed": projects._iso(stored["at"]) if stored["review"] else ""})
    return out


def plan(found, parked) -> list:
    """Every open ticket under its open epic, then those without one."""
    epics = {e["key"]: e for e in found["epics"]}
    groups = {k: {"key": k, "title": e["title"], "note": "", "tickets": []} for k, e in epics.items() if e["open"]}
    rest = {"key": "", "title": "No open epic", "note": "", "tickets": []}
    for t in found["tickets"]:
        if t["resolved"] or t["key"] in epics:
            continue
        why = "Already started" if t["claimed"] else t["blocked"] or parked.get(t["key"], "")
        groups.get(t["epic"], rest)["tickets"].append(
            {"key": t["key"], "title": t["title"], "status": t["status"], "why": why, "url": t["url"],
             "start": not why and bool(found["prompts"].get("start"))})
    out = list(groups.values()) + ([rest] if rest["tickets"] else [])
    for g in out:
        count, ready = len(g["tickets"]), sum(t["start"] for t in g["tickets"])
        g["note"] = "No open ticket" if not count else "%d open ticket%s, %s can start" % (
            count, "" if count == 1 else "s", ready or "none")
    return out
