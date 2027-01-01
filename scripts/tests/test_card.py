"""The project card provider (`card.py`): sections, sources, git and the JSON v1 shape.

Fixture repositories are built in a temp dir; sources are tiny shell commands. `InflightItemTests`
covers `inflight()` itself: what is in flight, and the command that resumes it.
"""
from datetime import datetime, timedelta, timezone
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "plugins/notion-dev/scripts"
FIXTURE = ROOT / "scripts/fixtures/card/basic.json"
sys.path.insert(0, str(SCRIPTS))
import card
import setup_project
import ticket_model
from runtime import SCHEMA

SINCE = "2026-01-01T00:00:00Z"
ORDER = ["In flight", "Waiting", "Look at", "Epics", "In progress", "To decide", "Start next", "Cannot start",
         "Done since", "Sources"]
NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
BRIEF = """---
type: Epic
---
# [STO-60] Wallet Indexing

## Why
x

## Open threads
- **Scope** pending
  owner.

## Decisions & constraints
- none
"""


def issue(number, title, body="Sell.", labels=(), accept=True, parent=None, blocked_by=(), **more):
    """An issue as GitHub gives it to `ticket_model.parse`."""
    comments = [] if not accept else [{
        "databaseId": 1, "author": {"login": "dana"}, "editor": None, "createdAt": "2026-12-01T00:00:00Z",
        "updatedAt": "2026-12-01T00:00:00Z", "lastEditedAt": None,
        "body": ticket_model.marker("accept", ticket_model.fingerprint(title, body))}]
    return dict({"number": number, "databaseId": number, "title": title, "body": body, "state": "OPEN", "stateReason": None,
                 "url": "https://github.com/dana/demo/issues/%d" % number, "author": {"login": "dana"},
                 "createdAt": "2026-12-01T00:00:00Z", "updatedAt": "2026-12-01T00:00:00Z", "closedAt": None,
                 "labels": {"nodes": [{"name": name} for name in labels]}, "milestone": None,
                 "parent": {"number": parent} if parent else None, "subIssues": {"nodes": []},
                 "blockedBy": {"nodes": [{"number": n, "title": title, "state": "OPEN", "stateReason": None}
                                         for n, title in blocked_by]},
                 "comments": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": comments}}, **more)


def closed(number, title, at="2026-12-01T00:00:00Z", reason="COMPLETED", **more):
    return issue(number, title, state="CLOSED", stateReason=reason, closedAt=at, **more)


def run(*args, cwd):
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, encoding="utf-8")


def iso(minutes_ago=0):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


class Repo(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        parent = Path(self.temp.name)
        self.bare = parent / "origin.git"
        run("init", "--bare", "-q", str(self.bare), cwd=parent)
        run("init", "-q", "-b", "main", str(parent / "repo"), cwd=parent)
        self.root = (parent / "repo").resolve()
        for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
            run("config", key, value, cwd=self.root)
        run("remote", "add", "origin", str(self.bare), cwd=self.root)
        self.config()
        self.commit("init")
        run("push", "-q", "-u", "origin", "main", cwd=self.root)

    def tearDown(self):
        self.temp.cleanup()

    def config(self, **extra):
        body = dict({"project": {"name": "Demo", "key": "STO"}, "git": {"baseBranch": "main"},
                     "tickets": {"repo": "dana/demo", "owner": "dana", "delivers": True}}, **extra)
        write(self.root / ".claude/notion-dev.config.json", json.dumps(body))

    def commit(self, message):
        run("add", "-A", cwd=self.root)
        run("commit", "-q", "--allow-empty", "-m", message, cwd=self.root)

    def marker(self, name, **body):
        write(self.root / ".claude/notion-dev/runs" / (name + ".json"), json.dumps(body))

    def tickets_file(self, *issues, synced=None, claims=None):
        """The list the `tickets` command would have saved for these issues."""
        for node in issues:
            for other in issues:
                if (other["parent"] or {}).get("number") == node["number"]:
                    node["subIssues"]["nodes"].append({"number": other["number"]})
        now = datetime.now(timezone.utc)
        tickets = ticket_model.parse(issues, claims or {}, {"repo": "dana/demo", "owner": "dana", "delivers": True, "key": "STO"},
                                     {"machine": "desk", "checkout": "here"}, now)
        body = dict(ticket_model.board(tickets, {}, now), repo="dana/demo", owner="dana", delivers=True, began="", change=False)
        write(self.root / ".claude/notion-dev/tickets.json", json.dumps(dict(body, synced=synced or body["synced"])))

    def cli(self, since=SINCE):
        done = subprocess.run([sys.executable, str(SCRIPTS / "card.py"), "--root", str(self.root), "--since", since],
                              capture_output=True, cwd=self.temp.name)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn(b"\r\n", done.stdout)
        body = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual(card.validate(body), [])
        return body

    def section(self, body, title):
        found = [s for s in body["sections"] if s["title"] == title]
        return found[0] if found else None

    def texts(self, body, title):
        return [line["text"] for line in (self.section(body, title) or {"lines": []})["lines"]]


class ShapeTests(Repo):
    def test_header_and_action(self):
        body = self.cli()
        self.assertEqual((body["version"], body["project"], body["since"]), (1, "Demo", SINCE))
        self.assertEqual(body["actions"], [{"label": "Talk it through", "prompt": "/notion-dev:status"}])

    def test_sections_appear_in_order_and_empty_ones_are_omitted(self):
        self.assertEqual([s["title"] for s in self.cli()["sections"]], ["Done since"])
        state = self.root / ".claude/notion-dev/coordinator/x.json"
        write(state, json.dumps({"status": "stopped", "cause": "approval needed: merge it (protected)",
                                 "launches": []}))
        self.marker("coordinator-STO-67", state="stopped", state_path=str(state), heartbeat=iso(5))
        self.tickets_file(issue(1, "[STO-1] Epic", labels=["epic"]), issue(2, "[STO-2] Going", labels=["in progress"]),
                          issue(3, "Typed", accept=False), issue(4, "[STO-4] Next"), issue(5, "[STO-5] Held", labels=["on hold"]))
        self.config(sources=[{"name": "mail", "read": "echo hi"}])
        self.assertEqual([s["title"] for s in self.cli()["sections"]], ORDER)

    def test_a_since_that_is_no_time_is_refused(self):
        done = subprocess.run([sys.executable, str(SCRIPTS / "card.py"), "--root", str(self.root),
                               "--since", "yesterdayish"], capture_output=True)
        self.assertEqual((done.returncode, done.stdout), (2, b""))

    def test_validate_rejects_what_the_schema_rejects(self):
        good = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(card.validate(good), [])
        for spoil in (lambda c: c.update(version=2), lambda c: c.pop("since"), lambda c: c.update(extra=1),
                      lambda c: c["sections"][0].pop("title"), lambda c: c["sections"][0].update(lines=[]),
                      lambda c: c["sections"][0]["lines"][0].update(tag="info"),
                      lambda c: c["sections"][0]["lines"][0].pop("text"),
                      lambda c: c["sections"][0]["lines"][0].update(ref=1),
                      lambda c: c["actions"][0].pop("prompt")):
            bad = copy.deepcopy(good)
            spoil(bad)
            self.assertTrue(card.validate(bad), bad)
        self.assertTrue(card.validate([]))


class ConfigTests(Repo):
    def test_a_config_that_is_not_an_object_is_empty(self):
        for text in ("[1]", '"x"', "5", "null"):
            write(self.root / ".claude/notion-dev.config.json", text)
            self.assertEqual(card.config(self.root), {}, text)


class PublishTests(Repo):
    """`card.py publish`: the pointer file `cs` reads to find this provider."""

    def pointer(self):
        return self.root / ".claude/notion-dev/card-provider.json"

    def publish(self):
        done = subprocess.run([sys.executable, str(SCRIPTS / "card.py"), "publish", "--root", str(self.root)],
                              capture_output=True, cwd=self.temp.name)
        self.assertEqual((done.returncode, done.stdout), (0, b""), done.stderr)

    def read(self):
        raw = self.pointer().read_bytes()
        self.assertNotIn(b"\r\n", raw)
        return json.loads(raw.decode("utf-8"))

    def test_writes_the_argv_with_forward_slashes_into_a_self_ignored_directory(self):
        self.publish()
        body = self.read()
        self.assertEqual(body["version"], 1)
        self.assertEqual(body["argv"], ["python3", (SCRIPTS / "card.py").as_posix()])
        self.assertNotIn("\\", "".join(body["argv"]))
        self.assertIsNotNone(card.parse_iso(body["written"]))
        self.assertEqual((self.pointer().parent / ".gitignore").read_text(encoding="utf-8"), "*\n")
        # cs appends its two flags to argv and runs it without a shell.
        done = subprocess.run([sys.executable, *body["argv"][1:], "--since", SINCE, "--root", str(self.root)],
                              capture_output=True, cwd=self.temp.name)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(card.validate(json.loads(done.stdout.decode("utf-8"))), [])

    def test_the_configured_python_splits_into_words(self):
        self.config(knowledge={"python": "py -3"})
        self.publish()
        self.assertEqual(self.read()["argv"][:-1], ["py", "-3"])

    def test_a_python_path_with_a_space_stays_one_word(self):
        python = Path(self.temp.name) / "Program Files" / "python.exe"
        write(python, "")
        self.config(knowledge={"python": str(python)})
        self.publish()
        self.assertEqual(self.read()["argv"][:-1], [python.as_posix()])

    def test_a_stale_plugin_path_is_rewritten(self):
        write(self.pointer(), json.dumps({"version": 1, "argv": ["python3", "/old/plugin/scripts/card.py"],
                                          "written": "2026-01-01T00:00:00Z"}))
        self.publish()
        self.assertEqual(self.read()["argv"][1], (SCRIPTS / "card.py").as_posix())
        self.assertNotEqual(self.read()["written"], "2026-01-01T00:00:00Z")

    def test_a_damaged_pointer_is_rewritten(self):
        write(self.pointer(), "{not json")
        self.publish()
        self.assertEqual(self.read()["version"], 1)

    def test_an_unchanged_argv_leaves_the_file_alone(self):
        self.publish()
        body = dict(self.read(), written="2026-01-01T00:00:00Z")
        write(self.pointer(), json.dumps(body))
        os.utime(str(self.pointer()), (1, 1))
        before = self.pointer().read_bytes()
        self.publish()
        self.assertEqual(self.pointer().read_bytes(), before)
        self.assertEqual(self.pointer().stat().st_mtime, 1)

    def test_the_tickets_command_is_named_only_when_the_tickets_are_on_github(self):
        self.config(tickets=None)
        self.publish()
        self.assertNotIn("tickets", self.read())
        python = Path(self.temp.name) / "Program Files" / "python.exe"
        write(python, "")
        self.config(knowledge={"python": str(python)}, tickets={"repo": "dana/demo", "owner": "dana"})
        self.publish()
        self.assertEqual(self.read()["tickets"], [python.as_posix(), (SCRIPTS / "tickets.py").as_posix(), "rpc"])
        self.config(knowledge={"python": str(python)}, tickets=None)      # only `tickets` goes
        self.publish()
        self.assertNotIn("tickets", self.read())

    def test_a_repo_without_a_config_gets_nothing(self):
        (self.root / ".claude/notion-dev.config.json").unlink()
        self.publish()
        self.assertFalse((self.root / ".claude/notion-dev").exists())


class SessionStartTests(Repo):
    """The SessionStart hook is what publishes; it never fails or speaks on publish's account."""
    HOOK = ROOT / "plugins/notion-dev/hooks/session-env.sh"

    def hook(self, script):
        env = dict(os.environ, CLAUDE_ENV_FILE=(Path(self.temp.name) / "env").as_posix(),
                   CLAUDE_PROJECT_DIR=self.root.as_posix())
        return subprocess.run([shutil.which("bash") or "bash", script.as_posix()],
                              input=b'{"session_id":"abc-123"}', capture_output=True, env=env, cwd=self.temp.name)

    def test_the_hook_publishes_the_pointer_silently(self):
        done = self.hook(self.HOOK)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        pointer = self.root / ".claude/notion-dev/card-provider.json"
        self.assertEqual(json.loads(pointer.read_text(encoding="utf-8"))["argv"][1], (SCRIPTS / "card.py").as_posix())

    def test_a_failing_publish_neither_fails_nor_speaks(self):
        plugin = Path(self.temp.name) / "plugin"
        write(plugin / "hooks/session-env.sh", self.HOOK.read_text(encoding="utf-8"))
        write(plugin / "scripts/card.py", "import sys\nprint('noise')\nsys.exit('boom')\n")
        done = self.hook(plugin / "hooks/session-env.sh")
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        self.assertIn("NOTION_DEV_PRIMARY_ROOT", (Path(self.temp.name) / "env").read_text(encoding="utf-8"))


class InflightTests(Repo):
    def test_in_flight_lines_carry_the_resume_command_and_stale_ones_say_so(self):
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(5))
        self.marker("STO-43", state="stopped", phase="implementation", heartbeat=iso(60 * 24 * 9))
        lines = self.section(self.cli(), "In flight")["lines"]
        self.assertEqual([(l["ref"], l["tag"]) for l in lines], [("STO-42", "fact"), ("STO-43", "stale")])
        self.assertIn("/notion-dev:work STO-42", lines[0]["text"])

    def test_waiting_only_for_an_epic_run_stopped_on_an_approval_or_question(self):
        state = self.root / ".claude/notion-dev/coordinator/x.json"
        self.marker("coordinator-STO-67", state="stopped", state_path=str(state), heartbeat=iso(5))
        for cause, waits in (("owner question: which db?", True), ("approval needed: go (x)", True),
                             ("blocked: provider outage", False), (None, False)):
            write(state, json.dumps({"status": "stopped", "cause": cause, "launches": []}))
            got = self.texts(self.cli(), "Waiting")
            self.assertEqual(bool(got), waits, cause)
            if waits:
                self.assertIn(cause, got[0])


class InflightItemTests(Repo):
    """`card.inflight`: offline, read-only, each item with the command that resumes it."""

    def worktree(self, ticket, slug="thing"):
        path = self.root.parent / (self.root.name + "-worktrees") / ("repo-" + ticket)
        run("worktree", "add", "-q", "-b", "ticket/" + ticket + "-" + slug, str(path), cwd=self.root)
        return path

    def items(self, root=None):
        return card.inflight(root or self.root)["items"]

    def only(self):
        items = self.items()
        self.assertEqual(len(items), 1, items)
        return items[0]

    def test_stopped_ticket_resumes(self):
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(30 * 60))
        item = self.only()
        self.assertEqual((item["kind"], item["resume"]), ("ticket-run", "/notion-dev:work STO-42"))

    def test_live_running_ticket_has_no_command(self):
        self.marker("STO-42", state="running", phase="implementation", heartbeat=iso(6))
        item = self.only()
        self.assertIsNone(item["resume"])
        self.assertIn("another session", item["note"])

    def test_stale_running_ticket_resumes(self):
        self.marker("STO-42", state="running", phase="implementation", heartbeat=iso(3 * 60))
        self.assertEqual(self.only()["resume"], "/notion-dev:work STO-42")

    def test_every_phase_resumes_with_the_same_command(self):
        for phase in ("build", "review", "record"):       # `work` finds the pull request itself
            self.marker("STO-42", state="stopped", phase=phase, heartbeat=iso(5 * 60), branch="ticket/STO-42-x")
            self.assertEqual(self.only()["resume"], "/notion-dev:work STO-42")

    def test_ticket_launched_by_epic_run_folds_under_it(self):
        state = self.root / ".claude/notion-dev/coordinator/STO-67-x.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"epic": "STO-67", "status": "running",
                                     "launches": [{"ticket": "STO-42"}]}), encoding="utf-8")
        self.marker("coordinator-STO-67", run="coordinator-STO-67", state="running", heartbeat=iso(5 * 60),
                    claude_session="abc", state_path=str(state))
        runtime = self.root / ".claude/notion-dev/runtime/STO-42/state.json"
        begun = lambda schema: write(runtime, json.dumps({"schema": schema, "events": [{"wall": 1767000000.0}]}))
        begun(SCHEMA)
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(5 * 60), flow="lean", runtime_state=str(runtime))
        item = self.only()
        self.assertEqual((item["kind"], item["resume"]), ("epic-run", "/notion-dev:work STO-67 --all"))
        self.assertEqual(item["tickets"], ["STO-42"])
        begun(5)                        # of notion-dev 4: the epic run cannot go on with it, so it needs its own line
        self.assertEqual([(i["kind"], i.get("ticket")) for i in self.items()], [("epic-run", None), ("ticket-run", "STO-42")])
        self.worktree("STO-42")
        self.marker("STO-42", state="dismissed", merged=False, heartbeat=iso(5 * 60))
        self.assertEqual([(i["kind"], i.get("ticket")) for i in self.items()], [("epic-run", None), ("leftover-worktree", "STO-42")])

    def test_live_epic_run_names_its_session_without_promising_attach(self):
        self.marker("coordinator-STO-67", run="coordinator-STO-67", state="running", heartbeat=iso(6),
                    claude_session="abc12345")
        item = self.only()
        self.assertIsNone(item["resume"])
        self.assertIn("running in session abc12345", item["note"])
        self.assertIn("if it is a background session", item["note"])

    def test_a_mistyped_field_skips_only_that_marker(self):
        self.marker("coordinator-STO-67", state="complete", heartbeat=iso(5 * 60), state_path=5)
        self.marker("coordinator-STO-68", state="running", heartbeat=iso(5 * 60), state_path=str(self.root / "x.json"))
        (self.root / "x.json").write_text(json.dumps({"status": "running", "launches": 7}), encoding="utf-8")
        self.marker("STO-42", state="stopped", phase=["odd"], heartbeat=iso(5 * 60))
        kinds = sorted(i["kind"] + ":" + (i.get("epic") or i.get("ticket")) for i in self.items())
        self.assertIn("ticket-run:STO-42", kinds)

    def test_a_project_key_with_a_hyphen_lists_its_worktrees(self):
        (self.root / ".claude/notion-dev.config.json").write_text(json.dumps({"project": {"key": "BTC-GW"}}),
                                                                  encoding="utf-8")
        path = self.root.parent / "repo-worktrees" / "repo-BTC-GW-12"
        run("worktree", "add", "-q", "-b", "ticket/BTC-GW-12-thing", str(path), cwd=self.root)
        item = self.only()
        self.assertEqual((item["ticket"], item["resume"]), ("BTC-GW-12", "/notion-dev:work BTC-GW-12"))

    def test_finished_epic_run_is_not_in_flight(self):
        state = self.root / ".claude/notion-dev/coordinator/STO-67-x.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"epic": "STO-67", "status": "complete", "launches": []}), encoding="utf-8")
        self.marker("coordinator-STO-67", state="complete", heartbeat=iso(5 * 60), state_path=str(state))
        self.assertEqual(self.items(), [])

    def test_complete_marker_worktree_is_leftover(self):
        self.marker("STO-50", state="complete", phase="complete", heartbeat=iso(50 * 60))
        self.worktree("STO-50")
        result = card.inflight(self.root)
        item = result["items"][0]
        self.assertEqual((item["kind"], item["resume"]), ("leftover-worktree", None))
        self.assertIn("merged", item["note"])

    def test_the_worktree_of_a_run_that_was_dismissed_without_a_merge_is_no_cleanup(self):
        tree = self.root.parent / "repo-worktrees" / "way"
        run("worktree", "add", "-q", "-b", "ticket/STO-50-way", str(tree), cwd=self.root)
        write(tree / "new.txt", "work")
        held = "not merged: it may hold work. Remove the worktree, or run `dismiss-run --pr N` once its work is merged"
        for more, kind, note in (({"merged": False}, "worktree", held),
                                 ({"merged": True}, "leftover-worktree", "merged; worktree left behind"),
                                 ({}, "leftover-worktree", "merged; worktree left behind")):     # dismissed by an older version
            self.marker("STO-50", state="dismissed", heartbeat=iso(50 * 60), **more)
            item = self.only()
            self.assertEqual((item["kind"], item["resume"], item["note"]), (kind, None, note))
        self.marker("STO-50", state="dismissed", heartbeat=iso(50 * 60), merged=False)
        run("add", ".", cwd=tree)
        run("commit", "-qm", "work", cwd=tree)
        self.assertEqual(self.only()["note"], held)
        run("push", "-q", "origin", "HEAD:main", cwd=tree)
        run("fetch", "-q", "origin", cwd=self.root)
        item = self.only()              # clean, and all of it in the base
        self.assertEqual((item["kind"], item["resume"], item["note"]), ("leftover-worktree", None, "it holds no work; worktree left behind"))
        shutil.rmtree(tree)
        self.assertEqual(self.items(), [])

    def test_markerless_ticket_worktree_resumes(self):
        self.worktree("STO-50")
        item = self.only()
        self.assertEqual((item["kind"], item["resume"]), ("worktree", "/notion-dev:work STO-50"))

    def test_a_worktree_with_a_live_marker_is_listed_once(self):
        self.marker("STO-50", state="stopped", phase="implementation", heartbeat=iso(5 * 60))
        self.worktree("STO-50")
        self.assertEqual(self.only()["kind"], "ticket-run")

    def test_preflight_and_complete_markers_are_ignored(self):
        self.marker("preflight-s-1", state="running", phase="preflight", heartbeat=iso(0))
        self.marker("STO-41", state="complete", phase="complete", heartbeat=iso(5 * 60))
        self.assertEqual(self.items(), [])

    def test_unreadable_markers_are_skipped(self):
        runs = self.root / ".claude/notion-dev/runs"
        runs.mkdir(parents=True)
        (runs / "STO-1.json").write_text("{half", encoding="utf-8")
        (runs / "STO-2.json").write_text("[1, 2]", encoding="utf-8")
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat="not a time")
        self.assertEqual(self.only()["resume"], "/notion-dev:work STO-42")

    def test_no_runs_directory_is_empty(self):
        self.assertEqual(card.inflight(self.root), {"items": []})
        self.assertFalse((self.root / ".claude/notion-dev").exists(), "inflight must not create directories")

    def test_reads_the_primary_from_a_worktree(self):
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(5 * 60))
        inside = self.worktree("STO-42")
        self.assertEqual(card.inflight(card.main_root(inside))["items"][0]["ticket"], "STO-42")

    def test_worktree_paths_are_forward_slashed(self):
        self.worktree("STO-50", slug="odd-name")
        item = self.only()
        self.assertNotIn("\\", item["path"])
        self.assertNotIn("\n", item["label"])


