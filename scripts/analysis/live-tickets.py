#!/usr/bin/env python3
"""The tickets against real GitHub: what the fakes of the tests cannot prove. Not part of CI.

Usage:  python3 scripts/analysis/live-tickets.py [--leave]        (`python` in Git Bash on Windows; 2-4 minutes)

It creates ONE private repository `zz-ticket-probe-<random>` under the login `gh` is signed in with, runs the
plugin's own code of this checkout in it, and deletes exactly that repository, also after an error, Ctrl-C and
SIGTERM. `gh` needs the scope delete_repo for that; with --leave the repository stays, and the last line is the
command that removes it. Each part has its own project key and folder, so that they run at the same time.

One line per check, `ok` or `FAILED` with the reason. Exit code: 0 all ok; 1 something failed; 2 nothing was begun.
Everything in it is invented; only Notion is faked, with the fakes of scripts/tests. Standard library only.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from types import SimpleNamespace
import uuid

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
os.environ.pop("NOTION_DEV_GH_FAKE", None)
ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins/notion-dev"
sys.path[:0] = [str(PLUGIN / "scripts"), str(ROOT / "scripts/tests")]
import github  # noqa: E402
import import_notion as move  # noqa: E402
from runtime import bash_exe  # noqa: E402
import test_import_notion as fakes  # noqa: E402
import ticket_model as model  # noqa: E402
from ticket_store import Refused, Store  # noqa: E402

PREFIX = "zz-ticket-probe-"
LOOK_FOR = 45       # seconds, for a repository that GitHub does not show
LIMIT, CHILD_LIMIT = 10 * 60, 7 * 60     # seconds for all parts, and for one command: a resumed import may wait for minutes
TIMES = ("updated", "last_activity")       # not compared: GitHub moves them up to 5 s after a comment was edited
BODY = "## Requirements\n\nA cart for %s.\n\n## Acceptance criteria\n\n- [ ] It adds\n- [ ] It removes\n"
# Runs import_notion.py and dies right after GitHub took the second issue, before that is written down.
STOPPED = """import os, sys
sys.path.insert(0, sys.argv[1])
import github, import_notion
real, sent = github.GitHub.rest, []
def rest(self, method, path, body=None):
    reply = real(self, method, path, body)
    if path == "import/issues":
        sent.append(path)
        if len(sent) == 2:
            print(reply["id"], flush=True)
            os._exit(9)
    return reply
github.GitHub.rest = rest
sys.exit(import_notion.main(["run", "--root", sys.argv[2]]))
"""
stopping, printing, children = threading.Event(), threading.Lock(), set()


class Wrong(Exception):
    """What a check found."""


class Stop(Exception):
    """A part cannot go on."""


def expect(true, reason):
    if not true:
        raise Wrong(reason)


def refused(call, words):
    """The refusal, which has to say `words`."""
    try:
        call()
    except Refused as error:
        expect(words in str(error), "refused for another reason: %s" % error)
        return error
    raise Wrong("it was not refused")


def put(text):
    """Prints, if there is still somebody who reads: what has to be done afterwards does not depend on it."""
    try:
        print(text, flush=True)
    except (OSError, ValueError):
        pass


class Counted(github.GitHub):
    """The plugin's own way to GitHub. It counts the writes, and ends when the check is stopped."""
    writes = 0

    def _call(self, method, endpoint, body, read):
        if stopping.is_set():
            raise github.Unavailable("the check was stopped")
        self.writes += not read
        return super()._call(method, endpoint, body, read)


