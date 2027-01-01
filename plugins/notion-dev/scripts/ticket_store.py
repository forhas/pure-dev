#!/usr/bin/env python3
"""Every ticket change and its rules: read GitHub, check, write only what is missing, read back.

Other windows, machines and people change tickets at the same time. So a write says only what it means
(one label, not the list), a refused write is looked at again before it is reported, and text and
claims are compared with what this call saw first.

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
from urllib.parse import quote
import uuid

from card import brief_paths, config, dictionary, read_object
import github as transport
from github import Rejected, Unavailable
import ticket_model as model

NO_COMMIT = "0" * 40
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
CLAIMS = "notion-dev/claims/"
ACTIVITY = """query Activity($owner:String!,$name:String!,$cursor:String){repository(owner:$owner,name:$name){
  refs(refPrefix:"refs/heads/ticket/",first:100,after:$cursor){pageInfo{hasNextPage endCursor}
    nodes{prefix name target{... on Commit{committedDate}}}}
  pullRequests(first:100,orderBy:{field:UPDATED_AT,direction:DESC}){
    nodes{url updatedAt headRefName isCrossRepository}}}}"""
# Changes a reference only if it is still at beforeOid; NO_COMMIT as afterOid deletes it.
UPDATE_REFS = """mutation UpdateRefs($repository:ID!,$refs:[RefUpdate!]!){
  updateRefs(input:{repositoryId:$repository,refUpdates:$refs}){clientMutationId}}"""
NOT_SET_UP = ("This project does not keep its tickets on GitHub yet: run /notion-dev:setup, "
              "or /notion-dev:setup --from-notion to move them there.")
BRANCH_RE = re.compile(r"ticket/(" + model.KEY + r")(?:-|$)")
TYPES = ("feature", "bug", "improvement", "research", "internal")
MOVES = ("to-decide", "ready", "in-progress", "merged", "dropped")
KINDS = ("claim", "pr", "implementation", "resolution", "delivery", "epic-log", "note", "import")
VERDICTS = ("met", "not-met", "unverified")
OWN_EPIC = "%s cannot wait for its own epic: the epic closes after its tickets."
NOT_TICKED = "Not ticked, because the text changed: "
TEXT_LIMIT = 65536
MARKER_ROOM = 100       # for the marker line of a comment whose text is checked before the first write
CHILD_LIMIT = 100
AGAIN = "The change may be half made: run it again, nothing is done twice."

Result = namedtuple("Result", "ok message tickets undo")
# What a change hands back: issue numbers, undo, a sentence instead of or after the ticket's stage, and
# a last check of what was read back.
Done = namedtuple("Done", "numbers undo say extra check", defaults=(None, "", "", None))


class Refused(ValueError):
    """The change is not allowed; the text is for the person. `text` is the newer text of an edit."""

    def __init__(self, message, text=None):
        super().__init__(message)
        self.text = text


class Raced(Refused):
    """Somebody else was faster, or so it seems: another look decides. The advice is left out where running
    it again is not safe."""

    def __init__(self, message, advice=": run it again"):
        super().__init__(message + advice)
        self.message = message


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


def _plain(ticket):
    """The fingerprint without the key, which accepting may add."""
    return model.fingerprint(ticket["title"], ticket["body"])


def _exact(text):
    return "\n".join(model._lines(text)).strip()


def _with_context(body, rows):
    """The text with these lines at the end of its Context."""
    try:
        return model.with_section(body, "Context", "\n\n".join(filter(None, [model.sections(body).get("Context", "")] + rows)))
    except ValueError:      # a code fence that is not closed: the reply names them
        return body


def _unreadable(body):
    """What an epic's reply says about a "Done when" list that `goal_state` could never find met."""
    lines = model.goal_lines(body)
    items, errors = model.done_when(lines)
    bad = [error.split("item: ", 1)[1] for error in errors if "item: " in error]
    if errors and not bad or items is None:     # no items, or a heading of another form
        bad = [line.strip() for line in lines if re.match(r"\W*done when\W*$", line, re.I)]
    return ("In its \"Done when\" list this cannot be read: %s. The form is a line `Done when:` and under it `- [<key>] resolved`, "
            "`- [<key>] verdict recorded` or `- external: <condition> — open`." % "; ".join(bad)) if bad else ""


