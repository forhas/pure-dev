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

from github import Unavailable
import ticket_model as model
from ticket_store import CHILD_LIMIT, Refused, _joined

WAIT = 10
NOTHING = "Nothing was made: correct the plan and run it again."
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
        raise Refused(what + ".")


@contextmanager
def about(what):
    """A refusal says which part of the plan it means."""
    try:
        yield
    except Refused as error:
        raise Refused("%s: %s" % (what[0].upper() + what[1:], error))


def called(plan, step):
    """`step`: "epic", or the number of a ticket."""
    if step == "epic":
        return 'the epic "%s"' % plan["epic"]["title"]
    return 'ticket %s "%s"' % (step, plan["tickets"][int(step) - 1]["title"])


def number(value):
    return isinstance(value, int) and not isinstance(value, bool)


def parts(value, name):
    one = "an" if name == "epic" else "a"
    need(isinstance(value, dict), "%s %s is an object" % (one, name))
    unknown = sorted(set(value) - PARTS[name])
    need(not unknown, "%s %s has no %s" % (one, name, ", ".join(unknown)))
    for part in sorted(PARTS[name] & {"title", "type", "text"}):
        need(isinstance(value.get(part), str) and value[part].strip(), "%s %s needs a %s" % (one, name, part))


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
    need(isinstance(tickets, list) and tickets, "The plan needs at least one ticket")
    for at, ticket in enumerate(tickets, 1):
        named = isinstance(ticket, dict) and isinstance(ticket.get("title"), str)
        with about(called(plan, at) if named else "ticket %d" % at):
            check_ticket(store, ticket, at, epic)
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


def check_ticket(store, ticket, at, epic):
    parts(ticket, "ticket")
    store.worded(ticket["title"], ticket["type"], ticket["text"])
    need(ticket["type"].strip().lower() != "epic", "an epic goes under epic, not under tickets")
    waits = ticket.get("waits_for", [])
    need(isinstance(waits, list) and all(number(one) or isinstance(one, str) for one in waits),
         "waits_for is a list of numbers and keys")
    need(all(1 <= one < at for one in waits if number(one)),
         "it can only wait for tickets before it: put it after those")
    need(not isinstance(epic, str) or epic.strip().upper() not in [one.strip().upper() for one in waits if not number(one)],
         "it cannot wait for its own epic")
    need("before" not in ticket or isinstance(epic, str) and isinstance(ticket["before"], str),
         "before is a key, for a ticket of an epic that is there")


def check_board(store, plan, done=()):
    """`done`: the steps that need no look any more."""
    board, epic = store.load(), plan.get("epic")
    left = {str(at): ticket for at, ticket in enumerate(plan["tickets"], 1) if str(at) not in done}
    if left and isinstance(epic, str):
        store.check(epic=epic.strip(), more=len(left))
    for step, ticket in left.items():
        with about(called(plan, step)):
            store.check([one for one in ticket.get("waits_for", []) if not number(one)])
            key = ticket.get("before", "").strip().upper()
            need(not key or key in [row["key"] for row in board["tickets"] if row["epic"] == epic.strip().upper()],
                 "%s is not in %s" % (key, epic))