class Probe:
    """The one repository of this run, and what was found in it."""

    def __init__(self, login, folder):
        self.login, self.folder = login, folder
        self.name = PREFIX + uuid.uuid4().hex[:12]
        self.repo = login + "/" + self.name         # the only one that is ever deleted
        self.mark = "live-tickets " + uuid.uuid4().hex
        self.began, self.good, self.bad, self.tried = datetime.now(timezone.utc), 0, 0, False

    def line(self, good, text, reason="", took=None):
        if stopping.is_set():
            return
        with printing:
            self.good, self.bad = self.good + good, self.bad + (not good)
            put("%-6s %s%s%s" % ("ok" if good else "FAILED", text, "" if took is None else " (%.0f s)" % took,
                                 ": " + self.plain(reason) if reason else ""))

    def plain(self, reason):
        """In one line, and without the login."""
        return re.sub(r"\b%s\b/?" % re.escape(self.login), "", " ".join(str(reason).split()))[:600]

    # ---- the repository ----

    def create(self):
        put("The repository of this run: " + self.name)
        self.tried = True
        made = gh("repo", "create", self.repo, "--private", "--add-readme", "--description", self.mark)
        expect(made.returncode == 0, "the repository was not created: " + made.stderr)
        for _ in range(15):         # its first commit comes a moment later
            if gh("api", "repos/%s/commits?per_page=1" % self.repo).returncode == 0:
                return
            time.sleep(1)
        raise Wrong("the new repository has no commit")

    def found(self):
        """The repository as GitHub has it, None if there is none; Wrong if that is not known."""
        done = gh("api", "-i", "repos/" + self.repo)
        status = re.match(r"HTTP/\S+ (\d+)", done.stdout)
        if status and status.group(1) == "404":
            return None
        expect(done.returncode == 0, "GitHub did not say whether it is there: " + done.stderr)
        return json.loads(done.stdout.replace("\r\n", "\n").partition("\n\n")[2])

    def shown(self):
        """The same, but looked for over some time: one whose creation was cut off or not answered can show later."""
        end = time.monotonic() + LOOK_FOR
        while True:
            try:
                there, problem = self.found(), None
            except Wrong as error:
                there, problem = None, error
            if there:
                return there
            if time.monotonic() >= end:
                if problem:
                    raise problem
                return None
            time.sleep(3)

    def end(self, leave):
        """Deletes the repository, and returns (whether that is as it should be, what to print). It prints nothing and raises
        nothing."""
        if not self.tried:
            return True, ""
        command = "gh repo delete %s --yes" % self.name     # gh takes a name alone as one of the signed-in login
        try:
            there = self.shown()
            if there is None:
                return False, "FAILED the repository %s: GitHub does not show it. If it does later, remove it with: %s" % (self.name, command)
            if leave:
                return True, "The repository stays. Remove it with: " + command
            self.delete(there)
            return True, "ok     the repository is deleted"
        except Exception as error:
            return False, "FAILED the repository %s is not deleted: %s\nRemove it with: %s" % (self.name, self.plain(told(error)), command)

    def delete(self, there):
        """Only what this run created: the name, the description and the time have to fit."""
        expect(self.name.startswith(PREFIX) and there["full_name"] == self.repo and there["description"] == self.mark
               and there["private"] and model._when(there["created_at"]) >= self.began - timedelta(minutes=5),
               "this run did not create it")
        done = gh("repo", "delete", self.repo, "--yes")
        expect(done.returncode == 0, done.stderr)
        for _ in range(5):
            if self.found() is None:
                return
            time.sleep(1)
        raise Wrong("it is still there")


def gh(*args):
    """One call; in a group of its own, so that Ctrl-C does not end a deletion."""
    apart = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    try:
        return subprocess.run([shutil.which("gh") or "gh", *args], capture_output=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=60, **apart)
    except (OSError, subprocess.TimeoutExpired) as error:
        return SimpleNamespace(returncode=-1, stdout="", stderr=str(error))


def child(command, text="", cwd=None):
    """A command of the plugin, which ends with this check."""
    with subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        children.add(process)
        late = threading.Timer(CHILD_LIMIT, process.kill)
        late.start()
        try:
            out, err = process.communicate(text.encode("utf-8"))
        finally:
            late.cancel()
            process.kill()
            children.discard(process)
    return subprocess.CompletedProcess(command, process.returncode, *(raw.decode("utf-8", "replace") for raw in (out, err)))


def told(error):
    """What a check found, or an error nobody expected, with its place."""
    if isinstance(error, Wrong):
        return str(error)
    at = traceback.extract_tb(error.__traceback__)[-1:]
    return "%s: %s%s" % (type(error).__name__, error, "".join(" [%s:%d]" % (os.path.basename(one.filename), one.lineno) for one in at))


