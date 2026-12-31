"""`tickets make`: turns a plan the owner agreed to into an epic and its tickets.

The plan is saved before the first write and its file goes away with the last one, so any later session can
finish what a stop left. Every step looks at what is there already: nothing is made twice.

  {"epic": {"title": …, "text": "## Goal …", "done_when": [1, 3, "<a condition outside the tickets>"]},
   "tickets": [{"title": …, "type": …, "text": …, "waits_for": [1, "SHOP-9"]}, …]}

A number is a ticket of the plan, counted from 1. "epic" is the key of one that is there, or left out for tickets
without an epic. In an epic that is there, "before": "SHOP-12" puts a ticket in front of that one.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import re

from card import read_object
from github import Unavailable
import ticket_model as model
from ticket_store import CHILD_LIMIT, Refused

WAIT = 10
PARTS = {"plan": {"epic", "tickets"}, "epic": {"title", "text", "done_when"},
         "ticket": {"title", "type", "text", "waits_for", "before"}}


def folder(root):
    from workflow import local_dir
    path = local_dir(root) / "drafts"
    path.mkdir(exist_ok=True)
    return path


@contextmanager
def alone(home):
    from runtime import Invalid, state_lock
    lock = state_lock(home / ".lock", WAIT)
    try:
        lock.__enter__()
    except Invalid:
        raise Refused("Another session is making tickets now: try again when it is done.")
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def need(ok, what):
    if not ok:
        raise Refused("The plan cannot be used: %s." % what)


def number(value):
    return isinstance(value, int) and not isinstance(value, bool)


def parts(value, name):
    need(isinstance(value, dict), "a%s %s is an object" % ("n" if name == "epic" else "", name))
    unknown = sorted(set(value) - PARTS[name])
    need(not unknown, "a%s %s has no %s" % ("n" if name == "epic" else "", name, ", ".join(unknown)))
    for part in PARTS[name] & {"title", "type", "text"}:
        need(isinstance(value.get(part), str) and value[part].strip(), "a%s %s needs a %s" % (
            "n" if name == "epic" else "", name, part))


def with_list(text, plan, key):
    """The epic's text with its "Done when" list. `key`: the key of a ticket by its number in the plan."""
    rows = ["- [%s] %s" % (key(one), "verdict recorded" if plan["tickets"][one - 1]["type"].strip().lower() == "research"
                           else "resolved") if number(one) else "- external: %s — open" % one
            for one in plan["epic"]["done_when"]]
    goal = model.sections(text).get("Goal", "")
    return model.with_section(text, "Goal", goal + "\n\nDone when:\n" + "\n".join(rows))


def check(store, plan):
    """Refuses what could not be finished, as far as it shows without GitHub."""
    parts(plan, "plan")
    tickets, epic = plan.get("tickets"), plan.get("epic")
    need(isinstance(tickets, list) and tickets, "it needs at least one ticket")
    for at, ticket in enumerate(tickets, 1):
        parts(ticket, "ticket")
        store.worded(ticket["title"], ticket["type"], ticket["text"])
        need(ticket["type"].strip().lower() != "epic", "an epic goes under epic, not under tickets")
        waits = ticket.get("waits_for", [])
        need(isinstance(waits, list) and all(number(one) or isinstance(one, str) for one in waits),
             "waits_for is a list of numbers and keys")
        need(all(1 <= one < at for one in waits if number(one)),
             "ticket %d can only wait for one before it: put it after those" % at)
        need("before" not in ticket or isinstance(epic, str) and isinstance(ticket["before"], str),
             "before is a key, for a ticket of an epic that is there")
    if epic is None or isinstance(epic, str) and epic.strip():
        return
    parts(epic, "epic")
    need(len(tickets) <= CHILD_LIMIT, "GitHub allows %d tickets in an epic" % CHILD_LIMIT)
    store.worded(epic["title"], "epic", epic["text"])
    listed = epic.get("done_when")
    need(isinstance(listed, list) and any(map(number, listed))
         and all(1 <= one <= len(tickets) if number(one) else isinstance(one, str) and one.strip() and "\n" not in one
                 for one in listed), "done_when is a list of ticket numbers and conditions, with at least one number")
    need(model.sections(epic["text"]).get("Goal"), "the text of the epic needs its ## Goal")
    need(model.done_when(model.goal_lines(epic["text"]))[0] is None, 'the "Done when" list goes into done_when')
    try:
        made = with_list(epic["text"], plan, lambda one: "KEY-%d" % one)
    except ValueError as error:
        raise Refused(str(error))
    store.worded(epic["title"], "epic", made)
    items, errors = model.done_when(model.goal_lines(made))
    need(not errors and len(items or ()) == len(listed), "a condition in done_when cannot be read back")