class Draft:
    """`made`: step -> what it made. `begun`: the step whose request may have reached GitHub without an answer."""

    def __init__(self, path, held):
        self.path, self.held = path, held
        self.id, self.plan, self.made = path.stem, held["plan"], held["made"]

    def save(self):
        from runtime import atomic_json
        atomic_json(self.path, self.held)

    def maybe(self):
        return called(self.plan, self.held["begun"]) if self.held["begun"] else ""

    def there(self):
        """What it made so far, in sentences."""
        return _joined("Made so far: " + (", ".join(row["key"] for row in self.made.values()) or "nothing"),
                       "One more may be there, %s: look at `tickets list`" % self.maybe() if self.maybe() else "")

    def summary(self):
        new = isinstance(self.plan.get("epic"), dict)
        return {"id": self.id, "title": (self.plan["epic"] if new else self.plan["tickets"][0])["title"],
                "of": len(self.plan["tickets"]) + new, "made": [row["key"] for row in self.made.values()],
                "maybe": self.maybe(), "saved": self.held["saved"]}

    def replace(self, store, plan):
        """A corrected plan. What was made, or may have been, is not changed by it."""
        started = set(self.made) | ({self.held["begun"]} if self.held["begun"] else set())
        old, new = self.plan.get("epic"), plan.get("epic")
        if started:
            told = lambda epic: [epic["title"], epic["text"]] if isinstance(epic, dict) else epic
            need(told(old) == told(new), "%s may be made already, so it has to stay as it was: change it with `tickets edit`" % (
                "The epic" + (' "%s"' % old["title"] if isinstance(old, dict) else "")))
        for step in sorted(started - {"epic"}, key=int):
            same = lambda one: [one[part] for part in ("title", "type", "text")] + [one.get("waits_for", [])]
            with about(called(self.plan, step)):
                need(int(step) <= len(plan["tickets"])
                     and same(plan["tickets"][int(step) - 1]) == same(self.plan["tickets"][int(step) - 1]),
                     "it may be made already, so it has to stay as it was: change it with `tickets edit`")
        check_board(store, plan, started)
        self.plan = self.held["plan"] = plan
        self.held["checked"] = True
        self.save()

    def create(self, store, step, before=None, **args):
        """The ticket, once, and put in its place, once."""
        if step not in self.made:
            again, self.held["begun"] = self.held["begun"] == step, step
            self.save()
            try:
                done = store.create(once="%s-%s" % (self.id, step), **args)
            except (Refused, Unavailable):
                if not (again or store.made):       # nothing reached GitHub
                    self.held["begun"] = ""
                    self.save()
                raise
            row = done.tickets[0]
            self.made[step] = {"key": row["key"], "url": row["url"], "say": done.message, "placed": False}
            self.held["begun"] = ""
            self.save()
        if not self.made[step]["placed"]:
            if before:
                store.order(self.made[step]["key"], before=before)
            self.made[step]["placed"] = True
            self.save()

    def go_on(self, store):
        plan, epic, key = self.plan, self.plan.get("epic"), lambda one: self.made[str(one)]["key"]
        if not self.held["checked"]:
            check_board(store, plan)
            self.held["checked"] = True
            self.save()
        new = isinstance(epic, dict)
        if new:
            with about(called(plan, "epic")):
                self.create(store, "epic", title=epic["title"], type="epic", body=epic["text"])
            epic = self.made["epic"]["key"]
        for at, ticket in enumerate(plan["tickets"], 1):
            with about(called(plan, at)):
                self.create(store, str(at), title=ticket["title"], type=ticket["type"], body=ticket["text"], epic=epic or "",
                            waits_for=[key(one) if number(one) else one for one in ticket.get("waits_for", [])],
                            before=ticket.get("before"))
        if new:
            with about(called(plan, "epic")):
                text = store.show(epic)["text"]
                body = text["body"]
                if model.done_when(model.goal_lines(body))[0] is None:      # else it is there, or the owner's own
                    body = with_list(body, plan, key)
                # Also when it is there: an edit that was stopped may have left its old acceptance.
                self.made["epic"]["say"] = store.edit(epic, body=body, seen=text["seen"]).message
        self.path.unlink()

    def finish(self, store, fresh=False):
        """`fresh`: the plan was just given, so a plan that was refused before anything was made is not kept."""
        try:
            self.go_on(store)
        except Refused as error:
            if fresh and not self.made and not self.held["begun"]:
                self.path.unlink()
                raise Refused(_joined(str(error), NOTHING))
            raise Refused(_joined(str(error), self.there(), "The plan is kept: `tickets make --finish %s` goes on, with "
                                  "`--plan <file>` after a correction, and `tickets make --drop %s` forgets it" % (self.id, self.id)))
        except Unavailable as error:
            raise Unavailable(_joined(str(error), self.there(), "The plan is kept: `tickets make --finish %s` goes on, "
                                      "`tickets make --drop %s` forgets it" % (self.id, self.id)), error.until)
        rows = list(self.made.values())
        return " ".join(row["say"] for row in rows), [{"key": row["key"], "url": row["url"]} for row in rows]


def titles(plan):
    epic = [plan["epic"]] if isinstance(plan.get("epic"), dict) else []
    return {" ".join(one["title"].split()).casefold() for one in epic + plan["tickets"]}


def kept(home):
    """(the unfinished plans, the names of files that cannot be read)."""
    drafts, broken = [], []
    for path in sorted(home.glob("*.json")):
        try:
            drafts.append(Draft(path, json.loads(path.read_text(encoding="utf-8"))))
            drafts[-1].summary(), titles(drafts[-1].plan)
        except FileNotFoundError:
            pass                    # another session finished it just now
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            drafts, broken = [one for one in drafts if one.path != path], broken + [path.name]
    return drafts, broken


def read(store, text):
    try:
        plan = json.loads(text)
        json.dumps(plan, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise Refused("The plan has half a character in it (such as \\ud83d): write that text again.")
    except (ValueError, RecursionError):
        raise Refused("The plan is not JSON.")
    check(store, plan)
    return plan


def start(home, plan):
    """The Draft of a new plan; of the same one again, the Draft it had."""
    # Named after what it says: the same plan again is the same request.
    ident = hashlib.sha256(json.dumps(plan, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    for other in kept(home)[0]:
        if other.plan == plan:
            return other
        if other.id == ident or titles(other.plan) & titles(plan):
            raise Refused(_joined(
                'The unfinished plan %s, "%s", has a title of this one' % (other.id, other.summary()["title"]), other.there(),
                "`tickets make --finish %s --plan <file>` makes the rest of it as this plan says, `tickets make --drop %s` "
                "forgets it" % (other.id, other.id)))
    return Draft(home / (ident + ".json"), {
        "saved": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "checked": False, "begun": "", "plan": plan,
        "made": {}})


def make(store, plan=None, finish=None, drop=None):
    """(message, the tickets that were made, the plans that are not finished)."""
    home = folder(store.root)
    message, made, draft = "", [], None
    if plan is not None and drop is not None:
        raise Refused("--drop forgets a plan and takes no --plan.")
    if plan is not None:
        try:
            plan = read(store, plan)
        except Refused as error:
            raise Refused(_joined(str(error), NOTHING if finish is None else ""))
    if (plan, finish, drop) != (None, None, None):
        with alone(home):
            if finish is None and drop is None:
                draft = start(home, plan)
                draft.save()
                message, made = draft.finish(store, fresh=True)
            else:
                ident = drop if finish is None else finish
                draft = next((one for one in kept(home)[0] if one.id == ident), None)
                need(draft, "There is no unfinished plan %s: `tickets make` lists them" % (ident or '""'))
                if drop is not None:
                    draft.path.unlink()
                    message = _joined("The plan %s is dropped" % ident, draft.there())
                else:
                    if plan is not None:
                        draft.replace(store, plan)
                    message, made = draft.finish(store)
    drafts, broken = kept(home)
    if broken:
        message = _joined(message, "Not readable in %s, and left out: %s" % (home, ", ".join(broken)))
    return message, made, [one.summary() for one in drafts]