# ---- one part ----

class Part:
    def __init__(self, probe, name, key):
        self.probe, self.name, self.key, self.calls = probe, name, key, 0
        self.folder = probe.folder / key
        self.folder.mkdir()

    def check(self, what, call):
        """Prints the line. Returns what `call` returns, or None when it failed."""
        began = time.monotonic()
        try:
            value = call()
        except Exception as error:
            self.probe.line(False, "%s: %s" % (self.name, what), told(error), time.monotonic() - began)
            self.failed = True
            return None
        self.failed = False
        self.probe.line(True, "%s: %s" % (self.name, what), took=time.monotonic() - began)
        return value

    def need(self, what, call):
        value = self.check(what, call)
        if self.failed:
            raise Stop()
        return value

    def checkout(self, name):
        """A Git checkout that is set up for the tickets of this part. Nothing here needs its remote."""
        root = self.folder / name
        subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
        (root / ".claude").mkdir()
        (root / ".claude/notion-dev.config.json").write_text(json.dumps({
            "project": {"key": self.key, "name": "shop"}, "git": {"baseBranch": "main"},
            "tickets": {"repo": self.probe.repo, "owner": self.probe.login, "delivers": True}}), encoding="utf-8")
        return root

    def store(self, name):
        root = self.checkout(name)
        return Store(root, Counted(self.probe.repo, root))

    def change(self, store, what, call, need=False, listed=True, **wanted):
        """A change whose reply has `wanted` in its first row, and which the next list repeats, if it is to be
        `listed`: that takes seconds, and once for a kind of change is enough. Returns that row."""
        def effect():
            done = call()
            fits(done.tickets[0], wanted)
            return done.tickets
        rows = (self.need if need else self.check)(what, effect)
        if rows and listed:
            self.lasting(what, rows, lambda: store.load()["tickets"])
        return rows[0] if rows else None

    def lasting(self, what, rows, listed):
        """All of each row but its times: cs offers Undo while a ticket is as the reply showed it. A line of its own: the change
        itself can be right when this is not."""
        def same():
            there = {row["number"]: row for row in listed()}
            for row in rows:
                expect(row["number"] in there, "the next list does not show %s" % row["key"])
                fits(there[row["number"]], {name: value for name, value in row.items() if name not in TIMES})
        self.check(what + ": the next list is equal to the reply", same)

    def made(self, store, title, **more):
        """The key of a new ticket, or epic."""
        kind, listed = more.pop("type", "feature"), more.pop("listed", True)
        row = self.change(store, "create " + title, lambda: store.create(title, kind, more.pop("body", BODY % title), **more), need=True, listed=listed)
        return row["key"]

    def tickets(self, root, *args, stdin=""):
        """bin/tickets as Claude runs it: a line for bash. Returns its JSON."""
        self.calls += 1
        script = self.folder / ("call-%d.sh" % self.calls)
        line = " ".join(map(shlex.quote, ("bash", (PLUGIN / "bin/tickets").as_posix()) + args))
        script.write_bytes(("exec %s\n" % line).encode("utf-8"))
        done = child([bash_exe(), script.as_posix()], stdin, str(root))
        expect(done.returncode == 0, "exit code %d: %s %s" % (done.returncode, done.stdout, done.stderr))
        return json.loads(done.stdout)

    def rpc(self, root, op, **args):
        answered = self.tickets(root, "rpc", stdin=json.dumps({"version": 1, "op": op, "args": args}, ensure_ascii=False))
        expect(answered["ok"], answered["message"])
        return answered


def fits(row, wanted):
    wrong = ["%s is %r, not %r" % (name, row[name], value) for name, value in wanted.items() if row[name] != value]
    expect(not wrong, "; ".join(wrong))


def row_of(store, key):
    return next(row for row in store.load()["tickets"] if row["key"] == key)


# ---- the parts ----