class TicketTests(Repo):
    def groups(self):
        return {s["title"]: [l["text"] for l in s["lines"]] for s in card.ticket_sections(self.root, datetime.now(timezone.utc))}

    def test_every_open_ticket_is_once_in_the_group_and_order_of_the_board_with_its_reason(self):
        self.tickets_file(
            issue(1, "[STO-1] Shop", "## Goal\nSell.\n\nDone when:\n- [STO-2] resolved\n", ["epic"]),
            closed(2, "[STO-2] Cart", parent=1), issue(3, "[STO-3] Prices", parent=1),
            issue(4, "[STO-4] Sums", blocked_by=[(5, "[STO-5] Rounding")], parent=1),
            issue(5, "[STO-5] Rounding", labels=["in progress"]),
            issue(6, "[STO-6] Logo", "## On hold\nDana is away.\n", ["on hold"]),
            issue(7, "[STO-7] Fonts", "## Open questions\n- Which?\n"),
            issue(8, "[STO-8] Changed", body="More.", accept=False), issue(9, "Typed on GitHub", accept=False),
            issue(10, "[STO-10] Pinned", labels=["pinned"]), issue(11, "[STO-11] Twice"), issue(12, "[STO-11] Twice"),
            closed(13, "Old issue"),
            claims={"STO-5": {"machine": "laptop", "checkout": "there", "run": "r", "at": "2026-12-30T09:00:00Z"}})
        found = self.groups()
        look = found.pop("Look at")
        self.assertIn('Everything under "Done when" of STO-1 is done. Close it?', look)
        self.assertEqual(found, {
            "Epics": ["[STO-1] Shop \u2014 1 of 3 done; Sell."],
            "In progress": ["[STO-5] Rounding \u2014 in progress on laptop since 2026-12-30T09:00:00Z"],
            "To decide": ["[#9] Typed on GitHub \u2014 it has no number yet", "[STO-8] Changed \u2014 not accepted yet"],
            "Start next": ["[STO-10] Pinned \u2014 Pinned", "[STO-3] Prices \u2014 Next in STO-1, which has 2 tickets left"],
            "Cannot start": ["[STO-4] Sums \u2014 waits for STO-5; STO-5 is in progress on laptop since 2026-12-30T09:00:00Z",
                             "[STO-6] Logo \u2014 on hold: Dana is away.", "[STO-7] Fonts \u2014 it has 1 open question",
                             "[STO-11] Twice \u2014 2 issues have the number STO-11."]})

    def test_a_running_ticket_with_other_text_says_both(self):
        claims = {"STO-%d" % n: {"machine": "desk" if n < 3 else "laptop", "checkout": "here" if n < 3 else "there", "run": "r",
                                 "at": "2026-12-30T09:00:00Z"} for n in range(1, 5)}
        changed = lambda n: issue(n, "[STO-%d] T" % n, labels=["in progress"])
        nodes = [changed(1), issue(2, "[STO-2] T", labels=["in progress"], accept=False), changed(3),
                 issue(4, "[STO-4] T", labels=["in progress"], accept=False), changed(5), issue(6, "[STO-6] T", labels=["in progress"])]
        for node in (nodes[0], nodes[2], nodes[4]):
            node["body"] = "Sell more."
        self.tickets_file(*nodes, claims=claims)
        [group] = [s for s in card.ticket_sections(self.root, datetime.now(timezone.utc)) if s["title"] == "In progress"]
        there = "in progress on laptop since 2026-12-30T09:00:00Z"
        self.assertEqual([(l["text"].split(" \u2014 ")[1], l["tag"]) for l in group["lines"]], [
            ("its text changed since you accepted it; in progress on this machine", "warn"),
            ("not accepted yet; in progress on this machine", "warn"),
            ("its text changed since you accepted it; " + there, "warn"), ("not accepted yet; " + there, "warn"),
            ("its text changed since you accepted it; in progress, but no machine holds it", "warn"),
            ("in progress, but no machine holds it", "fact")])

    def test_a_claim_without_the_label_is_named(self):
        here = {"machine": "desk", "checkout": "here", "run": "r", "at": "2026-12-30T09:00:00Z"}
        self.tickets_file(issue(1, "[STO-1] Ready"), issue(2, "[STO-2] Held", labels=["on hold"]), issue(3, "[STO-3] Free"),
                          claims={"STO-1": here, "STO-2": here})
        found = self.groups()
        self.assertEqual(found["In progress"], ["[STO-1] Ready \u2014 in progress on this machine"])
        self.assertEqual(found["Cannot start"], ["[STO-2] Held \u2014 on hold; in progress on this machine"])
        self.assertEqual([l[:7] for l in found["Start next"]], ["[STO-3]"])

    def test_a_done_when_list_that_cannot_be_read_is_named(self):
        self.tickets_file(issue(1, "[STO-1] A", "## Goal\nSell.\n\nDone when:\n- STO-9 is done\n- [STO-3] resolved\n", ["epic"]),
                          issue(2, "[STO-2] B", "## Goal\nSell.\n\nDone when:\n", ["epic"]), closed(3, "[STO-3] C", parent=1))
        [group] = [s for s in card.ticket_sections(self.root, datetime.now(timezone.utc)) if s["title"] == "Epics"]
        self.assertEqual([(l["text"], l["tag"]) for l in group["lines"]], [
            ("[STO-1] A \u2014 1 of 1 done; Done when has lines that cannot be read: - STO-9 is done; Sell.", "warn"),
            ("[STO-2] B \u2014 0 of 0 done; Done when has no items; Sell.", "warn")])
        board = card.saved_board(self.root)
        self.assertEqual([e["goal_state"] for e in board["epics"]], ["invalid", "invalid"])
        self.assertIn("Done when has lines that cannot be read: - STO-9 is done", card.plan_of(board["epics"][0], board))

    def test_a_group_is_short(self):
        self.tickets_file(*[issue(n, "[STO-%d] T" % n) for n in range(1, 16)])
        lines = self.groups()["Start next"]
        self.assertEqual((len(lines), lines[-1]), (11, "+5 more"))

    def test_the_first_group_says_how_old_the_list_is(self):
        self.tickets_file(issue(1, "[STO-1] a", labels=["epic"]), issue(2, "[STO-2] b"), synced=iso(60 * 24 * 8))
        epics, ready = card.ticket_sections(self.root, datetime.now(timezone.utc))
        self.assertRegex(epics["note"], r"^tickets as of \d{4}-\d\d-\d\d \d\d:\d\d UTC, 8 days ago \(stale\)$")
        self.assertNotIn("note", ready)
        self.assertEqual({l["tag"] for l in epics["lines"] + ready["lines"]}, {"stale"})
        for synced, said in (("2026-12-31T11:59:50Z", "11:59 UTC, 1 minute ago"), ("2026-12-31T09:00:00Z", "09:00 UTC, 3 hours ago"),
                             ("2026-12-31T12:05:00Z", "12:05 UTC, 1 minute ago")):
            self.assertEqual(card.as_of(synced, NOW), "2026-12-31 " + said)
        self.assertEqual(card.as_of("", NOW), "an unknown time")

    def test_no_list_shows_no_group_and_a_corrupt_one_warns(self):
        self.assertEqual(self.groups(), {})
        write(self.root / ".claude/notion-dev/tickets.json", "{nope")
        self.assertEqual([l["tag"] for l in self.section(self.cli(), "Tickets")["lines"]], ["warn"])

    def test_the_list_of_another_repository_counts_as_none(self):
        self.tickets_file(issue(1, "[STO-1] a"))
        self.config(tickets={"repo": "dana/other", "owner": "dana"})
        self.assertEqual(self.groups(), {})

    def test_a_list_from_notion_counts_as_none(self):
        write(self.root / ".claude/notion-dev/tickets.json", json.dumps({
            "version": 1, "database": "d", "synced": iso(), "pending": {}, "epics": {},
            "tickets": {"STO-9": {"title": "nine", "status": "Done", "statusChanged": iso(1)}}}))
        self.assertNotIn("STO-9", json.dumps(self.cli()))

    def test_a_project_still_in_notion_gets_the_one_sentence(self):
        self.tickets_file(issue(1, "[STO-1] a"))
        self.config(tickets=None, ticketSystem={"kind": "notion"})
        self.assertEqual([s["title"] for s in self.cli()["sections"]], ["Tickets", "Done since"])
        self.assertEqual(self.section(self.cli(), "Tickets")["lines"], [{"text": setup_project.STILL_IN_NOTION, "tag": "warn"}])