def check_board(store, plan):
    board, tickets, epic = store.load(), plan["tickets"], plan.get("epic")
    there = isinstance(epic, str)
    store.check([one for ticket in tickets for one in ticket.get("waits_for", []) if not number(one)],
                epic.strip() if there else "", len(tickets))
    for ticket in tickets:
        if "before" in ticket:
            key = ticket["before"].strip().upper()
            need(key in [row["key"] for row in board["tickets"] if row["epic"] == epic.strip().upper()],
                 "%s is not in %s" % (key, epic))


class Draft:
    def __init__(self, path, held):
        self.path, self.held = path, held
        self.id, self.plan, self.made = path.stem, held["plan"], held["made"]

    def save(self):
        from runtime import atomic_json
        atomic_json(self.path, self.held)

    def keys(self):
        """In the order they were made."""
        return [row["key"] for row in self.made.values()]

    def summary(self):
        new = isinstance(self.plan.get("epic"), dict)
        return {"id": self.id, "title": (self.plan["epic"] if new else self.plan["tickets"][0])["title"],
                "of": len(self.plan["tickets"]) + new, "made": self.keys(), "saved": self.held["saved"]}

    def create(self, store, name, **args):
        """The ticket, once, and put in its place, once."""
        before = args.pop("before", None)
        if name not in self.made:
            done = store.create(once="%s-%s" % (self.id, name), **args)
            row = done.tickets[0]
            self.made[name] = {"key": row["key"], "url": row["url"], "say": done.message, "placed": not before}
            self.save()
        if not self.made[name]["placed"]:
            store.order(self.made[name]["key"], before=before)
            self.made[name]["placed"] = True
            self.save()

    def go_on(self, store):
        plan, epic, key = self.plan, self.plan.get("epic"), lambda one: self.made[str(one)]["key"]
        if not self.held["checked"]:
            check_board(store, plan)
            self.held["checked"] = True
            self.save()
        new = isinstance(epic, dict)
        if new:
            self.create(store, "epic", title=epic["title"], type="epic", body=epic["text"])
            epic = self.made["epic"]["key"]
        for at, ticket in enumerate(plan["tickets"], 1):
            self.create(store, str(at), title=ticket["title"], type=ticket["type"], body=ticket["text"], epic=epic or "",
                        waits_for=[key(one) if number(one) else one for one in ticket.get("waits_for", [])],
                        before=ticket.get("before"))
        if new:
            text = store.show(epic)["text"]
            body = text["body"]
            if model.done_when(model.goal_lines(body))[0] is None:      # else it is there, or the owner's own
                body = with_list(body, plan, key)
            # Also when it is there: an edit that was stopped may have left its old acceptance.
            self.made["epic"]["say"] = store.edit(epic, body=body, seen=text["seen"]).message
        self.path.unlink()

    def finish(self, store):
        try:
            self.go_on(store)
        except (Refused, Unavailable) as error:
            more = "%s Made so far: %s. The plan is kept: `tickets make --finish %s` goes on, `tickets make --drop %s` forgets it." % (
                error, ", ".join(self.keys()) or "nothing", self.id, self.id)
            raise Refused(more) if isinstance(error, Refused) else Unavailable(more, error.until)
        rows = list(self.made.values())
        return " ".join(row["say"] for row in rows), [{"key": row["key"], "url": row["url"]} for row in rows]


def opened(home, ident):
    path = home / (ident + ".json")
    held = read_object(path) if re.fullmatch("[0-9a-f]{12}", ident) else None
    if not held:
        raise Refused("There is no unfinished plan %s: `tickets make` lists them." % (ident or '""'))
    return Draft(path, held)


def make(store, plan=None, finish=None, drop=None):
    """(message, the tickets that were made, the plans that are not finished)."""
    home = folder(store.root)
    message, made = "", []
    if plan is not None:
        try:
            plan = json.loads(plan)
        except (ValueError, RecursionError):
            raise Refused("The plan is not JSON.")
        check(store, plan)
        # Named after what it says: the same plan again is the same request.
        ident = hashlib.sha256(json.dumps(plan, sort_keys=True).encode("utf-8")).hexdigest()[:12]
        with alone(home):
            draft = Draft(home / (ident + ".json"), read_object(home / (ident + ".json")) or {
                "saved": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "checked": False, "plan": plan, "made": {}})
            draft.save()
            try:
                message, made = draft.finish(store)
            except Refused:
                if not draft.held["checked"]:       # a mistake in the plan, and nothing was made
                    draft.path.unlink()
                raise
    elif finish is not None or drop is not None:
        with alone(home):
            draft = opened(home, drop if finish is None else finish)
            if finish is not None:
                message, made = draft.finish(store)
            else:
                draft.path.unlink()
                message = "The plan %s is dropped. %s" % (draft.id, "These tickets of it are there: %s." % ", ".join(draft.keys())
                                                          if draft.made else "Nothing of it was made.")
    waiting = [read_object(path) and Draft(path, read_object(path)).summary() for path in sorted(home.glob("*.json"))]
    return message, made, [one for one in waiting if one]