def words(part):
    """bin/tickets and rpc with text that shells and code pages spoil."""
    root = part.checkout("shop")
    hebrew, shell = "חיפוש בחנות", "/cart $(id) `id` \"two\" 'one' & | ; > < * ~ %PATH% $HOME \\ !x"
    body = BODY % (hebrew + " " + shell)

    def create(title, kind, *more):
        answered = part.tickets(root, "create", "--title", title, "--type", kind, "--body-file", "-", "--json", *more, stdin=body)
        row = answered["tickets"][0]
        fits(row, {"title": title, "accepted": "yes"})
        fits(next(one for one in listed() if one["number"] == row["number"]), {"title": title})
        return row
    listed = lambda: part.rpc(root, "list")["board"]["tickets"]
    epic = part.need("bin/tickets creates an epic with a Hebrew title", lambda: create(hebrew, "epic"))["key"]
    once = uuid.uuid4().hex
    row = part.need("bin/tickets creates a title with shell characters", lambda: create(shell, "feature", "--epic", epic, "--once", once))
    key = row["key"]
    part.lasting("bin/tickets create", [row], listed)

    def again():
        expect(create(shell, "feature", "--epic", epic, "--once", once)["key"] == key, "the same --once made another ticket")
        mine = [row["key"] for row in listed() if row["title"] == shell]
        expect(mine == [key], "the tickets with this title: %s" % mine)
    part.check("the same --once makes no second ticket", again)

    def text():
        shown = part.tickets(root, "show", key, "--json")["text"]
        expect(shown["body"].strip() == body.strip(), "the text came back as %r" % shown["body"])
    part.check("the text from stdin comes back unchanged", text)

    def change():
        answered = part.rpc(root, "hold", key=key, reason="מחכה לדנה $(id)")
        fits(answered["tickets"][0], {"stage": "on-hold", "hold": "מחכה לדנה $(id)"})
        return answered

    def back():
        undo = held["undo"]
        fits(part.rpc(root, undo["op"], **undo["args"])["tickets"][0], {"stage": "can-start", "accepted": "yes"})
    held = part.check("rpc holds a ticket", change)
    if held:
        part.lasting("rpc holds a ticket", held["tickets"], listed)
        part.check("rpc takes the hold back with the undo of the reply", back)
    part.check("rpc answers a request it cannot read", lambda: expect(
        not part.tickets(root, "rpc", stdin="{")["ok"], "it says ok"))


def order(part):
    """An epic, its order, and what waits."""
    store = part.store("shop")
    epic = part.made(store, "Search", type="epic", body="## Goal\n\nFind things.\n")
    once = uuid.uuid4().hex
    one = part.made(store, "One", epic=epic, once=once)

    def again():
        before = store.github.writes
        done = store.create("One", "feature", BODY % "One", epic=epic, once=once)
        expect(done.tickets[0]["key"] == one, "it made %s" % done.tickets[0]["key"])
        expect(store.github.writes == before, "it wrote to GitHub again")
    part.check("create again with the same `once` writes nothing", again)
    two = part.made(store, "Two", epic=epic, waits_for=[one], listed=False)

    def placed():
        board = store.load()
        expect(board["epics"][0]["order"] == [one, two], "the order is %s" % board["epics"][0]["order"])
        row = next(row for row in board["tickets"] if row["key"] == two)
        fits(row, {"epic": epic, "stage": "blocked"})
        expect([(b["key"], b["open"]) for b in row["waits_for"]] == [(one, True)], "it waits for %s" % row["waits_for"])
    part.check("the epic has both in order, and the second waits for the first", placed)

    def ordered():
        store.order(two, before=one)
        found = store.load()["epics"][0]["order"]
        expect(found == [two, one], "the order is %s" % found)
    part.check("order puts the second before the first", ordered)
    part.check("a circle of waiting tickets is refused", lambda: refused(lambda: store.block(one, [two]), "already waits for"))
    part.change(store, "unblock", lambda: store.unblock(two, [one]), stage="can-start")
    part.change(store, "waits for", lambda: store.block(two, [one]), stage="blocked")


