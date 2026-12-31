#!/usr/bin/env python3
"""Every ticket change and its rules: read GitHub, check, write only what is missing, read back.

So a change that already holds writes nothing, and one that stopped halfway is finished by running it
again. A method returns Result, or raises Refused (with one sentence for the person) or
github.Unavailable. A ticket is named by its key, or as "#31" by its issue number while it has no key.

A claim is the reference refs/notion-dev/claims/<KEY>. It points to a commit whose message is the claim
as JSON, so a claim never exists without its owner; the comment is for people.
"""
from collections import namedtuple
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
import platform
import re
import subprocess
import time
import uuid

from card import brief_paths, config, dictionary, read_object
import github as transport
from github import Rejected, Unavailable
import ticket_model as model

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
CLAIMS = "notion-dev/claims/"
ACTIVITY = """query Activity($owner:String!,$name:String!,$cursor:String){repository(owner:$owner,name:$name){
  refs(refPrefix:"refs/heads/ticket/",first:100,after:$cursor){pageInfo{hasNextPage endCursor}
    nodes{prefix name target{... on Commit{committedDate}}}}
  pullRequests(first:100,orderBy:{field:UPDATED_AT,direction:DESC}){
    nodes{url updatedAt headRefName isCrossRepository}}}}"""
BRANCH_RE = re.compile(r"ticket/(" + model.KEY + r")(?:-|$)")
TYPES = ("feature", "bug", "improvement", "research", "internal")
MOVES = ("to-decide", "ready", "in-progress", "merged", "dropped")
KINDS = ("claim", "pr", "implementation", "resolution", "delivery", "epic-log", "note", "import")
VERDICTS = ("met", "not-met", "unverified")
TEXT_LIMIT = 65536
MARKER_ROOM = 100       # for the marker line of a comment whose text is checked before the first write
CHILD_LIMIT = 100
AGAIN = "The change may be half made: run it again, nothing is done twice."

Result = namedtuple("Result", "ok message tickets undo")
# What a change hands back: issue numbers, undo, and a sentence instead of or after the ticket's stage.
Done = namedtuple("Done", "numbers undo say extra", defaults=(None, "", ""))


class Refused(ValueError):
    """The change is not allowed; the text is for the person. `text` is the newer text of an edit."""

    def __init__(self, message, text=None):
        super().__init__(message)
        self.text = text


class Raced(Refused):
    """Somebody else was faster; one more look decides."""


def _joined(*sentences):
    return " ".join(s if s[-1] in ".!?" else s + "." for s in (" ".join(s.split()) for s in sentences) if s)


def _listed(value):
    """One key or several, without repeats."""
    return list(dict.fromkeys([value] if isinstance(value, str) else value or ()))


def _when(stamp):
    moment = model._when(stamp)
    return moment.astimezone().strftime("%Y-%m-%d %H:%M") if moment else "an unknown time"


def _labels(node):
    return [label["name"] for label in node["labels"]["nodes"]]


def _seen(ticket):
    """What an editor saw. Unlike `text_sha` it covers ticks, so one made meanwhile is noticed."""
    text = "\n".join([ticket["title"].strip(), model.requirements(ticket["body"])])
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