class DoneSinceTests(Repo):
    def test_first_parent_commits_after_since_and_newly_resolved_tickets(self):
        run("checkout", "-q", "-b", "side", cwd=self.root)
        self.commit("side work")
        run("checkout", "-q", "main", cwd=self.root)
        run("merge", "-q", "--no-ff", "-m", "Merge side", "side", cwd=self.root)
        run("tag", "v1", cwd=self.root)
        run("push", "-q", "--tags", "origin", "main", cwd=self.root)
        self.tickets_file(closed(1, "[STO-1] new", iso(1)), closed(2, "[STO-2] old", "2025-01-01T00:00:00Z"),
                          issue(3, "[STO-3] open"), closed(4, "no ticket", iso(1)))
        section = self.section(self.cli(), "Done since")
        texts = [l["text"] for l in section["lines"]]
        self.assertIn("Merge side (tag v1)", texts[0])
        self.assertNotIn("side work", " ".join(texts))
        self.assertEqual(texts[-1], "[STO-1] new — merged")
        self.assertNotIn("old", " ".join(texts))
        self.assertNotIn("note", section)
        self.assertIsNone(self.section(self.cli(since="2099-01-01T00:00:00Z"), "Done since"))

    def test_a_commit_pushed_elsewhere_is_fetched(self):
        other = Path(self.temp.name) / "other"
        run("clone", "-q", "-b", "main", str(self.bare), str(other), cwd=self.temp.name)
        run("-c", "user.name=o", "-c", "user.email=o@x", "commit", "-q", "--allow-empty", "-m", "pushed report",
            cwd=other)
        run("push", "-q", "origin", "main", cwd=other)
        self.assertIn("pushed report", self.texts(self.cli(), "Done since")[0])

    def test_a_failed_fetch_uses_local_refs_and_says_so(self):
        run("remote", "set-url", "origin", str(self.bare) + "-gone", cwd=self.root)
        section = self.section(self.cli(), "Done since")
        self.assertEqual(section["note"], "local refs")
        self.assertIn("init", section["lines"][0]["text"])