def accepting(part):
    """What is held, and which text was accepted."""
    store = part.store("shop")
    one = part.made(store, "Basket")
    part.change(store, "hold", lambda: store.hold(one, "waits for Dana"), stage="on-hold", hold="waits for Dana", accepted="yes")
    part.change(store, "resume", lambda: store.resume(one), stage="can-start", accepted="yes")
    row = part.change(store, "back to To decide", lambda: store.move(one, "to-decide"), need=True, stage="to-decide", accepted="no")

    def newer():
        store.github.rest("PATCH", "issues/%d" % row["number"], {"body": BODY % "everything else"})
        error = refused(lambda: store.accept(one, seen=row["text_sha"]), "changed since you saw it")
        expect("everything else" in error.text["body"], "the refusal does not show the newer text")
        fits(row_of(store, one), {"accepted": "no", "stage": "to-decide"})
    part.check("accept with `seen` refuses a newer text and shows it", newer)
    part.change(store, "accept the text that was seen", lambda: store.accept(one, seen=row_of(store, one)["text_sha"]),
                accepted="yes", stage="can-start")


def claims(part):
    """One ticket, two checkouts."""
    places = [part.store("one"), part.store("two")]
    key = part.made(places[0], "Cart", listed=False)
    together, outcome = threading.Barrier(2), [None, None]

    def claim(index):
        together.wait(60)
        try:
            outcome[index] = places[index].claim(key, "run-%d" % index)
        except Exception as error:
            outcome[index] = error

    def race():
        runners = [threading.Thread(target=claim, args=(index,), daemon=True) for index in (0, 1)]
        for runner in runners:
            runner.start()
        for runner in runners:
            runner.join(150)
        won = [index for index in (0, 1) if getattr(outcome[index], "ok", False)]
        expect(len(won) == 1, "%d won: %s" % (len(won), outcome))
        lost = outcome[1 - won[0]]
        expect(isinstance(lost, Refused) and "in progress on" in str(lost), "the other one got %r" % (lost,))
        rows = [row_of(place, key) for place in places]
        expect([row["stage"] for row in rows] == ["in-progress"] * 2, "the stages are %s" % [row["stage"] for row in rows])
        expect([row["claim"]["mine"] for row in rows] == [won[0] == 0, won[0] == 1], "the list names another owner")
        return won[0]
    won = part.need("claimed from two places at once, exactly one wins", race)
    first, second = places[won], places[1 - won]
    part.change(second, "the other one takes over", lambda: second.claim(key, "run-3", take_over=True), need=True, stage="in-progress")
    part.check("the first one sees that", lambda: expect(not row_of(first, key)["claim"]["mine"], "it still has the claim"))

    def kept():
        first.release(key)
        row = row_of(second, key)
        expect(row["claim"] and row["claim"]["mine"] and row["stage"] == "in-progress", "the claim is gone")
    part.check("the first one cannot release it any more", kept)
    part.change(second, "merged, and the claim is given up", lambda: second.move(key, "merged"), stage="merged", claim=None)


def deliveries(part):
    """From merged to delivered and back, and the end of an epic."""
    store = part.store("shop")
    epic = part.made(store, "Checkout", type="epic", body="## Goal\n\nPay.\n", listed=False)
    one, two = part.made(store, "Total", epic=epic, listed=False), part.made(store, "Receipt", epic=epic, listed=False)
    part.change(store, "merged", lambda: store.move(one, "merged"), stage="merged")

    def none():
        refused(lambda: store.deliver([one, two], "1.4"), "Nothing was marked as delivered")
        fits(row_of(store, one), {"stage": "merged", "release": ""})
    part.check("deliver refuses all when one is not merged", none)
    part.change(store, "the second one merged", lambda: store.move(two, "merged"), listed=False, stage="merged")

    def both():
        done = store.deliver([one, two], "1.4", "to Dana")
        found = {row["key"]: (row["stage"], row["release"]) for row in store.load()["tickets"]}
        expect(found[one] == found[two] == ("delivered", "1.4"), "they are %s and %s" % (found[one], found[two]))
        return done.tickets
    rows = part.check("deliver marks both", both)
    if rows:
        part.lasting("deliver", rows, lambda: store.load()["tickets"])
    part.change(store, "reopen", lambda: store.move(two, "ready"), stage="can-start", release="", accepted="yes")
    part.check("close-epic refuses while a ticket is open", lambda: refused(lambda: store.close_epic(epic), "still has open tickets"))

    def closed():
        done = store.close_epic(epic, "drop")
        found = {row["key"]: row["stage"] for row in store.load()["tickets"]}
        expect((found[epic], found[one], found[two]) == ("done", "delivered", "dropped"), "the stages are %s" % found)
        return done.tickets
    rows = part.check("close-epic drops the open one and keeps the delivered one", closed)
    if rows:
        part.lasting("close-epic", rows, lambda: store.load()["tickets"])


