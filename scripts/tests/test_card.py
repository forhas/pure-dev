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

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "plugins/notion-dev/scripts"
FIXTURE = ROOT / "scripts/fixtures/card/basic.json"
sys.path.insert(0, str(SCRIPTS))
import card

SINCE = "2026-01-01T00:00:00Z"
ORDER = ["In flight", "Waiting", "Epics", "Tickets", "Done since", "Sources"]
BRIEF = """---
type: Epic
---
# [STO-60] Wallet Indexing
Epic: https://notion.so/STO-60 · Status: %s · Updated: 2026-12-18 after [STO-67]

## Why
x

## Next
1. **[STO-70] Backfill historic wallets** — unblocked; depends on
   nothing open.
2. [STO-71] Cache metrics — after STO-70
In progress: [STO-72] Backfill v2 — since 2026-12-15
Blocked: STO-22, STO-23 (see Open threads).
"""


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
        body = dict({"project": {"name": "Demo", "key": "STO"}, "git": {"baseBranch": "main"}}, **extra)
        write(self.root / ".claude/notion-dev.config.json", json.dumps(body))

    def commit(self, message):
        run("add", "-A", cwd=self.root)
        run("commit", "-q", "--allow-empty", "-m", message, cwd=self.root)

    def marker(self, name, **body):
        write(self.root / ".claude/notion-dev/runs" / (name + ".json"), json.dumps(body))

    def tickets_file(self, synced=None, **tickets):
        body = {"version": 2, "repo": "dana/demo", "synced": synced or iso(), "began": "", "change": False, "tickets": [
            dict(value, key=key.replace("_", "-")) for key, value in tickets.items()]}
        write(self.root / ".claude/notion-dev/tickets.json", json.dumps(body))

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
        write(self.root / "knowledge/epic/STO-60-x.md", BRIEF % "open")
        self.tickets_file(STO_80={"title": "Metrics", "stage": "can-start"})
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
        self.publish()
        self.assertNotIn("tickets", self.read())
        python = Path(self.temp.name) / "Program Files" / "python.exe"
        write(python, "")
        self.config(knowledge={"python": str(python)}, tickets={"repo": "dana/demo", "owner": "dana"})
        self.publish()
        self.assertEqual(self.read()["tickets"], [python.as_posix(), (SCRIPTS / "tickets.py").as_posix(), "rpc"])
        self.config(knowledge={"python": str(python)})      # only `tickets` goes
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
        self.assertIn("/notion-dev:ticket STO-42", lines[0]["text"])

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

    def test_stopped_ticket_resumes_with_ticket(self):
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(30 * 60))
        item = self.only()
        self.assertEqual((item["kind"], item["resume"]), ("ticket-run", "/notion-dev:ticket STO-42"))

    def test_live_running_ticket_has_no_command(self):
        self.marker("STO-42", state="running", phase="implementation", heartbeat=iso(6))
        item = self.only()
        self.assertIsNone(item["resume"])
        self.assertIn("another session", item["note"])

    def test_stale_running_ticket_resumes(self):
        self.marker("STO-42", state="running", phase="implementation", heartbeat=iso(3 * 60))
        self.assertEqual(self.only()["resume"], "/notion-dev:ticket STO-42")

    def test_review_phase_resumes_with_finalize_and_pr(self):
        self.marker("STO-42", state="stopped", phase="review", heartbeat=iso(5 * 60), branch="ticket/STO-42-x")
        results = self.root / ".claude/notion-dev/results"
        results.mkdir(parents=True)
        (results / "s1.json").write_text(json.dumps({"ticket": "STO-42", "pr": 17}), encoding="utf-8")
        self.assertEqual(self.only()["resume"], "/notion-dev:finalize 17")

    def test_review_phase_without_result_points_at_branch(self):
        self.marker("STO-42", state="stopped", phase="record", heartbeat=iso(5 * 60), branch="ticket/STO-42-x")
        item = self.only()
        self.assertEqual(item["resume"], "/notion-dev:finalize")
        self.assertIn("gh pr list --state all --head ticket/STO-42-x", item["note"])

    def test_ticket_launched_by_epic_run_folds_under_it(self):
        state = self.root / ".claude/notion-dev/coordinator/STO-67-x.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"epic": "STO-67", "status": "running",
                                     "launches": [{"ticket": "STO-42"}]}), encoding="utf-8")
        self.marker("coordinator-STO-67", run="coordinator-STO-67", state="running", heartbeat=iso(5 * 60),
                    claude_session="abc", state_path=str(state))
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(5 * 60))
        item = self.only()
        self.assertEqual((item["kind"], item["resume"]), ("epic-run", "/notion-dev:run-epic STO-67"))
        self.assertEqual(item["tickets"], ["STO-42"])

    def test_live_epic_run_names_its_session_without_promising_attach(self):
        self.marker("coordinator-STO-67", run="coordinator-STO-67", state="running", heartbeat=iso(6),
                    claude_session="abc12345")
        item = self.only()
        self.assertIsNone(item["resume"])
        self.assertIn("running in session abc12345", item["note"])
        self.assertIn("if it is a background session", item["note"])

    def test_a_build_that_opened_its_pr_resumes_with_finalize(self):
        # A product build ends at the open PR with its marker at phase `build` (references/phases.md).
        self.marker("STO-42", state="stopped", phase="build", heartbeat=iso(5 * 60), branch="ticket/STO-42-x")
        results = self.root / ".claude/notion-dev/results"
        results.mkdir(parents=True)
        (results / "s1.json").write_text(json.dumps({"ticket": "STO-42", "pr": 17}), encoding="utf-8")
        self.assertEqual(self.only()["resume"], "/notion-dev:finalize 17")

    def test_a_result_with_a_bom_still_gives_its_pr(self):
        self.marker("STO-42", state="stopped", phase="review", heartbeat=iso(5 * 60), branch="ticket/STO-42-x")
        results = self.root / ".claude/notion-dev/results"
        results.mkdir(parents=True)
        (results / "s1.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"ticket": "STO-42", "pr": 17}).encode())
        self.assertEqual(self.only()["resume"], "/notion-dev:finalize 17")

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
        self.assertEqual((item["ticket"], item["resume"]), ("BTC-GW-12", "/notion-dev:ticket BTC-GW-12"))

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

    def test_markerless_ticket_worktree_resumes(self):
        self.worktree("STO-50")
        item = self.only()
        self.assertEqual((item["kind"], item["resume"]), ("worktree", "/notion-dev:ticket STO-50"))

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
        self.assertEqual(self.only()["resume"], "/notion-dev:ticket STO-42")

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


class EpicTests(Repo):
    def test_an_open_brief_shows_next_in_progress_blocked_and_its_commit_date(self):
        write(self.root / "knowledge/epic/STO-60-x.md", BRIEF % "open")
        self.commit("brief")
        texts = self.texts(self.cli(), "Epics")
        today = run("log", "-1", "--format=%cs", cwd=self.root).stdout.strip()
        self.assertEqual(texts, [
            "STO-60 Wallet Indexing (brief %s)" % today,
            "  next: [STO-70] Backfill historic wallets — unblocked; depends on nothing open.",
            "  In progress: [STO-72] Backfill v2 — since 2026-12-15",
            "  Blocked: STO-22, STO-23 (see Open threads)."])

    def test_a_closed_brief_is_skipped_and_knowledge_dir_is_honoured(self):
        write(self.root / "kb/epic/STO-60-x.md", BRIEF % "closed")
        write(self.root / "kb/epic/STO-61-x.md", (BRIEF % "open").replace("STO-60", "STO-61"))
        self.config(knowledge={"dir": "kb"})
        texts = self.texts(self.cli(), "Epics")
        self.assertIn("STO-61 Wallet Indexing", texts[0])
        self.assertNotIn("STO-60", " ".join(texts))

    def test_a_broken_brief_is_one_warn_line(self):
        write(self.root / "knowledge/epic/STO-9-x.md", "# [STO-9] Broken\nno next heading\n")
        (self.root / "knowledge/epic/STO-8-x.md").write_bytes(b"\xff\xfe\x00bad")
        write(self.root / "knowledge/epic/STO-60-x.md", BRIEF % "open")
        lines = self.section(self.cli(), "Epics")["lines"]
        warns = [l["text"] for l in lines if l["tag"] == "warn"]
        self.assertEqual(len(warns), 2, warns)
        self.assertIn("STO-8-x.md", warns[0])
        self.assertIn("STO-9-x.md", warns[1])
        self.assertIn("next:", " ".join(l["text"] for l in lines))


class TicketTests(Repo):
    def test_open_tickets_no_epic_brief_covers_by_status(self):
        write(self.root / "knowledge/epic/STO-60-x.md", BRIEF % "open")
        self.tickets_file(STO_70={"title": "shown", "stage": "can-start"},
                          STO_71={"title": "unshown child", "stage": "can-start", "epic": "STO-60"},
                          STO_10={"title": "ten", "stage": "in-progress", "url": "https://n/10"},
                          STO_9={"title": "nine", "stage": "can-start"},
                          STO_8={"title": "eight", "stage": "done"},
                          STO_7={"title": "seven", "stage": "merged"},
                          STO_6={"title": "six", "stage": "dropped"})
        section = self.section(self.cli(), "Tickets")
        self.assertEqual([l["text"] for l in section["lines"]],
                         ["can-start · [STO-9] nine", "in-progress · [STO-10] ten"])
        self.assertEqual(section["lines"][1]["ref"], "https://n/10")
        self.assertEqual(section["note"], "tickets as of " + iso()[:10])
        self.assertEqual({l["tag"] for l in section["lines"]}, {"fact"})

    def test_only_a_child_of_an_epic_with_a_brief_leaves_tickets(self):
        write(self.root / "kb/epic/STO-60-x.md", BRIEF % "open")
        self.config(knowledge={"dir": "kb"})
        self.tickets_file(STO_71={"title": "briefed child", "stage": "can-start", "epic": "STO-60"},
                          STO_90={"title": "briefless child", "stage": "can-start", "epic": "STO-99"})
        texts = self.texts(self.cli(), "Tickets")
        with self.subTest("a child of an epic with a brief is excluded"):
            self.assertNotIn("can-start · [STO-71] briefed child", texts)
        with self.subTest("a child of an epic without a brief is listed"):
            self.assertIn("can-start · [STO-90] briefless child", texts)

    def test_open_children_of_a_closed_epic_are_listed(self):
        write(self.root / "knowledge/epic/STO-60-x.md", BRIEF % "closed")
        self.tickets_file(STO_71={"title": "left over", "stage": "can-start", "epic": "STO-60"})
        self.assertIn("can-start · [STO-71] left over", self.texts(self.cli(), "Tickets"))

    def test_an_old_list_is_marked_stale(self):
        self.tickets_file(synced=iso(60 * 24 * 8), STO_1={"title": "a", "stage": "delivered"},
                          STO_2={"title": "b", "stage": "blocked"})
        section = self.section(self.cli(), "Tickets")
        self.assertEqual([l["text"] for l in section["lines"]], ["blocked · [STO-2] b"])
        self.assertTrue(section["note"].endswith("(stale)"), section["note"])
        self.assertEqual(section["lines"][0]["tag"], "stale")

    def test_no_list_omits_the_section_and_a_corrupt_one_warns(self):
        self.assertIsNone(self.section(self.cli(), "Tickets"))
        write(self.root / ".claude/notion-dev/tickets.json", "{nope")
        self.assertEqual([l["tag"] for l in self.section(self.cli(), "Tickets")["lines"]], ["warn"])

    def test_a_list_from_notion_counts_as_none(self):
        write(self.root / ".claude/notion-dev/tickets.json", json.dumps({
            "version": 1, "database": "d", "synced": iso(), "pending": {}, "epics": {},
            "tickets": {"STO-9": {"title": "nine", "status": "Done", "statusChanged": iso(1)}}}))
        body = self.cli()
        self.assertIsNone(self.section(body, "Tickets"))
        self.assertNotIn("STO-9", json.dumps(body))

    def test_an_issue_without_a_ticket_number_is_left_out(self):
        self.tickets_file(STO_9={"title": "nine", "stage": "can-start"}, **{"": {"title": "typed on GitHub", "stage": "to-decide"}})
        self.assertEqual(self.texts(self.cli(), "Tickets"), ["can-start · [STO-9] nine"])


class DoneSinceTests(Repo):
    def test_first_parent_commits_after_since_and_newly_resolved_tickets(self):
        run("checkout", "-q", "-b", "side", cwd=self.root)
        self.commit("side work")
        run("checkout", "-q", "main", cwd=self.root)
        run("merge", "-q", "--no-ff", "-m", "Merge side", "side", cwd=self.root)
        run("tag", "v1", cwd=self.root)
        run("push", "-q", "--tags", "origin", "main", cwd=self.root)
        self.tickets_file(STO_1={"title": "new", "stage": "done", "closed": iso(1), "url": "https://n/1"},
                          STO_2={"title": "old", "stage": "done", "closed": "2025-01-01T00:00:00Z"},
                          STO_3={"title": "open", "stage": "can-start", "closed": iso(1)})
        section = self.section(self.cli(), "Done since")
        texts = [l["text"] for l in section["lines"]]
        self.assertIn("Merge side (tag v1)", texts[0])
        self.assertNotIn("side work", " ".join(texts))
        self.assertEqual(texts[-1], "[STO-1] new — done")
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