class Store:
    def __init__(self, project, github=None, now=lambda: datetime.now(timezone.utc), tickets=None):
        """`tickets`: the config's `tickets` object, while a move from Notion has not written it yet."""
        from setup_project import origin
        from workflow import primary
        try:
            self.root = primary(project)
        except (OSError, ValueError, subprocess.CalledProcessError):
            raise Refused("%s is not in a Git checkout: run this in the project's folder." % project)
        settings = config(self.root)
        tickets, key = dictionary(tickets or settings.get("tickets")), dictionary(settings.get("project")).get("key")
        if not (key and tickets.get("owner") and re.match(r"[\w.-]+/[\w.-]+$", str(tickets.get("repo")))):
            raise Refused(NOT_SET_UP)
        self.settings = {"repo": tickets["repo"], "owner": tickets["owner"], "key": key,
                         "delivers": bool(tickets.get("delivers"))}
        code = origin(self.root)        # where branches and pull requests are; the tickets can be in another repository
        self.code = self.settings["code"] = tickets["repo"] if code.lower() in ("", tickets["repo"].lower()) else code
        self.claims = {}
        # Git Bash and WSL share the machine's name but not the checkout's path.
        self.me = {"machine": platform.node() or "this machine", "checkout": os.path.normcase(str(self.root))}
        self.github = github or transport.GitHub(tickets["repo"], self.root)
        self.now, self.path = now, self.root / ".claude/notion-dev/tickets.json"
        self.commits = {}       # claim commits never change
        self.claims, self.first, self.own, self.claims_stale = {}, None, set(), False      # until the first read
        self.landed = False     # whether a claim of this call was on GitHub; None: its reply was lost

    # ---- reading ----

    def load(self):
        """The Board, read now. It is worth having even when it cannot be saved."""
        with self._plainly():
            self._read()
            self._compose()
        self._save()
        return self.board

    def cached(self):
        """The last Board that was saved, or None. Its `synced` says how old it is."""
        board = self._saved()
        return {name: value for name, value in board.items() if name not in ("began", "change")} if board else None

    def _saved(self):
        """The file: the Board, plus when its reading began and whether it is a change's read-back."""
        board = read_object(self.path)
        return board if board and board.get("version") == 2 and board.get("repo") == self.settings["repo"] else None

    def show(self, key):
        """{"ticket": Ticket v1, "text": …}. `text.seen` is what `edit` takes back."""
        with self._plainly():
            self._read()
            ticket = self._subject(key, keyless=True)
            self._compose()
        self._save()
        return {"ticket": self._row(ticket["number"]), "text": self._text(ticket)}

    def everything(self):
        """(the issues as GitHub has them, every comment included, by number; their tickets). Nothing is saved."""
        with self._plainly():
            self._read()
            for number, node in self.nodes.items():
                while dictionary(dictionary(node.get("comments")).get("pageInfo")).get("hasNextPage"):
                    self._page(number)
            self._parse()
        return self.nodes, self.tickets

    def epic(self, key):
        """An epic as `knowledge.py epic-goal` reads it: its text, its tickets in order and its log."""
        shown = self.show(key)
        ticket = shown["ticket"]
        if not ticket["is_epic"]:
            raise Refused("%s is not an epic." % self._name(ticket))
        inside = model.in_order(self.board, ticket["key"])
        problems = list(dict.fromkeys(t["problem"] for t in [ticket] + inside if t["problem"]))
        return {"epic": {"key": ticket["key"], "status_class": "open" if ticket["open"] else "resolved"},
                "children": [{"key": t["key"], "title": t["title"], "status_class": model.status_class(t)}
                             for t in inside], "problems": problems,
                "twice": sorted(model.twice(self.board["tickets"])), "body": self.by_number[ticket["number"]]["body"],
                "log": "\n\n".join(c["text"] for c in shown["text"]["comments"] if c["kind"] == "epic-log")}

    def fresh(self, number):
        """One ticket as GitHub has it now, with its `body` and `on_hold` (by label or by text). One call,
        and one more per page of comments until its acceptance is found. Its epic is not read, its claim
        is that of the last full reading, and nothing is saved."""
        with self._plainly():
            node = self._ask(model.TICKET_QUERY, number=number, cursor=None)["repository"]["issue"]
            self.at, self.all_nodes, self.nodes = self.now(), [node], {number: node}
            while model.incomplete([node], self.settings):
                self._page(number)
            self._parse()
        ticket = self.tickets[0]
        return dict(ticket, on_hold=bool(ticket["text_sha"]) and (
            self._has(ticket, "on hold") or bool(model.sections(ticket["body"]).get("On hold"))))

    def whereabouts(self, ticket):
        """Where a ticket of the last full reading is in progress, for people."""
        return self._elsewhere(ticket, self.claims[ticket["key"]])

    def taken(self, ticket):
        """Where another machine or checkout holds the ticket now, or "". One call; two when it is claimed."""
        ref = "refs/" + CLAIMS + ticket["key"]
        with self._plainly():
            found = self.github.rest("GET", "git/matching-refs/" + CLAIMS + ticket["key"])      # also those it only begins
            claim = next((self._claim_of(one["object"]["sha"]) for one in found if one["ref"] == ref), None)
        ours = claim and all(claim[name] == self.me[name] for name in self.me)
        return self._elsewhere(ticket, claim) if claim and not ours else ""

    def _text(self, ticket):
        comments = []
        for comment in self.nodes[ticket["number"]]["comments"]["nodes"]:
            kind, text = model.marked(comment["body"])[0], comment["body"].replace("\r\n", "\n")
            comments.append({"by": (comment["author"] or {}).get("login", ""), "at": comment["createdAt"],
                             "kind": kind, "text": text.partition("\n")[2] if kind else text})
        return {"title": ticket["title"], "body": model.requirements(ticket["body"]), "seen": _seen(ticket),
                "sections": model.sections(ticket["body"]), "comments": comments}

    def _ask(self, query, repo="", **variables):
        owner, name = (repo or self.settings["repo"]).split("/")
        return self.github.graphql(query, dict(variables, owner=owner, name=name))

    def _read(self):
        """One call per 100 issues, one for the claims and one for each new claim."""
        self.at, self.stale, self.claims_stale = self.now(), set(), False
        self.began, nodes, cursor = self.at, [], None
        while True:
            data = self._ask(model.QUERY, cursor=cursor)
            page = data["repository"]["issues"]
            nodes += page["nodes"]
            if not page["pageInfo"]["hasNextPage"]:
                break
            cursor = page["pageInfo"]["endCursor"]
        self.viewer, self.repository = data["viewer"]["login"], data["repository"]["id"]
        self.all_nodes = nodes
        self.nodes = {node["number"]: node for node in nodes if isinstance(node, dict) and "number" in node}
        self._read_claims()
        self._complete()

    def _read_claims(self):
        self.claims = {ref["ref"].rsplit("/", 1)[1]: self._claim_of(ref["object"]["sha"])
                       for ref in self.github.rest("GET", "git/matching-refs/" + CLAIMS)}
        self.claims_stale = False
        if any(claim["sha"] in self.own for claim in self.claims.values()):
            self.landed = True

    def _look(self):
        """Read back what this call wrote to, with what others changed last: one call instead of all."""
        self.at, numbers, fresh = self.now(), sorted(self.stale), {}
        for start in range(0, len(numbers) or 1, 50):
            found = self._ask(model.look_query(numbers[start:start + 50]))["repository"]
            for node in found.pop("recent")["nodes"] + list(found.values()):
                fresh[node["number"]] = node
        self.nodes.update(fresh)
        self.all_nodes = [fresh.pop(node["number"], node) if isinstance(node, dict) and "number" in node else node
                          for node in self.all_nodes] + list(fresh.values())
        for number in self.nodes:       # what the others say about these issues
            for linked in self._blockers(number):
                if linked["number"] in self.nodes:
                    there = self.nodes[linked["number"]]
                    linked.update({name: there[name] for name in ("title", "state", "stateReason")})
        self.stale = set()
        if self.claims_stale:
            self._read_claims()
        self._complete()

    def _complete(self):
        """Parse, with the further comments that decide about acceptance or show work."""
        self._parse()
        while True:
            short = set(model.incomplete(self.all_nodes, self.settings)) | {
                t["number"] for t in self.tickets if t["under_way"]
                and self.nodes[t["number"]]["comments"]["pageInfo"]["hasNextPage"]}
            if not short:
                return
            for number in short:
                self._page(number)
            self._parse()

    def _compose(self):
        """The Board of what was read; one more call if work is in progress."""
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
        working = {t["key"]: t for t in self.tickets if t["under_way"]}
        times, cursor = {}, None
        while working:
            try:
                data = self._ask(ACTIVITY, self.code, cursor=cursor)["repository"]
            except Rejected:
                if self.code == self.settings["repo"]:
                    raise
                break       # no access to the code: the tickets are there all the same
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
        for row in self.board["tickets"]:
            if row["number"] == number:
                return row
        name = self._name(self.by_number.get(number, {"key": "", "number": number}))
        raise Refused("GitHub's list does not show %s yet: look at it with `tickets show %s` in a moment." % (name, name))

    def _save(self):
        """Write the list for the window; "" or why it could not be saved.

        A list is worth what its reading saw. A plain look gives way to one that began later, and to a
        change's read-back in any doubt. A change knows only its own part anew: if another list was saved
        meanwhile, it reads all again, so that neither change is missing."""
        from runtime import atomic_json, state_lock
        from workflow import local_dir
        fine = lambda moment: moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        change = part = self.made
        # A look that began before the last write must not replace this list.
        stamp = self.written if change else self.began
        try:
            local_dir(self.root)
            for _ in range(2):
                with state_lock(self.path.with_suffix(".lock"), 10):
                    known = self._saved() or {}
                    there = known.get("began", "")
                    if there > fine(self.now()):
                        there = ""      # from the future: a clock was wrong
                    if part:
                        late = there >= fine(self.began)
                    else:
                        late = there > fine(stamp) or there == fine(stamp) and known.get("change", False) and not change
                    if not late:
                        atomic_json(self.path, dict(self.board, began=fine(stamp), change=change))
                if not late or not part:
                    break
                self._read()
                self._compose()
                part, stamp = False, self.began
        except (OSError, ValueError) as error:
            return "The list on this machine could not be saved (%s)." % error
        return ""

    # ---- the frame of a change ----

    @contextmanager
    def _plainly(self, repo=""):
        """`wrote`: a write was tried. `made`: one was, or may have been, taken by GitHub."""
        self.wrote, self.made, self.hint = False, False, AGAIN
        try:
            yield
        except Rejected as error:
            if error.status in (401, 403, 404):
                why = "GitHub refused this (%s): check that `gh auth status` names an account that may write to %s" % (
                    error.message, repo or self.settings["repo"])
            else:
                why = "GitHub refused this: " + error.message
            raise Refused(_joined(why, self.hint if self.made else ""))
        except Refused as error:
            if self.made and self.hint != AGAIN:
                raise Refused(_joined(getattr(error, "message", str(error)), self.hint), error.text)
            raise
        except Unavailable as error:
            raise Unavailable(_joined(str(error), self.hint) if self.made else str(error), error.until)

    def _write(self, method, path, body=None, number=None):
        """`number`: an issue it changes that the path does not name."""
        return self._sent((method, path, body), number, lambda: self.github.rest(method, path, body))

    def _sent(self, request, number, send):
        issue = re.match(r"issues/([0-9]+)", request[1])
        self.wrote, self.last = True, repr(request)
        try:
            reply = send()
        except Unavailable:
            self.made = True
            raise
        finally:
            self.stale.update(n for n in (number, issue and int(issue.group(1))) if n)
            self.written = self.now()
        self.made = True
        return reply

    def _run(self, attempt):
        """`attempt` writes only what is missing, so looking again and going on is safe. That is done once
        after a lost reply, and after a refused write as long as it is not the same one again: another
        window may have made the same change."""
        with self._plainly():
            self.first, self.own, self.landed, self.taking, self.unlabelled = None, set(), False, None, set()
            lost, failed = False, set()
            while True:
                try:
                    self._read()
                    if self.first is None:
                        self.first = (self.by_number, dict(self.nodes), self.claims)
                    done = attempt()
                    self._read_back(done)
                    break
                except transport.Broken:
                    if lost or not self.wrote:
                        raise
                    lost = True
                except (Raced, Rejected) as error:
                    raced = isinstance(error, Raced)
                    what = str(error) if raced else self.last if self.wrote else None
                    if what is None or what in failed or not raced and error.status not in (404, 409, 422):
                        self._give_up()
                        raise
                    failed.add(what)
                except Refused:
                    self._give_up()
                    raise
            rows = [self._row(number) for number in done.numbers]
        trouble = self._save()      # may read again, and a list can lag behind what was read back
        message = _joined(done.say or self._stage(rows[0]), done.extra, trouble)
        return Result(True, message, rows, done.undo)

    def _read_back(self, done):
        if self.stale or self.claims_stale:
            self._look()
        for number in self.unlabelled:      # somebody claimed it while this call took the label off
            ticket = self.by_number[number]
            if ticket["open"] and ticket["key"] in self.claims:
                self._label(ticket, "in progress")
        for number in done.numbers:
            self._single(number)
        for _ in range(3):
            if done.check:
                done.check()
            if not self.stale and not self.claims_stale:
                break
            self._look()        # the check wrote, so it has to hold for what is there now
        else:
            raise Raced("%s is being changed by somebody else" % self._name(self.by_number[done.numbers[0]]))
        self._compose()

    def _single(self, number):
        """Of equal comments that two windows made at once, the first stays."""
        seen, comments = set(), self.nodes[number]["comments"]["nodes"]
        for comment in sorted(comments, key=lambda c: c["databaseId"]):
            if model.marked(comment["body"])[0]:
                same = ((comment["author"] or {}).get("login"), _exact(comment["body"]))
                if same in seen:
                    self._forget(number, [comment])
                seen.add(same)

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

    def _ours(self, node):
        """Written by the login `gh` is signed in with: a marker in anybody else's text is no mark of ours."""
        return ((node.get("author") or {}).get("login") or "").lower() == self.viewer.lower()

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

    def _epic(self, key, ticket=None, is_epic=False, more=1):
        """The epic the ticket, or `more` new ones, may go into."""
        epic = self._find(key)
        if not epic["is_epic"]:
            raise Refused("%s is not an epic." % self._name(epic))
        if is_epic:
            raise Refused("An epic cannot be part of another epic.")
        children = self._children(epic)
        if ticket and ticket["number"] in children:
            return epic
        self._open(epic)
        if len(children) + more > CHILD_LIMIT:
            raise Refused("%s is full: GitHub allows %d tickets in an epic, so start another one." % (
                epic["key"], CHILD_LIMIT))
        if ticket and epic["number"] in [blocker["number"] for blocker in self._blockers(ticket["number"])]:
            raise Refused(OWN_EPIC % self._name(ticket))
        return epic

    # ---- writes, each only if needed ----

    def _patch(self, ticket, **fields):
        if fields:
            self._write("PATCH", "issues/%d" % ticket["number"], fields)

    def _retext(self, ticket, title=None, body=None):
        """GitHub cannot be asked to change a text only if it is still the same, so look right before."""
        node, path = self.nodes[ticket["number"]], "issues/%d" % ticket["number"]
        fields = {name: value for name, value in (("title", title), ("body", body))
                  if value is not None and value != (node[name] or "")}
        if fields:
            live = self.github.rest("GET", path)
            if any(_exact(live[name]) != _exact(node[name]) for name in ("title", "body")):
                raise Raced("The text of %s is being changed by somebody else" % self._name(ticket))
            self._write("PATCH", path, fields)

    def _has(self, ticket, name):
        return name in [label.lower() for label in _labels(self.nodes[ticket["number"]])]

    def _label(self, ticket, name):
        if not self._has(ticket, name):
            self._write("POST", "issues/%d/labels" % ticket["number"], {"labels": [name]})

    def _unlabel(self, ticket, name):
        for label in _labels(self.nodes[ticket["number"]]):
            if label.lower() == name:
                self._write("DELETE", "issues/%d/labels/%s" % (ticket["number"], quote(label, safe="")))

    def _comment(self, ticket, kind, ident, text):
        """The one comment with this marker."""
        try:
            line = model.marker(kind, ident)
        except ValueError:
            raise Refused("%s cannot be the id of a comment: use letters, digits and : . _ - only." % (ident or '""'))
        body = self._fits(line + "\n" + _exact(text))
        for comment in self.nodes[ticket["number"]]["comments"]["nodes"]:
            if model.marked(comment["body"]) == (kind, ident) and self._ours(comment):
                if _exact(comment["body"]) != body:
                    self._write("PATCH", "issues/comments/%d" % comment["databaseId"], {"body": body}, ticket["number"])
                return
        self._write("POST", "issues/%d/comments" % ticket["number"], {"body": body})

    def _note(self, ticket, text):
        text = _exact(text)
        self._comment(ticket, "note", hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:32], text)

    def _approve(self, ticket, wanted):
        """The owner's one acceptance comment holds this fingerprint."""
        given = model.acceptances(self.nodes[ticket["number"]], self.settings["owner"])
        stale = [comment for comment, found in given if found != wanted]
        if len(stale) == len(given):
            body = {"body": model.marker("accept", wanted) + "\nAccepted."}
            if stale:
                self._write("PATCH", "issues/comments/%d" % stale.pop(0)["databaseId"], body, ticket["number"])
            else:
                self._write("POST", "issues/%d/comments" % ticket["number"], body)
        self._forget(ticket["number"], stale)

    def _withdraw(self, ticket):
        """No acceptance is left, and one comment says so: a repeated `create` must not accept again."""
        given = [c for c, _ in model.acceptances(self.nodes[ticket["number"]], self.settings["owner"])]
        if given and model.marked(given[0]["body"])[1] != model.WITHDRAWN:
            self._write("PATCH", "issues/comments/%d" % given[0]["databaseId"], {
                "body": model.marker("accept", model.WITHDRAWN) + "\nNo longer accepted."}, ticket["number"])
        self._forget(ticket["number"], given[1:])

    def _forget(self, number, comments):
        for comment in comments:
            self._write("DELETE", "issues/comments/%d" % comment["databaseId"], number=number)

    def _join(self, number, database_id, epic):
        if number not in self._children(epic):
            self._write("POST", "issues/%d/sub_issues" % epic["number"],
                        {"sub_issue_id": database_id, "replace_parent": True}, number)

    def _leave(self, ticket):
        epic = self._find(ticket["epic"])
        self._write("DELETE", "issues/%d/sub_issue" % epic["number"], {"sub_issue_id": ticket["id"]})
        self.stale.add(ticket["number"])

    def _wait(self, ticket, blockers):
        number = ticket["number"]
        there = [b["number"] for b in self._blockers(number)] if number in self.nodes else []      # or just made
        for blocker in blockers:
            if blocker["number"] not in there:
                try:
                    self._write("POST", "issues/%d/dependencies/blocked_by" % ticket["number"],
                                {"issue_id": blocker["id"]})
                except Rejected as error:
                    if error.status != 422:
                        raise
                    raise Raced("%s cannot wait for %s: GitHub says %s" % (
                        ticket["key"], self._name(blocker), error.message), advice="")

    def _blockers(self, number):
        """What an issue waits for, as far as it is in this repository."""
        node = self.nodes[number]
        try:
            return [linked for linked in node["blockedBy"]["nodes"] if not model._foreign(linked, node)]
        except (KeyError, TypeError):
            return []       # a broken issue has a row that says so

    def _settle(self, number, moved):
        """No two issues keep one key: the one with the higher issue number takes the next. An issue that
        got its key later (`moved`) gives a rival that is being created one chance to do so, then moves."""
        waited = False
        for _ in range(6):
            ticket = self.by_number[number]
            rivals = [t["number"] for t in self.tickets if t["key"] == ticket["key"] and t["number"] != number]
            if not rivals or number < min(rivals) and not moved:
                return
            if number < min(rivals) and not waited:
                waited = True
                time.sleep(2)
            else:
                self._number(ticket)
                moved, waited = True, False
            self._look()
        raise Refused(_joined("Other tickets are being created at the same moment", AGAIN if self.hint == AGAIN else ""))

    def _number(self, ticket):
        self._retext(ticket, "[%s] %s" % (model.next_key(self.tickets, self.settings["key"]), ticket["title"].strip()))

    # ---- claims ----

    def _elsewhere(self, ticket, claim):
        place = claim["machine"]
        if place == self.me["machine"] and claim["checkout"]:
            place += " in " + claim["checkout"]
        return "%s is in progress on %s since %s" % (ticket["key"], place, _when(claim["at"]))

    def _unaccepted(self, ticket):
        return ("The text of %s changed since it was accepted: read it and accept it again."
                if ticket["accepted"] == "changed" else "%s is not accepted: accept it first.") % self._name(ticket)

    def _may_take(self, ticket, take_over=False):
        self._no_epic(ticket, "is not worked on itself: take one of its tickets")
        key, held = ticket["key"], self.claims.get(ticket["key"])
        if self._was(ticket)["open"]:
            self._open(ticket)      # closed during this call: that was somebody else
        if ticket["accepted"] != "yes":
            raise Refused(self._unaccepted(ticket))
        if held and ticket["claim"]["mine"]:
            return
        # Taking over is about the claim the caller saw, not one that somebody made since.
        if held and not (take_over and held["sha"] == self.first[2].get(key, {}).get("sha")):
            raise Refused(self._elsewhere(ticket, held) + ": go on there, or take it over.")

    def _take(self, ticket, run="", take_over=False):
        """Claim the ticket and mark it as in progress; a closed one is opened again."""
        self._may_take(ticket, take_over)
        key, held = ticket["key"], self.claims.get(ticket["key"])
        self.taking, self.claims_stale = (ticket["number"], str(run)), True     # `_taken` needs the claims as they are then
        if not (held and ticket["claim"]["mine"]):
            held = self._hold(key, held, dict(self.me, run=str(run), at=model._stamp(self.now())))
        self._patch(ticket, **self._opening(ticket))
        self._unlabel(ticket, "delivered")
        self._label(ticket, "in progress")
        self._comment(ticket, "claim", held["sha"], "In progress on %s since %s." % (held["machine"], held["at"]))

    def _hold(self, key, held, claim):
        """Makes `claim` the ticket's claim, in place of the one that was seen."""
        # The former claim as parent makes GitHub refuse the update if that claim was replaced meanwhile.
        message = json.dumps(claim, ensure_ascii=False, sort_keys=True)
        sha = self._write("POST", "git/commits", {
            "message": message, "tree": EMPTY_TREE, "parents": [held["sha"]] if held else []})["sha"]
        self.commits[sha] = message
        self.own.add(sha)
        before, self.landed = self.landed, None
        try:
            if held:
                self._write("PATCH", "git/refs/" + CLAIMS + key, {"sha": sha, "force": False})
            else:
                self._write("POST", "git/refs", {"ref": "refs/" + CLAIMS + key, "sha": sha})
            self.landed = True
        except Rejected as error:
            self.landed = before
            if error.status != 422:
                raise
            raise Raced("%s was taken by another machine at the same moment" % key)
        return dict(claim, sha=sha)

    def _taken(self, number):
        """What was read back: the ticket may have been closed, changed or taken over meanwhile."""
        ticket = self.by_number[number]
        held = self.claims.get(ticket["key"])
        if ticket["open"] and ticket["accepted"] == "yes" and held and ticket["claim"]["mine"]:
            if not self._has(ticket, "in progress"):
                self._label(ticket, "in progress")
                self.claims_stale = True
            return
        self._open(ticket)
        if ticket["accepted"] != "yes":
            raise Refused(self._unaccepted(ticket))
        raise Refused(self._elsewhere(ticket, held) + ": go on there, or take it over." if held else
                      "The claim of %s was given up meanwhile: run it again." % ticket["key"])

    def _give_up(self):
        """The one rule after a refusal, once this call began to take the ticket (one refused at the first
        check changes nothing). What the reference holds now decides: another claim, and neither it nor the label is ours to touch. No claim, and the label goes.
        A claim this call made goes, with the label. One this checkout held before for the same run stays,
        unless the ticket is closed or not accepted: then nobody may work on it."""
        if not self.taking:
            return
        number, run = self.taking
        for last in (False, True):
            try:
                self._read()
                ticket = self.by_number[number]
                key, held = ticket["key"], self.claims.get(ticket["key"])
                if held and held["sha"] not in self.own:
                    before = ticket["claim"]["mine"] and held["run"] == run and held == self.first[2].get(key)
                    if not before or ticket["open"] and ticket["accepted"] == "yes":
                        return
                if held and not self._unclaim(key, held["sha"]) or not self._has(ticket, "in progress"):
                    return
                self._unlabel(ticket, "in progress")
                self._read_claims()
                if key in self.claims:      # claimed while the label went
                    self._write("POST", "issues/%d/labels" % number, {"labels": ["in progress"]})
                return
            except (transport.Broken, Rejected):
                if last:
                    raise

    def _free(self, ticket):
        """Give up the claim this call found, then the label; never a newer claim or its label."""
        key, now = ticket["key"], self.claims.get(ticket["key"])
        if now:
            if now["sha"] != self.first[2].get(key, {}).get("sha") or not self._unclaim(key, now["sha"]):
                return
        if self._has(ticket, "in progress"):
            self.unlabelled.add(ticket["number"])
            self.claims_stale = True        # the read-back shows a claim made since
            self._unlabel(ticket, "in progress")

    def _unclaim(self, key, sha):
        """Whether the claim is gone; False if a newer one is there."""
        ref, self.claims_stale = "refs/" + CLAIMS + key, True
        try:
            self._sent(("mutation", ref, sha), None, lambda: self.github.graphql(UPDATE_REFS, {
                "repository": self.repository, "refs": [{"name": ref, "beforeOid": sha, "afterOid": NO_COMMIT}]}))
        except Rejected:        # the error does not say why, the reference does
            self._read_claims()
            if self.claims.get(key, {}).get("sha") == sha:
                raise
            self.claims_stale = True
            return key not in self.claims
        return True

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
        if to == "ready" and not was["is_epic"]:        # accepts, so only the text that was accepted before
            return self._request("move", ticket, to=to, seen=was["text_sha"])
        return self._request("move", ticket, to=to) if to else None

    def _request(self, op, ticket, **args):
        return {"op": op, "args": dict(args, key=self._name(ticket))}

    # ---- the changes ----

    def answered(self, once):
        """Whether the request of that name made an issue. Needs `load`."""
        mark = model.marker("create", once)
        return any(mark in model._lines(node.get("body")) and self._ours(node) for node in self.nodes.values())

    def worded(self, title, type, body):
        """Refused if a new ticket could not have these."""
        self._title(title), self._type(type), self._fits(self._body(body) + " " * MARKER_ROOM)

    def check(self, keys=(), epic="", more=1):
        """Refused if one of `keys` is no ticket, or if `epic` does not take `more` new ones. Needs `load`."""
        for key in keys:
            self._find(key)
        if epic:
            self._epic(epic, more=more)

    def create(self, title, type, body, epic="", waits_for=(), to_decide=False, once="", leave_gone=False):
        """`once` names the request: with the same one, the issue it made before is found and finished.
        `leave_gone`, for a run: a blocker that is not there any more, or an epic that takes no tickets now, is
        named in the text and the reply instead of refused, and without its epic the ticket waits for the owner."""
        try:
            mark = model.marker("create", once or uuid.uuid4().hex)
        except ValueError:
            raise Refused("%s cannot name a request: use letters, digits and : . _ - only." % once)
        title, kind, text = self._title(title), self._type(type), self._body(body)
        plain = text
        marked = lambda text: self._fits("\n\n".join(part for part in (text, mark) if part))
        text = marked(plain)

        sent = {}       # what this call knows of its issue, whatever GitHub shows

        def attempt():
            nonlocal text, to_decide
            number = min((n for n, node in self.nodes.items() if mark in model._lines(node.get("body"))
                          and self._ours(node)), default=sent.get("number"))
            if number and number not in self.nodes:
                self._shown(number)
            if sent.get("lost") and not number:
                raise Unavailable("GitHub did not say whether %s was created" % sent["lost"])
            found = self._subject("#%d" % number, keyless=True) if number else None
            if found and (not found["open"] or model.acceptances(self.nodes[number], self.settings["owner"])):
                # Finished before. What was changed or withdrawn since is the owner's.
                return Done([number], None if number in self.first[0] else self._request("move", found, to="dropped"),
                            extra=sent.get("named", ""))
            above, blockers, gone = None, [], []
            if epic:
                try:
                    above = self._epic(epic, found, kind == "epic")
                except Refused:
                    if not leave_gone:
                        raise
                    gone.append("Proposed epic: %s. It took no tickets when this one was made." % epic)
                    to_decide = True
            for key in _listed(waits_for):
                try:
                    blockers.append(self._find(key))
                except Refused:
                    if not leave_gone:
                        raise
                    gone.append("It was to wait for %s, which was not there any more." % key)
            if above and above["number"] in [blocker["number"] for blocker in blockers]:
                raise Refused(OWN_EPIC % "A ticket")
            if gone:
                before, text = text, marked(_with_context(plain, gone))
                if found and _exact(self.nodes[number]["body"]) == _exact(before):
                    self._retext(found, body=text)
            if found:
                name, database_id = found["key"], found["id"]
            else:
                name = model.next_key(self.tickets, self.settings["key"])
                self._once(once, "Look at `tickets list` first: %s may be there already, and running this again could "
                                 "make a second ticket" % name)
                try:
                    made = self._write("POST", "issues", {
                        "title": "[%s] %s" % (name, title), "body": text,
                        "labels": ["epic" if kind == "epic" else "type: " + kind]})
                except Unavailable:
                    sent["lost"] = name
                    raise
                number, database_id = made["number"], made["id"]
                self.stale.add(number)
            made_as = lambda key: self._once(once, "%s was created but may not be finished: look at it with `tickets "
                                                   "show %s`, and do not create it again" % (key, key))
            sent["number"] = number
            made_as(name)
            if above:
                self._join(number, database_id, self.by_number[above["number"]])
            self._wait({"number": number, "key": name}, blockers)
            self._shown(number)
            self._settle(number, False)
            ticket = self.by_number[number]
            made_as(ticket["key"])
            undo = None if number in self.first[0] else self._request("move", ticket, to="dropped")
            named = _joined(*gone, _unreadable(text) if kind == "epic" else "")
            if to_decide:
                return Done([number], undo, extra=named)
            if not self._is_owner():
                return Done([number], undo, extra=_joined(named, self._only_owner()))
            if ticket["text_sha"] != model.fingerprint("[%s] %s" % (ticket["key"], title), text):
                return Done([number], undo, extra=_joined(named, "Its text was changed meanwhile, so read it and accept it."))
            sent["named"] = named       # for a pass after this one, which finds the ticket finished
            self._approve(ticket, ticket["text_sha"])
            return Done([number], undo, extra=named, check=accepted)

        def accepted():
            """GitHub may not show the comment yet: one more look, before the reply says that it waits for the owner."""
            number = sent["number"]
            if not sent.get("looked") and not model.acceptances(self.nodes[number], self.settings["owner"]):
                sent["looked"] = True
                time.sleep(1)
                self.stale.add(number)
        return self._run(attempt)

    def _shown(self, number):
        """Ask for an issue that was just made by its number: a list may not have it yet."""
        self.stale.add(number)
        try:
            self._look()
        except Rejected as error:
            if error.status != 404:
                raise
            raise Refused(_joined("GitHub does not show the new issue yet", AGAIN if self.hint == AGAIN else ""))

    def _once(self, once, hint):
        """Only a request with an id of its own is safe to run again."""
        if not once:
            self.hint = hint

    def edit(self, key, title=None, type=None, epic=None, body=None, seen=None):
        """`epic` "none" takes the ticket out of its epic, and is all that one without a key can have changed.
        `seen` is `show(key)["text"]["seen"]`."""
        leaves = epic is not None and str(epic).strip().lower() in ("", "none")

        def attempt():
            ticket = self._subject(key, keyless=leaves and title is type is body is None)
            number, node, live = ticket["number"], self.nodes[ticket["number"]], model.requirements(ticket["body"])
            name = ticket["title"] if title is None else self._title(title, ticket["key"])
            text = live if body is None else self._body(body)
            new_title, new_body = node["title"], node["body"] or ""
            if name != ticket["title"]:
                new_title = "[%s] %s" % (ticket["key"], name)
            if text != live:
                new_body = self._with_kept(text, new_body)
            retitled = (new_title, new_body) != (node["title"], node["body"] or "")
            wanted = model.fingerprint(new_title, new_body)
            given = model.acceptances(node, self.settings["owner"])
            if retitled and (_seen(self._was(ticket)) if seen is None else seen) != _seen(ticket):
                if self.wrote:      # accepted in advance, and not going to be there
                    self._forget(number, [comment for comment, found in given if found == wanted])
                raise Refused("The text of %s changed since you opened it: put your change into the newer text "
                              "and save again." % ticket["key"], self._text(ticket))
            kind = None
            if type is not None:
                kind = self._type(type)
                if (kind == "epic") != ticket["is_epic"]:
                    raise Refused("A ticket cannot become an epic, nor an epic a ticket: create a new one.")
            above = self._epic(epic, ticket, ticket["is_epic"]) if epic is not None and not leaves else None

            renew = retitled and ticket["accepted"] == "yes" and self._is_owner()
            if renew and wanted not in [found for _, found in given]:
                # Accept the new text before it is there: stopping in between never costs the acceptance.
                self._write("POST", "issues/%d/comments" % number, {
                    "body": model.marker("accept", wanted) + "\nAccepted."})
            self._retext(ticket, new_title, new_body)
            if renew or not retitled and ticket["accepted"] == "yes":
                self._forget(number, [comment for comment, found in given if found != wanted])
            if kind and kind != "epic":
                self._label(ticket, "type: " + kind)
                for label in _labels(node):
                    if label.lower().startswith("type:") and label.lower() != "type: " + kind:
                        self._unlabel(ticket, label.lower())
            if above:
                self._join(number, ticket["id"], above)
            elif leaves and ticket["epic"]:
                self._leave(ticket)

            lost = retitled and wanted != ticket["text_sha"] and ticket["accepted"] == "yes" and not renew
            return Done([number], self._former(ticket, new_title, new_body, kind, above, leaves),
                        extra=_joined(self._only_owner() if lost else "", _unreadable(new_body) if ticket["is_epic"] else ""))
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
        if was["type"] and was["type"] != (kind or was["type"]):
            args["type"] = was["type"]
        return self._request("edit", ticket, **args) if args and ticket["key"] else None

    def _same_text(self, ticket, seen):
        """Only text the caller saw is accepted: `seen` is the `text_sha` it showed, and nothing may have
        changed since this call began."""
        if seen and seen not in (ticket["text_sha"], _plain(ticket)) or _plain(ticket) != _plain(self._was(ticket)):
            raise Refused("The text of %s changed since you saw it: read the newer text and accept that." %
                          self._name(ticket), self._text(ticket))

    def _accepted(self, number):
        """What was read back."""
        ticket = self.by_number[number]
        if ticket["accepted"] != "yes":
            self._same_text(ticket, "")
            raise Refused(self._unaccepted(ticket))

    def accept(self, key, epic="", seen=""):
        def attempt():
            ticket = self._subject(key, keyless=True)
            self._open(ticket)
            self._must_own()
            self._same_text(ticket, seen)
            number, is_epic = ticket["number"], self._has(ticket, "epic")
            above = self._epic(epic, ticket, is_epic) if epic else None
            if not ticket["key"]:
                self._number(ticket)
                self._look()
                self._settle(number, True)
            else:
                self._settle(number, False)
            ticket = self._subject("#%d" % number)
            self._same_text(ticket, "")
            if above:
                self._join(number, ticket["id"], self.by_number[above["number"]])
            if model.sections(ticket["body"]).get("On hold"):
                self._label(ticket, "on hold")      # typed by hand: the owner accepts it as it reads
            self._approve(ticket, ticket["text_sha"])
            was = self._was(ticket)
            moved = above and was["epic"] != above["key"]
            return Done([number], None if was["accepted"] == "yes" or moved else
                        self._request("move", ticket, to="to-decide"), check=lambda: self._accepted(number))
        return self._run(attempt)

    def move(self, key, to, reason="", seen="", leave_closed=False):
        """`ready`, `to-decide` and `in-progress` also open a closed ticket again. `merged` leaves a delivered one as it is.
        `leave_closed`, for a run: a ticket that is dropped or delivered stays so, and no merged one is dropped."""
        def stays(ticket):
            if not leave_closed or ticket["open"] or to == ticket["stage"] == "dropped":
                return False        # one that is dropped already may still have a claim to give up
            return to == "dropped" or ticket["stage"] in ("dropped", "delivered")

        def attempt():
            if to not in MOVES:
                raise Refused("There is no move to %s: use %s." % (to, ", ".join(MOVES)))
            ticket = self._subject(key, keyless=to in ("to-decide", "dropped"))
            stage, name, number, check = ticket["stage"], self._name(ticket), ticket["number"], None
            if stays(ticket):
                self._give_up()
                if not self.taking and ticket["claim"] and ticket["claim"]["mine"]:
                    self._free(ticket)
                return Done([number], say="No change: %s, so it stays as it is" % self._stage(ticket))
            if seen:
                self._same_text(ticket, seen)
            if to not in ("ready", "dropped"):
                self._no_epic(ticket, "is only open, done or dropped: use ready, dropped or close-epic")
            if to == "in-progress":
                self._may_take(ticket)
                change, check = lambda: self._take(ticket), lambda: self._taken(number)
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
                                  "to-decide, read it and accept it again." % name, self._text(ticket))
                if accepts:
                    self._must_own()
                    self._same_text(ticket, seen)
                    check = lambda: self._accepted(number)
                change = lambda: self._reopen(ticket, to, accepts)
            if reason and reason.strip() and not (leave_closed and stage == "dropped"):
                self._note(ticket, "%s: %s" % (to.capitalize(), reason.strip()))
            change()
            return Done([number], self._moved(ticket, to), check=check)
        try:
            return self._run(attempt)
        except Refused:
            # Refused because somebody closed it during this call: then it stays as they left it.
            if leave_closed and any(stays(t) for t in self.tickets if t["key"] == str(key).strip().upper()):
                return self._run(attempt)
            raise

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
            self._unlabel(ticket, "delivered")      # set by hand on an open ticket, it is no delivery
            self._patch(ticket, state="closed", state_reason=reason)
        self._free(ticket)

    def _opening(self, ticket):
        """What opens a closed ticket; one that was delivered also loses its release."""
        fields = {} if ticket["open"] else {"state": "open"}
        if ticket["release"] and self._has(ticket, "delivered"):
            fields["milestone"] = None
        return fields

    def _reopen(self, ticket, to, accepts):
        if to == "to-decide":
            self._withdraw(ticket)
        self._patch(ticket, **self._opening(ticket))
        self._unlabel(ticket, "delivered")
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
                self._patch(epic, state="closed", state_reason="completed")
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
            body = self._held(ticket, reason)
            self._label(ticket, "on hold")      # first: a reason without the label reads as changed text
            self._retext(ticket, body=body)
            was = self._was(ticket)
            on = "on hold" in [label.lower() for label in _labels(self.first[1][ticket["number"]])]
            text = _exact(reason)
            undo = (None if on and (was["hold"] == text or not was["hold"]) else
                    self._request("hold", ticket, reason=was["hold"]) if on else self._request("resume", ticket))
            return Done([ticket["number"]], undo)
        return self._run(attempt)

    def resume(self, key):
        def attempt():
            ticket = self._subject(key)
            self._open(ticket)
            self._retext(ticket, body=self._held(ticket, ""))
            self._unlabel(ticket, "on hold")
            was = self._was(ticket)
            return Done([ticket["number"]], self._request("hold", ticket, reason=was["hold"]) if was["hold"] else None)
        return self._run(attempt)

    def _held(self, ticket, reason):
        """The body with that reason in its "On hold" section."""
        body = self.nodes[ticket["number"]]["body"] or ""
        if model.sections(body).get("On hold", "") != _exact(reason):
            try:
                body = self._fits(model.with_section(body, "On hold", reason))
            except ValueError as error:
                raise Refused(str(error))
        return body

    def block(self, key, by):
        def attempt():
            ticket = self._subject(key)
            self._open(ticket)
            blockers = self._others(ticket, by)
            if ticket["epic"] and ticket["epic"] in [blocker["key"] for blocker in blockers]:
                raise Refused(OWN_EPIC % ticket["key"])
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
                (self._label if pin else self._unlabel)(ticket, "pinned")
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

    def tick(self, key, verdicts, leave_changed=False):
        """`verdicts`: criterion text -> met, not-met or unverified, which changes nothing. `leave_changed`,
        for a run: criteria that are no longer there are named, and the others ticked."""
        def attempt():
            ticket = self._subject(key)
            wrong = [str(verdict) for verdict in verdicts.values() if verdict not in VERDICTS]
            if wrong:
                raise Refused("There is no verdict %s: use %s." % (wrong[0], ", ".join(VERDICTS)))
            there, gone = dict(verdicts), []
            for text in verdicts if leave_changed else ():
                try:
                    model.tick(ticket["body"], {text: verdicts[text]})
                except ValueError:
                    if there.pop(text) != "unverified":
                        gone.append(text)
            try:
                body = model.tick(ticket["body"], there)
            except ValueError as error:
                raise Refused("%s has %s: use its exact text." % (ticket["key"], error))
            self._retext(ticket, body=body)
            return Done([ticket["number"]], say="The acceptance criteria of %s are up to date." % ticket["key"],
                        extra=NOT_TICKED + "; ".join(gone) if gone else "")
        return self._run(attempt)

    def may_claim(self, key, take_over=False):
        """Refuses what `claim` would refuse now, and changes nothing."""
        self.load()
        with self._plainly():
            self.first = (self.by_number, dict(self.nodes), self.claims)
            ticket = self._subject(key)
            self._open(ticket)
            self._may_take(ticket, take_over)

    def merged_heads(self, branch, base):
        """The last commit of each pull request from `branch` that was merged into `base`."""
        with self._plainly(self.code):
            found = self.github.rest("GET", "/repos/" + self.code + "/pulls?state=closed&head=" + quote(
                self.code.split("/")[0] + ":" + branch, safe=""))
        return [pull["head"]["sha"] for pull in found if pull["merged_at"] and pull["base"]["ref"] == base]

    def claim(self, key, run, take_over=False):
        def attempt():
            ticket = self._subject(key)
            self._open(ticket)
            self._take(ticket, run, take_over)
            return Done([ticket["number"]], check=lambda: self._taken(ticket["number"]))
        return self._run(attempt)

    def claim_record(self, key, run, take_over=False):
        """For recording a merged pull request: takes over the claim of a machine that is gone, in every state of
        the ticket, and changes nothing else. The time stays: the merge came after it."""
        def ours(number):
            """What was read back: a third machine may have taken it over meanwhile."""
            ticket = self.by_number[number]
            held = self.claims.get(ticket["key"])
            if not held:
                raise Refused("The claim of %s was given up meanwhile: run it again." % ticket["key"])
            if not ticket["claim"]["mine"]:
                raise Refused(self._elsewhere(ticket, held) + ": go on there, or take it over.")

        def attempt():
            ticket = self._subject(key)
            held = self.claims.get(ticket["key"])
            if not held:
                return Done([ticket["number"]])
            if not ticket["claim"]["mine"]:
                if not (take_over and held["sha"] == self.first[2].get(ticket["key"], {}).get("sha")):
                    raise Refused(self._elsewhere(ticket, held) + ": go on there, or take it over.")
                self._hold(ticket["key"], held, dict(self.me, run=str(run), at=held["at"]))
            self.claims_stale = True        # `ours` needs the claims as they are then
            return Done([ticket["number"]], check=lambda: ours(ticket["number"]))
        return self._run(attempt)

    def release(self, key):
        """Gives up this checkout's claim. One that was taken over since is left alone."""
        def attempt():
            ticket = self._subject(key)
            if ticket["claim"] and not ticket["claim"]["mine"]:
                return Done([ticket["number"]], say=self._elsewhere(ticket, self.claims[ticket["key"]]) +
                            ", so nothing was released.")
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
                if ticket in left or (note or "").strip():
                    self._comment(ticket, "delivery", hashlib.sha256(name.encode("utf-8")).hexdigest()[:32], text)
                if ticket in left:
                    self._patch(ticket, milestone=milestone)
                    self._label(ticket, "delivered")        # last: it says that all is done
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