def moved(part):
    """An epic and its three tickets from a faked Notion, stopped and resumed."""
    root, scripts, keys = part.checkout("shop"), str(PLUGIN / "scripts"), ["SHOP-1", "SHOP-10", "SHOP-3", "SHOP-7"]
    fakes.Base.configure(SimpleNamespace(root=root))        # the settings from before the move
    brief = root / "knowledge/epic/SHOP-10-checkout.md"
    brief.parent.mkdir(parents=True)
    brief.write_bytes(fakes.BRIEF.encode("utf-8"))
    notion = fakes.FakeNotion()
    notion.keep(10, 1, 3, 7)
    client = lambda: move.Notion(fakes.TOKEN, notion)
    move.say = lambda text: None
    move.token_path = lambda: part.folder / "no.token"      # never the real one
    place = {"repo": part.probe.repo, "owner": part.probe.login, "delivers": True}

    def there():
        nodes, tickets = Store(root, Counted(part.probe.repo, root), tickets=place).everything()
        return sorted(t["key"] for t in tickets if t["key"]), {t["key"]: t for t in tickets if t["key"]}

    def running():
        return [ref["ref"] for ref in Counted(part.probe.repo, root).rest("GET", "git/matching-refs/notion-dev/import")]

    def preview():
        Counted(part.probe.repo, root).rest("POST", "issues", {"title": "An idea of Dana", "body": "No ticket."})
        move.preview(root, repo=part.probe.repo, delivers=True, notion=client())
        draft = json.loads((root / ".claude/notion-dev/import-draft.json").read_text(encoding="utf-8"))
        expect(not draft["stops"], "to be settled first: %s" % draft["stops"])
        expect(sorted(draft["items"]) == keys, "it has %s" % sorted(draft["items"]))
        expect(there()[0] == [], "the preview made issues")
    part.need("the preview reads Notion beside an issue that is no ticket, and makes nothing", preview)
    run = lambda *command: child([sys.executable, *command])

    def stopped():
        done = run("-c", STOPPED, scripts, str(root))
        expect(done.returncode == 9, "exit code %d: %s%s" % (done.returncode, done.stdout, done.stderr))
        expect(len(there()[0]) <= 2, "GitHub has %s already" % there()[0])
        expect(running() == ["refs/notion-dev/import"], "the run has no mark on GitHub: %s" % running())
        return done.stdout.strip()
    lost = part.need("the import is stopped after its second issue", stopped)
    resume = lambda: run(str(PLUGIN / "scripts/import_notion.py"), "run", "--root", str(root))

    def resumed():
        done = resume()
        if done.returncode:
            of = Counted(part.probe.repo, root).rest("GET", "import/issues/" + lost)
            raise Wrong("exit code %d: %s%s GitHub says of the import whose answer was lost: %s %s" % (
                done.returncode, done.stdout, done.stderr, of["status"], of.get("errors", "")))
        expect(there()[0] == keys, "GitHub has %s" % there()[0])
        expect(running() == [], "its mark is still on GitHub")
    part.need("the import is resumed, and nothing is there twice", resumed)

    def verified():
        lines, equal = move.Move(root).verify(client())
        expect(equal, " ".join(lines))
        found = {key: (t["stage"], t["epic"]) for key, t in there()[1].items()}
        wanted = {"SHOP-1": ("merged", "SHOP-10"), "SHOP-3": ("on-hold", "SHOP-10"), "SHOP-7": ("blocked", "SHOP-10"), "SHOP-10": ("open", "")}
        expect(found == wanted, "GitHub has %s" % found)
    part.check("verify finds GitHub equal to Notion", verified)

    def same():
        done = resume()
        expect(done.returncode == 0 and "there already" in done.stdout, done.stdout + done.stderr)
        expect(there()[0] == keys, "GitHub has %s" % there()[0])
    part.check("the import once more changes nothing", same)