class Store:
    def __init__(self, project, github=None, now=lambda: datetime.now(timezone.utc)):
        from workflow import primary
        try:
            self.root = primary(project)
        except (OSError, ValueError, subprocess.CalledProcessError):
            raise Refused("%s is not in a Git checkout: run this in the project's folder." % project)
        settings = config(self.root)
        tickets, key = dictionary(settings.get("tickets")), dictionary(settings.get("project")).get("key")
        if not (key and tickets.get("owner") and re.match(r"[\w.-]+/[\w.-]+$", str(tickets.get("repo")))):
            raise Refused("This project does not keep its tickets on GitHub yet: run /notion-dev:setup, "
                          "or /notion-dev:setup --from-notion to move them there.")
        self.settings = {"repo": tickets["repo"], "owner": tickets["owner"], "key": key,
                         "delivers": bool(tickets.get("delivers"))}
        # Git Bash and WSL share the machine's name but not the checkout's path.
        self.me = {"machine": platform.node() or "this machine", "checkout": os.path.normcase(str(self.root))}
        self.github = github or transport.GitHub(tickets["repo"], self.root)
        self.now, self.path = now, self.root / ".claude/notion-dev/tickets.json"
        self.commits = {}       # claim commits never change

    # ---- reading ----

    def load(self):
        """The Board, read now. It is worth having even when it cannot be saved."""
        with self._plainly():
            self._read()
        self._save()
        return self.board

    def cached(self):
        """The last Board that was saved, or None. Its `synced` says how old it is."""
        board = read_object(self.path)
        return board if board and board.get("version") == 2 and board.get("repo") == self.settings["repo"] else None

    def show(self, key):
        """{"ticket": Ticket v1, "text": …}. `text.seen` is what `edit` takes back."""
        with self._plainly():
            self._read()
            ticket = self._subject(key, keyless=True)
        self._save()
        return {"ticket": self._row(ticket["number"]), "text": self._text(ticket)}

    def _text(self, ticket):
        comments = []
        for comment in self.nodes[ticket["number"]]["comments"]["nodes"]:
            kind, text = model.marked(comment["body"])[0], comment["body"].replace("\r\n", "\n")
            comments.append({"by": (comment["author"] or {}).get("login", ""), "at": comment["createdAt"],
                             "kind": kind, "text": text.partition("\n")[2] if kind else text})
        return {"title": ticket["title"], "body": model.requirements(ticket["body"]), "seen": _seen(ticket),
                "sections": model.sections(ticket["body"]), "comments": comments}

    def _ask(self, query, **variables):
        owner, name = self.settings["repo"].split("/")
        return self.github.graphql(query, dict(variables, owner=owner, name=name))

    def _read(self):
        """One call per 100 issues, one for the claims and one for each claim; one more if work is in progress."""
        self.at, nodes, cursor = self.now(), [], None
        while True:
            data = self._ask(model.QUERY, cursor=cursor)
            page = data["repository"]["issues"]
            nodes += page["nodes"]
            if not page["pageInfo"]["hasNextPage"]:
                break
            cursor = page["pageInfo"]["endCursor"]
        self.viewer = data["viewer"]["login"]
        self.all_nodes = nodes
        self.nodes = {node["number"]: node for node in nodes if isinstance(node, dict) and "number" in node}
        self.claims = {}
        for ref in self.github.rest("GET", "git/matching-refs/" + CLAIMS):
            self.claims[ref["ref"].rsplit("/", 1)[1]] = self._claim_of(ref["object"]["sha"])
        self._parse()
        while True:
            short = set(model.incomplete(nodes, self.settings)) | {
                t["number"] for t in self.tickets if t["stage"] == "in-progress"
                and self.nodes[t["number"]]["comments"]["pageInfo"]["hasNextPage"]}
            if not short:
                break
            for number in short:
                self._page(number)
            self._parse()
        self.board = dict(model.board(self.tickets, self._activity(), self.at), repo=self.settings["repo"],
                          owner=self.settings["owner"], delivers=self.settings["delivers"])

    def _parse(self):
        self.tickets = model.parse(self.all_nodes, self.claims, self.settings, self.me, self.at)
        self.by_number = {ticket["number"]: ticket for ticket in self.tickets}

    def _page(self, number):
        """The next page of an issue's comments."""
        comments = self.nodes[number]["comments"]
        more = self._ask(model.TICKET_QUERY, number=number, cursor=comments["pageInfo"]["endCursor"])
        more = more["repository"]["issue"]["comments"]
        comments["nodes"] += more["nodes"]
        comments["pageInfo"] = more["pageInfo"]

    def _claim_of(self, sha):
        if sha not in self.commits:
            self.commits[sha] = self.github.rest("GET", "git/commits/" + sha)["message"]
        try:
            claim = json.loads(self.commits[sha])
            return dict({name: str(claim[name]) for name in ("machine", "checkout", "run", "at")}, sha=sha)
        except (KeyError, TypeError, ValueError):
            return {"machine": "an unknown machine", "checkout": "", "run": "", "at": "", "sha": sha}

    def _activity(self):
        """Newest commit or pull request of each ticket in progress, whose pull requests are added to it."""
        working = {t["key"]: t for t in self.tickets if t["stage"] == "in-progress"}
        times, cursor = {}, None
        while working:
            data = self._ask(ACTIVITY, cursor=cursor)["repository"]
            found = [(ref["prefix"] + ref["name"], (ref["target"] or {}).get("committedDate"), None)
                     for ref in data["refs"]["nodes"]]
            if cursor is None:      # the same with every page
                found += [("refs/heads/" + pull["headRefName"], pull["updatedAt"], pull["url"])
                          for pull in data["pullRequests"]["nodes"] if not pull["isCrossRepository"]]
            for ref, at, url in found:
                branch = BRANCH_RE.match(ref[len("refs/heads/"):])
                ticket = working.get(branch.group(1)) if branch else None
                if ticket:
                    times.setdefault(ticket["key"], []).append(at)
                    if url and url not in ticket["prs"]:
                        ticket["prs"].append(url)
            if not data["refs"]["pageInfo"]["hasNextPage"]:
                break
            cursor = data["refs"]["pageInfo"]["endCursor"]
        return {key: model._newest(found) for key, found in times.items()}

    def _row(self, number):
        return next(row for row in self.board["tickets"] if row["number"] == number)

    def _save(self):
        """Write the list for the window; "" or why it could not be saved."""
        from runtime import atomic_json, state_lock
        from workflow import local_dir
        try:
            local_dir(self.root)
            with state_lock(self.path.with_suffix(".lock"), 10):
                known = (self.cached() or {}).get("synced", "")
                # A read that began earlier but ended later must not win; a list from the future is a wrong clock.
                if not self.board["synced"] < known <= model._stamp(self.now()):
                    atomic_json(self.path, self.board)
        except (OSError, ValueError) as error:
            return "The list on this machine could not be saved (%s)." % error
        return ""

    # ---- the frame of a change ----

    @contextmanager
    def _plainly(self):
        self.wrote, self.hint = False, AGAIN
        try:
            yield
        except Rejected as error:
            if error.status in (401, 403, 404):
                why = "GitHub refused this (%s): check that `gh auth status` names an account that may write to %s" % (
                    error.message, self.settings["repo"])
            else:
                why = "GitHub refused this: " + error.message
            raise Refused(_joined(why, self.hint if self.wrote else ""))
        except Unavailable as error:
            raise Unavailable(_joined(str(error), self.hint) if self.wrote else str(error), error.until)

    def _write(self, method, path, body=None):
        self.wrote = True
        return self.github.rest(method, path, body)

    def _run(self, attempt):
        """`attempt` writes only what is missing. So when a reply is lost, looking again and going on is
        safe: nothing is repeated blindly."""
        with self._plainly():
            self.first = None
            for last in (False, True):
                try:
                    self._read()
                    if self.first is None:
                        self.first = (self.by_number, self.nodes, self.claims)
                    done = attempt()
                    if self.wrote:
                        self._read()
                    break
                except (transport.Broken, Raced):
                    if last or not self.wrote:
                        raise
        trouble = self._save()
        rows = [self._row(number) for number in done.numbers]
        message = _joined(done.say or self._stage(rows[0]), done.extra, trouble)
        return Result(True, message, rows, done.undo)

    def _was(self, ticket):
        """The ticket as this call found it, also after a lost reply."""
        return self.first[0].get(ticket["number"], ticket)

    def _name(self, ticket):
        return ticket["key"] or "#%d" % ticket["number"]

    def _stage(self, row):
        """What the ticket is now, in one sentence."""
        name, stage = self._name(row), row["stage"]
        if stage == "to-decide":
            return name + (" is in To decide: its text changed since it was accepted"
                           if row["accepted"] == "changed" else " is in To decide")
        return name + {
            "needs-detail": " has open questions to answer first", "can-start": " can start", "open": " is open",
            "blocked": " waits for " + self._keys([b for b in row["waits_for"] if b["open"]]),
            "on-hold": " is on hold" + (": " + row["hold"] if row["hold"] else ""),
            "in-progress": " is in progress" + (" on " + row["claim"]["machine"] if row["claim"] else ""),
            "merged": " is merged, not delivered", "delivered": " is delivered in " + (row["release"] or "no release"),
            "done": " is done", "dropped": " is dropped"}[stage]

    def _keys(self, tickets):
        return ", ".join(t["key"] or (self._name(t) if t.get("number") else '"%s"' % t["title"]) for t in tickets)

    # ---- checks ----

    def _find(self, key):
        name = str(key).strip()
        issue = re.match(r"#([0-9]{1,18})$", name)
        found = [t for t in self.tickets if (t["number"] == int(issue.group(1)) if issue
                                             else t["key"] and t["key"] == name.upper())]
        if not found:
            raise Refused("There is no ticket %s in %s: look it up with `tickets list`." % (name, self.settings["repo"]))
        if len(found) > 1:
            raise Refused('%d issues have the number %s: accept the newer one as "#%d" to give it the next number.' % (
                len(found), found[0]["key"], max(t["number"] for t in found)))
        if not found[0]["text_sha"]:
            raise Refused("%s cannot be used: %s Look at it on GitHub." % (name, found[0]["problem"]))
        return found[0]

    def _subject(self, key, keyless=False):
        """The ticket to change, with all its comments."""
        number = self._find(key)["number"]
        if self.nodes[number]["comments"]["pageInfo"]["hasNextPage"]:
            while self.nodes[number]["comments"]["pageInfo"]["hasNextPage"]:
                self._page(number)
            self._parse()
        ticket = self.by_number[number]
        if not ticket["key"] and not keyless:
            raise Refused("%s has no ticket number yet: accept it first." % self._name(ticket))
        return ticket

    def _open(self, ticket):
        if not ticket["open"]:
            raise Refused("%s is %s: move it to ready first, to open it again." % (self._name(ticket), ticket["stage"]))

    def _no_epic(self, ticket, what):
        if ticket["is_epic"]:
            raise Refused("%s is an epic, and an epic %s." % (ticket["key"], what))

    def _is_owner(self):
        return self.viewer.lower() == self.settings["owner"].lower()

    def _only_owner(self):
        return "Only %s can accept a ticket, and `gh` is signed in as %s." % (self.settings["owner"], self.viewer)

    def _must_own(self):
        if not self._is_owner():
            raise Refused(self._only_owner())

    def _title(self, title, own=""):
        title = " ".join(str(title).split())
        if own and title.upper().startswith("[%s]" % own):
            title = title[len(own) + 2:].strip()
        if not title:
            raise Refused("A ticket needs a title.")
        if re.match(r"\[" + model.KEY + r"\]", title):
            raise Refused("Leave the ticket number out of the title: it is added by itself.")
        return title

    def _body(self, body):
        if model.sections(body).get("On hold"):
            raise Refused('Take the "On hold" section out of the text and use `tickets hold` for it.')
        return model.requirements(body)

    def _fits(self, text):
        if len(text) > TEXT_LIMIT:
            raise Refused("The text has {:,} characters and GitHub takes {:,}: make it shorter.".format(
                len(text), TEXT_LIMIT))
        return text

    def _type(self, name):
        name = str(name).strip().lower()
        if name not in TYPES + ("epic",):
            raise Refused("There is no ticket type %s: use %s or epic." % (name or '""', ", ".join(TYPES)))
        return name

    def _children(self, epic):
        """Issue numbers in the epic's order; None for one of another repository."""
        node = self.nodes[epic["number"]]
        return [None if model._foreign(child, node) else child["number"] for child in node["subIssues"]["nodes"]]

    def _epic(self, key, ticket=None, is_epic=False):
        """The epic the ticket may go into."""
        epic = self._find(key)
        if not epic["is_epic"]:
            raise Refused("%s is not an epic." % self._name(epic))
        if is_epic:
            raise Refused("An epic cannot be part of another epic.")
        children = self._children(epic)
        if ticket and ticket["number"] in children:
            return epic
        self._open(epic)
        if len(children) >= CHILD_LIMIT:
            raise Refused("%s is full: GitHub allows %d tickets in an epic, so start another one." % (
                epic["key"], CHILD_LIMIT))
        return epic

    # ---- writes, each only if needed ----

    def _set(self, ticket, add=(), drop=(), **fields):
        """One PATCH for everything about the issue itself."""
        node = self.nodes[ticket["number"]]
        have = _labels(node)
        labels = [name for name in have if name.lower() not in drop]
        labels += [name for name in add if name not in [label.lower() for label in labels]]
        body = {name: value for name, value in fields.items() if name not in ("title", "body")
                or value != (node[name] or "")}
        if labels != have:
            body["labels"] = labels
        if body:
            self._write("PATCH", "issues/%d" % ticket["number"], body)

    def _comment(self, ticket, kind, ident, text):
        """The one comment with this marker."""
        try:
            line = model.marker(kind, ident)
        except ValueError:
            raise Refused("%s cannot be the id of a comment: use letters, digits and : . _ - only." % (ident or '""'))
        body = self._fits(line + "\n" + "\n".join(model._lines(text)).strip())
        for comment in self.nodes[ticket["number"]]["comments"]["nodes"]:
            if model.marked(comment["body"]) == (kind, ident):
                if "\n".join(model._lines(comment["body"])).strip() != body:
                    self._write("PATCH", "issues/comments/%d" % comment["databaseId"], {"body": body})
                return
        self._write("POST", "issues/%d/comments" % ticket["number"], {"body": body})

    def _note(self, ticket, text):
        text = "\n".join(model._lines(text)).strip()
        self._comment(ticket, "note", hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:32], text)

    def _approve(self, ticket, wanted):
        """The owner's one acceptance comment holds this fingerprint."""
        given = model.acceptances(self.nodes[ticket["number"]], self.settings["owner"])
        stale = [comment for comment, found in given if found != wanted]
        if len(stale) == len(given):
            body = {"body": model.marker("accept", wanted) + "\nAccepted."}
            if stale:
                self._write("PATCH", "issues/comments/%d" % stale.pop(0)["databaseId"], body)
            else:
                self._write("POST", "issues/%d/comments" % ticket["number"], body)
        self._forget(stale)

    def _forget(self, comments):
        for comment in comments:
            self._write("DELETE", "issues/comments/%d" % comment["databaseId"])

    def _join(self, number, database_id, epic):
        if number not in self._children(epic):
            self._write("POST", "issues/%d/sub_issues" % epic["number"],
                        {"sub_issue_id": database_id, "replace_parent": True})

    def _leave(self, ticket):
        epic = self._find(ticket["epic"])
        self._write("DELETE", "issues/%d/sub_issue" % epic["number"], {"sub_issue_id": ticket["id"]})

    def _wait(self, ticket, blockers):
        there = [blocker["number"] for blocker in self._blockers(ticket["number"])]
        for blocker in blockers:
            if blocker["number"] not in there:
                try:
                    self._write("POST", "issues/%d/dependencies/blocked_by" % ticket["number"],
                                {"issue_id": blocker["id"]})
                except Rejected as error:
                    if error.status != 422:
                        raise
                    raise Refused("%s cannot wait for %s: GitHub says %s" % (
                        ticket["key"], self._name(blocker), error.message))

    def _blockers(self, number):
        """What an issue waits for, as far as it is in this repository."""
        node = self.nodes[number]
        return [linked for linked in node["blockedBy"]["nodes"] if not model._foreign(linked, node)]

    def _settle(self, number, moved):
        """No two issues keep one key: the one with the higher issue number takes the next. An issue that
        got its key later (`moved`) gives a rival that is being created one chance to do so, then moves."""
        waited = False
        for _ in range(6):
            ticket = self.by_number.get(number)
            if not ticket:
                raise Raced("GitHub does not show the new issue yet: run it again.")
            rivals = [t["number"] for t in self.tickets if t["key"] == ticket["key"] and t["number"] != number]
            if not rivals or number < min(rivals) and not moved:
                return
            if number < min(rivals) and not waited:
                waited = True
                time.sleep(2)
            else:
                self._number(ticket)
                moved, waited = True, False
            self._read()
        raise Raced("Other tickets are being created at the same moment: run it again.")

    def _number(self, ticket):
        self._write("PATCH", "issues/%d" % ticket["number"], {
            "title": "[%s] %s" % (model.next_key(self.tickets, self.settings["key"]), ticket["title"].strip())})

    # ---- claims ----

    def _elsewhere(self, ticket, claim):
        place = claim["machine"]
        if place == self.me["machine"] and claim["checkout"]:
            place += " in " + claim["checkout"]
        return "%s is in progress on %s since %s" % (ticket["key"], place, _when(claim["at"]))

    def _may_take(self, ticket, take_over=False):
        self._no_epic(ticket, "is not worked on itself: take one of its tickets")
        key, held = ticket["key"], self.claims.get(ticket["key"])
        if held and ticket["claim"]["mine"]:
            return
        if ticket["accepted"] != "yes":
            raise Refused(("The text of %s changed since it was accepted: read it and accept it again."
                           if ticket["accepted"] == "changed" else "%s is not accepted: accept it first.") % key)
        # Taking over is about the claim the caller saw, not one that somebody made since.
        if held and not (take_over and held["sha"] == self.first[2].get(key, {}).get("sha")):
            raise Refused(self._elsewhere(ticket, held) + ": go on there, or take it over.")

    def _take(self, ticket, run="", take_over=False):
        """Claim the ticket and mark it as in progress; a closed one is opened again."""
        self._may_take(ticket, take_over)
        key, held = ticket["key"], self.claims.get(ticket["key"])
        if not (held and ticket["claim"]["mine"]):
            claim = dict(self.me, run=str(run), at=model._stamp(self.now()))
            # The former claim as parent makes GitHub refuse the update if that claim was replaced meanwhile.
            sha = self._write("POST", "git/commits", {
                "message": json.dumps(claim, ensure_ascii=False, sort_keys=True), "tree": EMPTY_TREE,
                "parents": [held["sha"]] if held else []})["sha"]
            try:
                if held:
                    self._write("PATCH", "git/refs/" + CLAIMS + key, {"sha": sha, "force": False})
                else:
                    self._write("POST", "git/refs", {"ref": "refs/" + CLAIMS + key, "sha": sha})
            except Rejected as error:
                if error.status != 422:
                    raise
                raise Raced("%s was taken by another machine at the same moment: run it again." % key)
            held = dict(claim, sha=sha)
        self._set(ticket, add=("in progress",), drop=("delivered",), **self._opening(ticket))
        self._comment(ticket, "claim", held["sha"], "In progress on %s since %s." % (held["machine"], held["at"]))

    def _free(self, ticket):
        if ticket["key"] in self.claims:
            try:
                self._write("DELETE", "git/refs/" + CLAIMS + ticket["key"])
            except Rejected as error:
                if error.status not in (404, 422):      # gone already
                    raise

    # ---- undo ----

    def _back(self, ticket):
        """The request that puts a ticket back into the stage this call found it in, or None."""
        was = self._was(ticket)
        to = {"merged": "merged", "done": "merged" if was["key"] else "", "dropped": "dropped",
              "to-decide": "to-decide", "delivered": ""}.get(was["stage"], "ready")
        if was["is_epic"] and was["stage"] == "done":
            return {"op": "close_epic", "args": {"key": was["key"]}}
        if was["stage"] == "in-progress":
            mine = not was["claim"] or was["claim"]["mine"]
            to = "in-progress" if mine and was["accepted"] == "yes" else ""
        return self._request("move", ticket, to=to) if to else None

    def _request(self, op, ticket, **args):
        return {"op": op, "args": dict(args, key=self._name(ticket))}

    # ---- the changes ----

    def create(self, title, type, body, epic="", waits_for=(), to_decide=False, once=""):
        """`once` names the request: with the same one, the issue it made before is found and finished."""
        try:
            mark = model.marker("create", once or uuid.uuid4().hex)
        except ValueError:
            raise Refused("%s cannot name a request: use letters, digits and : . _ - only." % once)
        title, kind, text = self._title(title), self._type(type), self._body(body)
        text = self._fits("\n\n".join(part for part in (text, mark) if part))

        def attempt():
            number = min((n for n, node in self.nodes.items() if mark in model._lines(node.get("body"))), default=None)
            found = self.by_number.get(number)
            if found and (found["accepted"] != "no" or not found["open"]):
                return Done([number], None if number in self.first[0] else     # finished before
                            self._request("move", found, to="dropped"))
            above = self._epic(epic, found, kind == "epic") if epic else None
            blockers = [self._find(key) for key in _listed(waits_for)]
            if not found:
                made = self._write("POST", "issues", {
                    "title": "[%s] %s" % (model.next_key(self.tickets, self.settings["key"]), title), "body": text,
                    "labels": ["epic" if kind == "epic" else "type: " + kind]})
                number = made["number"]
                self._read()
            self._settle(number, False)
            ticket = self.by_number[number]
            if above:
                self._join(number, ticket["id"], self.by_number[above["number"]])
            self._wait(ticket, blockers)
            undo = None if number in self.first[0] else self._request("move", ticket, to="dropped")
            if to_decide:
                return Done([number], undo)
            if not self._is_owner():
                return Done([number], undo, extra=self._only_owner())
            if ticket["text_sha"] != model.fingerprint("[%s] %s" % (ticket["key"], title), text):
                return Done([number], undo, extra="Its text was changed meanwhile, so read it and accept it.")
            self._approve(ticket, ticket["text_sha"])
            return Done([number], undo)
        return self._run(attempt)

    def edit(self, key, title=None, type=None, epic=None, body=None, seen=None):
        """`epic` "none" takes the ticket out of its epic. `seen` is `show(key)["text"]["seen"]`."""
        def attempt():
            ticket = self._subject(key)
            number, node, live = ticket["number"], self.nodes[ticket["number"]], model.requirements(ticket["body"])
            name = ticket["title"] if title is None else self._title(title, ticket["key"])
            text = live if body is None else self._body(body)
            new_title, new_body = node["title"], node["body"] or ""
            if name != ticket["title"]:
                new_title = "[%s] %s" % (ticket["key"], name)
            if text != live:
                new_body = self._with_kept(text, new_body)
            retitled = (new_title, new_body) != (node["title"], node["body"] or "")
            if retitled and seen is not None and seen != _seen(ticket):
                raise Refused("The text of %s changed since you opened it: put your change into the newer text "
                              "and save again." % ticket["key"], self._text(ticket))
            drop, add = (), ()
            if type is not None:
                kind = self._type(type)
                if (kind == "epic") != ticket["is_epic"]:
                    raise Refused("A ticket cannot become an epic, nor an epic a ticket: create a new one.")
                if kind != "epic" and kind != ticket["type"]:
                    drop = [label.lower() for label in _labels(node) if label.lower().startswith("type:")]
                    add = ("type: " + kind,)
            leaves = epic is not None and str(epic).strip().lower() in ("", "none")
            above = self._epic(epic, ticket, ticket["is_epic"]) if epic is not None and not leaves else None

            wanted = model.fingerprint(new_title, new_body)
            renew = retitled and ticket["accepted"] == "yes" and self._is_owner()
            given = [found for _, found in model.acceptances(node, self.settings["owner"])]
            if renew and wanted not in given:
                # Accept the new text before it is there: stopping in between never costs the acceptance.
                self._write("POST", "issues/%d/comments" % number, {
                    "body": model.marker("accept", wanted) + "\nAccepted."})
            self._set(ticket, add, drop, title=new_title, body=new_body)
            if renew or not retitled and ticket["accepted"] == "yes":
                self._forget(comment for comment, found in model.acceptances(node, self.settings["owner"])
                             if found != wanted)
            if above:
                self._join(number, ticket["id"], above)
            elif leaves and ticket["epic"]:
                self._leave(ticket)

            lost = retitled and wanted != ticket["text_sha"] and ticket["accepted"] == "yes" and not renew
            return Done([number], self._former(ticket, new_title, new_body, kind if add else None, above, leaves),
                        extra=self._only_owner() if lost else "")
        return self._run(attempt)

    def _with_kept(self, text, live):
        """The new text with what an editor does not see: the hold and the `create` marker."""
        marks = [line for line in model._lines(live) if model.CREATE_RE.match(line)]
        whole = "\n\n".join(part for part in [text] + marks if part)
        try:
            return self._fits(model.with_section(whole, "On hold", model.sections(live).get("On hold", "")))
        except ValueError as error:
            raise Refused(str(error))

    def _former(self, ticket, title, body, kind, above, leaves):
        was, args = self._was(ticket), {}
        now = dict(ticket, title=model._split(title, self.settings["key"])[1], body=body)
        if was["title"] != now["title"]:
            args["title"] = was["title"]
        if model.requirements(was["body"]) != model.requirements(body):
            args["body"] = model.requirements(was["body"])
        if args:
            args["seen"] = _seen(now)
        if above and was["epic"] != above["key"] or leaves and was["epic"]:
            args["epic"] = was["epic"] or "none"
        if was["type"] and was["type"] != (kind or ticket["type"]):
            args["type"] = was["type"]
        return self._request("edit", ticket, **args) if args else None

    def accept(self, key, epic=""):
        def attempt():
            ticket = self._subject(key, keyless=True)
            self._open(ticket)
            self._must_own()
            number = ticket["number"]
            is_epic = "epic" in [label.lower() for label in _labels(self.nodes[number])]
            above = self._epic(epic, ticket, is_epic) if epic else None
            if not ticket["key"]:
                self._number(ticket)
                self._read()
                self._settle(number, True)
            else:
                self._settle(number, False)
            ticket = self._subject("#%d" % number)
            if above:
                self._join(number, ticket["id"], self.by_number[above["number"]])
            if model.sections(ticket["body"]).get("On hold"):
                self._set(ticket, add=("on hold",))     # typed by hand: the owner accepts it as it reads
            self._approve(ticket, ticket["text_sha"])
            was = self._was(ticket)
            moved = above and was["epic"] != above["key"]
            return Done([number], None if was["accepted"] == "yes" or moved else
                        self._request("move", ticket, to="to-decide"))
        return self._run(attempt)

    def move(self, key, to, reason=""):
        """`ready`, `to-decide` and `in-progress` also open a closed ticket again. `merged` leaves a delivered one as it is."""
        def attempt():
            if to not in MOVES:
                raise Refused("There is no move to %s: use %s." % (to, ", ".join(MOVES)))
            ticket = self._subject(key, keyless=to in ("to-decide", "dropped"))
            stage, name = ticket["stage"], self._name(ticket)
            if to not in ("ready", "dropped"):
                self._no_epic(ticket, "is only open, done or dropped: use ready, dropped or close-epic")
            if to == "in-progress":
                self._may_take(ticket)
                change = lambda: self._take(ticket)
            elif to == "merged":
                if stage == "dropped":
                    raise Refused("%s is dropped: move it to ready first, to open it again." % name)
                change = lambda: self._close(ticket, "completed")
            elif to == "dropped":
                if not ticket["open"] and stage != "dropped":
                    raise Refused("%s is %s already, so it cannot be dropped." % (name, stage))
                inside = [t for t in self.tickets if t["epic"] == ticket["key"] and t["open"] and ticket["is_epic"]]
                if inside:
                    raise Refused("%s still has open tickets (%s): use close-epic, which asks what happens to them." % (
                        name, self._keys(inside)))
                change = lambda: self._close(ticket, "not_planned")
            else:
                accepts = to == "ready" and not ticket["is_epic"] and ticket["accepted"] != "yes"
                if accepts and ticket["accepted"] == "changed":
                    raise Refused("The text of %s changed since it was accepted: read it and accept it again." % name
                                  if ticket["open"] else "The text of %s changed since it was accepted: move it to "
                                  "to-decide, read it and accept it again." % name)
                if accepts:
                    self._must_own()
                change = lambda: self._reopen(ticket, to, accepts)
            if reason and reason.strip():
                self._note(ticket, "%s: %s" % (to.capitalize(), reason.strip()))
            change()
            return Done([ticket["number"]], self._moved(ticket, to))
        return self._run(attempt)

    def _moved(self, ticket, to):
        was = self._was(ticket)
        if to == "to-decide" and was["stage"] == "in-progress" and was["accepted"] == "yes":
            return None     # would take accepting and claiming
        held = {"to-decide": was["stage"] == "to-decide", "dropped": was["stage"] == "dropped",
                "merged": was["stage"] in model.DONE, "in-progress": was["stage"] == "in-progress",
                "ready": was["open"] and was["stage"] not in ("to-decide", "in-progress")}[to]
        return None if held else self._back(ticket)

    def _close(self, ticket, reason):
        if ticket["open"]:
            # A `delivered` label on an open ticket was set by hand and is no delivery.
            self._set(ticket, drop=("in progress", "delivered"), state="closed", state_reason=reason)
        else:
            self._set(ticket, drop=("in progress",))
        self._free(ticket)

    def _opening(self, ticket):
        """What opens a closed ticket; one that was delivered also loses its release."""
        fields = {} if ticket["open"] else {"state": "open"}
        if ticket["release"] and "delivered" in [name.lower() for name in _labels(self.nodes[ticket["number"]])]:
            fields["milestone"] = None
        return fields

    def _reopen(self, ticket, to, accepts):
        if to == "to-decide" and ticket["accepted"] == "yes":
            self._forget(comment for comment, _ in model.acceptances(self.nodes[ticket["number"]],
                                                                     self.settings["owner"]))
        self._set(ticket, drop=("in progress", "delivered"), **self._opening(ticket))
        self._free(ticket)
        if accepts:
            self._approve(ticket, ticket["text_sha"])

    def close_epic(self, key, open_tickets=""):
        """`open_tickets`: "keep" takes them out of the epic, "drop" drops them."""
        def attempt():
            if open_tickets not in ("", "keep", "drop"):
                raise Refused("Open tickets can be kept or dropped, not %s: say keep or drop." % open_tickets)
            epic = self._subject(key)
            if not epic["is_epic"]:
                raise Refused("%s is not an epic: use `tickets move` for a ticket." % epic["key"])
            if epic["stage"] == "dropped":
                self._open(epic)
            inside = [t for t in self.tickets if t["epic"] == epic["key"] and t["open"]]
            if inside and not open_tickets:
                raise Refused("%s still has open tickets (%s): say keep to take them out of the epic, or drop to drop "
                              "them." % (epic["key"], self._keys(inside)))
            nested = [t for t in inside if t["is_epic"]]
            if nested and open_tickets == "drop":
                raise Refused("%s holds another epic: close %s first." % (epic["key"], self._keys(nested)))
            for ticket in inside:
                if open_tickets == "keep":
                    self._leave(ticket)
                else:
                    self._close(ticket, "not_planned")
            if epic["open"]:
                self._set(epic, state="closed", state_reason="completed")
            touched = [n for n, t in self.first[0].items() if t["epic"] == epic["key"] and t["open"]]
            return Done([epic["number"]] + touched, None if touched or not self._was(epic)["open"] else self._back(epic))
        return self._run(attempt)

    def hold(self, key, reason):
        def attempt():
            ticket = self._subject(key)
            self._no_epic(ticket, "cannot be on hold: hold its tickets")
            self._open(ticket)
            if not (reason or "").strip():
                raise Refused("Say why %s is on hold: it needs a reason." % ticket["key"])
            self._held(ticket, reason, add=("on hold",))
            was = self._was(ticket)
            on = "on hold" in [label.lower() for label in _labels(self.first[1][ticket["number"]])]
            text = "\n".join(model._lines(reason)).strip()
            undo = (None if on and (was["hold"] == text or not was["hold"]) else
                    self._request("hold", ticket, reason=was["hold"]) if on else self._request("resume", ticket))
            return Done([ticket["number"]], undo)
        return self._run(attempt)

    def resume(self, key):
        def attempt():
            ticket = self._subject(key)
            self._open(ticket)
            self._held(ticket, "", drop=("on hold",))
            was = self._was(ticket)
            return Done([ticket["number"]], self._request("hold", ticket, reason=was["hold"]) if was["hold"] else None)
        return self._run(attempt)

    def _held(self, ticket, reason, **labels):
        """Section and label in one PATCH: a hold without its label would read as changed text."""
        body = self.nodes[ticket["number"]]["body"] or ""
        if model.sections(body).get("On hold", "") != "\n".join(model._lines(reason)).strip():
            try:
                body = self._fits(model.with_section(body, "On hold", reason))
            except ValueError as error:
                raise Refused(str(error))
        self._set(ticket, body=body, **labels)

    def block(self, key, by):
        def attempt():
            ticket = self._subject(key)
            self._open(ticket)
            blockers = self._others(ticket, by)
            for blocker in blockers:
                path = self._path(blocker["number"], ticket["number"])
                if path is not None:
                    raise Refused("%s cannot wait for %s, because %s already waits for %s%s." % (
                        ticket["key"], self._name(blocker), self._name(blocker), ticket["key"],
                        " through " + self._keys([self.by_number[n] for n in path]) if path else ""))
            self._wait(ticket, blockers)
            there = [b["number"] for b in self._first_blockers(ticket)]
            new = [self._name(b) for b in blockers if b["number"] not in there]
            return Done([ticket["number"]], self._request("unblock", ticket, by=new) if new else None)
        return self._run(attempt)

    def unblock(self, key, by):
        def attempt():
            ticket = self._subject(key)
            blockers = self._others(ticket, by)
            there = [b["number"] for b in self._blockers(ticket["number"])]
            for blocker in blockers:
                if blocker["number"] in there:
                    self._write("DELETE", "issues/%d/dependencies/blocked_by/%d" % (ticket["number"], blocker["id"]))
            there = [b["number"] for b in self._first_blockers(ticket)]
            gone = [self._name(b) for b in blockers if b["number"] in there]
            return Done([ticket["number"]], self._request("block", ticket, by=gone) if gone and ticket["open"] else None)
        return self._run(attempt)

    def _others(self, ticket, keys):
        found = [self._find(key) for key in _listed(keys)]
        if not found:
            raise Refused("Say which ticket %s waits for." % ticket["key"])
        if ticket["number"] in [other["number"] for other in found]:
            raise Refused("%s cannot wait for itself." % ticket["key"])
        return found

    def _first_blockers(self, ticket):
        node = self.first[1][ticket["number"]]
        return [linked for linked in node["blockedBy"]["nodes"] if not model._foreign(linked, node)]

    def _path(self, start, goal):
        """The issues between two when the first waits for the second, else None."""
        queue, seen = [(start, [])], {start}
        while queue:
            number, path = queue.pop(0)
            for linked in self._blockers(number) if number in self.nodes else ():
                if linked["number"] == goal:
                    return path
                if linked["number"] not in seen:
                    seen.add(linked["number"])
                    queue.append((linked["number"], path + [linked["number"]]))
        return None

    def order(self, key, before="", after="", pin=None):
        def attempt():
            if sum((bool(before), bool(after), pin is not None)) != 1:
                raise Refused("Say one of before, after, pin or unpin.")
            ticket = self._subject(key)
            if pin is not None:
                self._no_epic(ticket, "cannot be pinned: pin its tickets")
                self._set(ticket, **{"add" if pin else "drop": ("pinned",)})
                undo = self._request("order", ticket, pin=not pin) if self._was(ticket)["pinned"] != bool(pin) else None
                return Done([ticket["number"]], undo, "%s is %s." % (ticket["key"], "pinned" if pin else "not pinned"))
            other = self._find(before or after)
            if other["number"] == ticket["number"]:
                raise Refused("%s cannot come before or after itself." % ticket["key"])
            if not ticket["epic"] or ticket["epic"] != other["epic"]:
                raise Refused("%s and %s are not in the same epic, so they have no order." % (
                    ticket["key"], self._name(other)))
            epic = self._find(ticket["epic"])
            line = self._children(epic)
            if line.index(ticket["number"]) - line.index(other["number"]) != (-1 if before else 1):
                self._write("PATCH", "issues/%d/sub_issues/priority" % epic["number"], {
                    "sub_issue_id": ticket["id"], "before_id" if before else "after_id": other["id"]})
            return Done([ticket["number"]], self._place(ticket, epic, other, bool(before)), "%s comes right %s %s in %s." % (
                ticket["key"], "before" if before else "after", self._name(other), epic["key"]))
        return self._run(attempt)

    def _place(self, ticket, epic, other, before):
        """The request for the ticket's former place in its epic."""
        node = self.first[1][epic["number"]]
        line = [None if model._foreign(child, node) else child["number"] for child in node["subIssues"]["nodes"]]
        at = line.index(ticket["number"])
        if at - line.index(other["number"]) == (-1 if before else 1):
            return None
        name = lambda index: self._name(self.by_number[line[index]]) if line[index] in self.by_number else None
        if at and name(at - 1):
            return self._request("order", ticket, after=name(at - 1))
        return self._request("order", ticket, before=name(at + 1)) if not at and name(at + 1) else None

    def note(self, key, text):
        def attempt():
            ticket = self._subject(key, keyless=True)
            if not (text or "").strip():
                raise Refused("A note needs a text.")
            self._note(ticket, text)
            return Done([ticket["number"]], say="The note is on %s." % self._name(ticket))
        return self._run(attempt)

    def comment(self, key, kind, ident, text):
        """For the run engine: one comment per kind and id, brought up to date when it differs."""
        def attempt():
            if kind not in KINDS:
                raise Refused("There is no comment of the kind %s: use %s." % (kind, ", ".join(KINDS)))
            ticket = self._subject(key)
            self._comment(ticket, kind, ident, text or "")
            return Done([ticket["number"]], say="The %s comment is on %s." % (kind, ticket["key"]))
        return self._run(attempt)

    def tick(self, key, verdicts):
        """`verdicts`: criterion text -> met, not-met or unverified, which changes nothing."""
        def attempt():
            ticket = self._subject(key)
            wrong = [str(verdict) for verdict in verdicts.values() if verdict not in VERDICTS]
            if wrong:
                raise Refused("There is no verdict %s: use %s." % (wrong[0], ", ".join(VERDICTS)))
            try:
                body = model.tick(ticket["body"], verdicts)
            except ValueError as error:
                raise Refused("%s has %s: use its exact text." % (ticket["key"], error))
            self._set(ticket, body=body)
            return Done([ticket["number"]], say="The acceptance criteria of %s are up to date." % ticket["key"])
        return self._run(attempt)

    def claim(self, key, run, take_over=False):
        def attempt():
            ticket = self._subject(key)
            self._open(ticket)
            self._take(ticket, run, take_over)
            return Done([ticket["number"]])
        return self._run(attempt)

    def release(self, key):
        """Gives up this checkout's claim. One that was taken over since is left alone."""
        def attempt():
            ticket = self._subject(key)
            if ticket["claim"] and not ticket["claim"]["mine"]:
                return Done([ticket["number"]], say=self._elsewhere(ticket, self.claims[ticket["key"]]) +
                            ", so nothing was released.")
            self._set(ticket, drop=("in progress",))
            self._free(ticket)
            return Done([ticket["number"]])
        return self._run(attempt)

    def deliver(self, keys, release, note=""):
        def attempt():
            name = " ".join((release or "").split())
            if not self.settings["delivers"]:
                raise Refused("This project does not deliver: a merged ticket is done. /notion-dev:setup changes that.")
            if not name:
                raise Refused("Say which release this is.")
            tickets = [self._subject(key) for key in _listed(keys)]
            tickets = list({ticket["number"]: ticket for ticket in tickets}.values())
            if not tickets:
                raise Refused("Say which ticket was delivered.")
            wrong = [self._stage(t) for t in tickets
                     if t["is_epic"] or t["stage"] != "merged" and (t["stage"], t["release"]) != ("delivered", name)]
            if wrong:
                raise Refused("Nothing was marked as delivered, because only merged tickets can be: %s." % "; ".join(wrong))
            text = "Delivered in %s." % name + ("\n\n" + note.strip() if (note or "").strip() else "")
            self._fits(text + " " * MARKER_ROOM)
            left = [t for t in tickets if t["stage"] == "merged"]
            milestone = self._milestone(name) if left else None
            for ticket in tickets:
                done = [t for t in tickets if t not in left]
                self.hint = "Delivered so far: %s. Still to do: %s. Run it again to finish." % (
                    self._keys(done) or "none", self._keys(left) or "none")
                if ticket in left or (note or "").strip():      # the comment first: the stage says all is done
                    self._comment(ticket, "delivery", hashlib.sha256(name.encode("utf-8")).hexdigest()[:32], text)
                if ticket in left:
                    self._set(ticket, add=("delivered",), milestone=milestone)
                    left = [t for t in left if t is not ticket]
            return Done([t["number"] for t in tickets], say="Delivered in %s: %s." % (name, self._keys(tickets)),
                        extra=self._promises([t["key"] for t in tickets]))
        return self._run(attempt)

    def _milestone(self, title):
        for found in self.github.rest("GET", "milestones?state=all"):
            if found["title"] == title:
                return found["number"]
        return self._write("POST", "milestones", {"title": title})["number"]

    def _promises(self, keys):
        """Open sign-offs and promised deliverables of these tickets in the epic briefs, as a warning."""
        from knowledge import release_ledger
        found, unread = [], []
        for path in brief_paths(self.root):
            try:
                lines = path.read_text(encoding="utf-8").split("\n")
            except (OSError, ValueError):
                unread.append(path.name)
                continue
            ledger = release_ledger(lines, {"children": []})
            found += ["sign-off for %s (%s)" % (row["obligation"], row["key"]) for row in ledger["obligations"]
                      if row["key"] in keys and row["signoff"] and not row["released"]]
            found += ["%s, promised for %s (%s)" % (row["deliverable"], row["for"], row["key"])
                      for row in ledger["commitments"] if row["key"] in keys and not row["released"]]
            found += [error for error in ledger["errors"] if any("[%s]" % key in error for key in keys)]
        return _joined("Still open in the epic brief: " + "; ".join(found) if found else "",
                       "Could not read %s to look for open sign-offs" % ", ".join(unread) if unread else "")