class GitProblemTests(Repo):
    """Why git did not reach GitHub, and what to do. No network: the answer of git is given."""

    def said(self, code, err):
        with mock.patch.object(card, "run_capped", return_value=(code, "", err)) as ran:
            said = card.git_problem(self.root, 7)
        self.assertEqual(ran.call_args[0][0][:2], ["git", "ls-remote"])
        self.assertEqual(ran.call_args[0][2], 7)
        return said

    def test_each_cause_has_its_remedy(self):
        self.assertEqual(self.said(0, ""), "")
        for err in ("fatal: could not read Username for 'https://github.com': terminal prompts disabled\n",
                    "remote: Invalid username or token.\nfatal: Authentication failed for 'https://github.com/dana/shop.git/'\n"):
            self.assertIn("`gh auth setup-git`", self.said(128, err))
        ssh = self.said(128, "git@github.com: Permission denied (publickey).\nfatal: Could not read from remote repository.\n")
        self.assertIn("`ssh -T git@github.com`", ssh)
        self.assertNotIn("setup-git", ssh)
        self.assertIn("7 seconds", self.said(None, ""))
        self.assertIn("could not resolve host", self.said(128, "fatal: could not resolve host: github.com\n"))

    def test_a_real_origin_answers_and_a_missing_one_does_not(self):
        self.assertEqual(card.git_problem(self.root), "")
        run("remote", "set-url", "origin", str(self.bare) + "-gone", cwd=self.root)
        self.assertIn("git cannot reach GitHub", card.git_problem(self.root))

    def test_a_section_that_raised_names_no_class(self):
        for debug in ("", "1"):
            with mock.patch.dict(os.environ, NOTION_DEV_DEBUG=debug):
                told = card.guarded("Waiting", mock.Mock(side_effect=KeyError("x")), self.root)["lines"][0]["text"]
            self.assertTrue(told.startswith("Waiting could not be read"))
            self.assertEqual("KeyError" in told, bool(debug), told)