PARTS = ((words, "bin/tickets", "PROBA"), (order, "epic", "PROBB"), (accepting, "accept", "PROBE"), (claims, "claim", "PROBC"), (deliveries, "deliver", "PROBD"),
         (moved, "import", "SHOP"))


def run_part(probe, work, name, key):
    try:
        work(Part(probe, name, key))
    except Stop:
        probe.line(False, name + ": the rest of this part", "it did not run, because it needs the check above")
    except Exception as error:
        probe.line(False, name + ": the rest of this part", told(error))


def run_all(probe):
    """In threads that do not keep the process alive, so that a signal reaches the deletion at once."""
    runners = [threading.Thread(target=run_part, args=(probe,) + part, name=part[1], daemon=True) for part in PARTS]
    for runner in runners:
        runner.start()
    end = time.monotonic() + LIMIT
    for runner in runners:
        while runner.is_alive() and time.monotonic() < end:
            runner.join(0.5)        # a join without an end cannot be interrupted on Windows
        if runner.is_alive():
            probe.line(False, runner.name + ": the rest of this part", "it was not over after %d minutes" % (LIMIT / 60))


def sweep(folder):
    def writable(function, path, _):        # Git's files are read-only, which stops Windows
        try:
            os.chmod(path, stat.S_IWRITE)
            function(path)
        except OSError:
            pass
    shutil.rmtree(str(folder), onerror=writable)


SIGNALS = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK") if hasattr(signal, name)]


def deaf():
    for number in SIGNALS:
        signal.signal(number, signal.SIG_IGN)


def interrupted(number, frame):
    deaf()          # the first one ends the run, and no other one may end the deletion
    raise KeyboardInterrupt(signal.Signals(number).name)


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--leave", action="store_true", help="do not delete the repository; print the command that does")
    leave = parser.parse_args().leave
    user = gh("api", "-i", "user")
    if user.returncode:
        put("`gh` cannot be used: " + user.stderr.strip())
        return 2
    head, _, text = user.stdout.replace("\r\n", "\n").partition("\n\n")
    scopes = re.search(r"(?im)^x-oauth-scopes:(.*)$", head)
    if scopes and scopes.group(1).strip() and "delete_repo" not in scopes.group(1) and not leave:
        put("`gh` may not delete a repository here, so none was created: run `gh auth refresh -s delete_repo` first, or "
            "say --leave and remove the repository yourself afterwards.")
        return 2

    folder, began, why = Path(tempfile.mkdtemp(prefix="live-tickets-")).resolve(), time.monotonic(), ""
    probe = Probe(json.loads(text)["login"], folder)
    for number in SIGNALS:
        signal.signal(number, interrupted)
    try:
        probe.create()
        run_all(probe)
    except KeyboardInterrupt as error:
        why = "stopped by %s" % error
    except Exception as error:
        why = told(error)
    finally:
        try:
            deaf()
        except KeyboardInterrupt as error:
            why = "stopped by %s" % error
        stopping.set()
        for process in list(children):
            process.kill()
        try:
            right, said = probe.end(leave)
        finally:
            sweep(folder)
    # Only now: a print can wait for ever for a reader that does not read.
    good, bad = probe.good, probe.bad + bool(why) + (not right)
    if why:
        put("FAILED the check: " + probe.plain(why))
    if said:
        put(said)
    put("%d ok, %d failed, %.0f s" % (good, bad, time.monotonic() - began))
    return 1 if bad else 0


if __name__ == "__main__":
    os._exit(main())      # a part that hangs does not hold the process