class SourceTests(Repo):
    def sources(self, *reads, **knowledge):
        self.config(sources=[{"name": "s%d" % i, "rank": i, "read": read} for i, read in enumerate(reads)],
                    knowledge=knowledge)
        return self.section(self.cli(since="2026-12-20T10:00:00Z"), "Sources")["lines"]

    def test_counts_the_newest_three_and_an_empty_source_is_zero(self):
        lines = self.sources("printf 'a\\nb\\nc\\nd\\n'", "true")
        self.assertEqual([l["text"] for l in lines], ["s0: 4 new", "  a", "  b", "  c", "s1: 0 new"])

    def test_sources_follow_rank(self):
        self.config(sources=[{"name": "late", "rank": 2, "read": "true"}, {"name": "first", "rank": 1, "read": "true"}])
        self.assertEqual(self.texts(self.cli(), "Sources"), ["first: 0 new", "late: 0 new"])

    def test_a_failure_reason_has_room_for_a_command(self):
        lines = self.sources("echo %s >&2; exit 3" % ("a" * 300), "echo %s >&2; exit 3" % ("b" * 500))
        self.assertEqual(lines[0]["text"], "s0: exit 3: " + "a" * 300)
        self.assertEqual(lines[1]["text"], "s1: exit 3: " + "b" * 399 + "\u2026")

    def test_the_reason_is_the_last_line_of_stderr(self):
        lines = self.sources("echo 'Traceback:' >&2; echo 'KeyError: token' >&2; echo >&2; exit 1")
        self.assertEqual(lines[0]["text"], "s0: exit 1: KeyError: token")

    def test_a_failing_source_is_logged_once_a_day_without_its_name_or_output(self):
        self.sources("echo ok", "echo 'private words' >&2; exit 3")
        self.sources("echo ok", "echo 'private words' >&2; exit 3")
        log = (self.root / ".claude" / "notion-dev" / "notion-dev-issues.md").read_text(encoding="utf-8")
        self.assertIn("## card:source-failed\n**Kind**: degraded · **Occurrences**: 1\n", log)
        self.assertIn("**Observed**: source 2 of 2: exit 3\n", log)
        self.assertNotIn("private words", log)

    def test_a_failing_source_is_one_warn_line_with_the_reason(self):
        lines = self.sources("echo partial; echo 'token missing' >&2; exit 3", "echo ok")
        self.assertEqual(lines[0], {"text": "s0: exit 3: token missing", "tag": "warn"})
        self.assertEqual(lines[1]["text"], "s1: 1 new")

    def test_placeholders_are_substituted_and_the_command_runs_in_the_main_checkout(self):
        lines = self.sources("echo '{since}|{python}|{plugin}'", "ls -d .claude", python="py -3")
        self.assertEqual(lines[1]["text"], "  2026-12-20|py -3|" + str(SCRIPTS).replace("\\", "/"))
        self.assertEqual(lines[3]["text"], "  .claude")

    @unittest.skipIf(os.name == "nt", "a shebang stand-in for python; the quoting is platform-independent")
    def test_a_python_path_with_a_space_runs_as_one_word(self):
        python = Path(self.temp.name) / "Program Files" / "python3"
        write(python, "#!/bin/sh\necho ran \"$@\"\n")
        os.chmod(str(python), 0o755)
        lines = self.sources("{python} -V", python=str(python))
        self.assertEqual(lines[1]["text"], "  ran -V")

    def test_slow_sources_time_out_together(self):
        started = time.monotonic()
        lines = self.sources("sleep 40", "sleep 40; echo late", "echo quick")
        elapsed = time.monotonic() - started
        self.assertEqual([(l["text"], l["tag"]) for l in lines[:2]],
                         [("s0: timed out", "warn"), ("s1: timed out", "warn")])
        self.assertEqual(lines[2]["text"], "s2: 1 new")
        self.assertGreaterEqual(elapsed, 15)
        self.assertLess(elapsed, 28, "sources run in parallel and their children are killed")

    @unittest.skipIf(os.name == "nt", "taskkill cannot follow every MSYS fork; pinned by mechanism in verify-windows.sh")
    def test_a_timed_out_source_leaves_no_child_running(self):
        survivor = self.root / "survived"
        self.sources("sh -c 'sleep 17; echo x > survived'; true")
        time.sleep(4)
        self.assertFalse(survivor.exists())

    def test_terminal_control_bytes_never_reach_the_card(self):
        lines = self.sources("printf '\\033[31mred\\007\\n'")
        self.assertEqual(lines[1]["text"], "  [31mred")

    def test_git_bash_is_found_from_gits_exec_path(self):
        base = Path(self.temp.name) / "Git"
        write(base / "bin/bash.exe", "")
        exec_path = base / "mingw64/libexec/git-core"
        exec_path.mkdir(parents=True)
        self.assertEqual(Path(card.git_bash(str(exec_path))), base / "bin/bash.exe")
        self.assertIsNone(card.git_bash(str(Path(self.temp.name) / "nowhere/a/b")))


if __name__ == "__main__":
    unittest.main()
