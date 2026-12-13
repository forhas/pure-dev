"""Carlos (spec §5.3): due follow-ups, the write guard, state sync, new-info prompts, launches.

`carlos.py` is the mechanism half of the project-manager agent; the judgment half is
`agents/carlos.md`. State runs against a throwaway repo with a bare `origin`.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "plugins/notion-dev/scripts"
sys.path.insert(0, str(SCRIPTS))
import carlos
from runtime import Invalid, bash_exe

HOOK = ROOT / "plugins/notion-dev/hooks/carlos-hook.sh"


def run(*args, cwd):
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, encoding="utf-8")


def make_repo(parent, name="repo", opted_in=True):
    """A repository with a bare origin; `carlos` in its config when `opted_in`."""
    bare = Path(parent) / (name + "-origin.git")
    run("init", "--bare", "-q", str(bare), cwd=parent)
    repo = Path(parent) / name
    run("init", "-q", "-b", "main", str(repo), cwd=parent)
    for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
        run("config", key, value, cwd=repo)
    run("remote", "add", "origin", str(bare), cwd=repo)
    (repo / ".claude").mkdir()
    cfg = {"carlos": {"draftsDir": "drafts"}} if opted_in else {}
    (repo / ".claude/notion-dev.config.json").write_text(json.dumps(cfg), encoding="utf-8")
    (repo / "README.md").write_text("x", encoding="utf-8")
    run("add", "-A", cwd=repo)
    run("commit", "-q", "-m", "init", cwd=repo)
    run("push", "-q", "-u", "origin", "main", cwd=repo)
    return repo.resolve()


class DueTests(unittest.TestCase):
    MEMORY = ("# Carlos state\n\n## Follow-ups\n"
              "- [ ] 2026-12-12 · later · src: mail 12-01\n"
              "- [ ] 2026-12-09 · overdue thing · src: mail 12-01\n"
              "- [ ] 2026-12-10 · due today\n"
              "- [x] 2026-12-01 · done · done 2026-12-02\n\n## Waiting on\n- [ ] 2026-12-01 · not a follow-up\n")

    def test_due_items_are_oldest_first_open_and_without_their_source(self):
        items = carlos.due_items(self.MEMORY, "2026-12-10")
        self.assertEqual([(i["date"], i["what"], i["overdue"]) for i in items],
                         [("2026-12-09", "overdue thing", True), ("2026-12-10", "due today", False)])
        self.assertEqual(carlos.due_items(self.MEMORY.replace("\n", "\r\n"), "2026-12-10"), items)

    def test_render_counts_overdue_and_says_when_not_synced(self):
        out = carlos.render_due(carlos.due_items(self.MEMORY, "2026-12-10"), synced=False)
        self.assertIn("2 follow-ups due (1 overdue) (state not synced)", out["systemMessage"])
        self.assertIsNone(carlos.render_due([]))

    def test_silent_unless_the_project_opted_in_and_off_switch_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            plain = make_repo(tmp, "plain", opted_in=False)
            self.assertIsNone(carlos.due({"cwd": str(plain)}))
            opted = make_repo(tmp, "opted")
            note = carlos.due({"cwd": str(opted)})
            self.assertIn("not set up", note["systemMessage"])
            self.assertIsNone(carlos.due({"cwd": str(opted)}, env={"NOTION_DEV_CARLOS_DUE": "off"}))

    def test_an_empty_carlos_block_is_an_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            (repo / ".claude/notion-dev.config.json").write_text('{"carlos": {}}', encoding="utf-8")
            self.assertIn("not set up", carlos.due({"cwd": str(repo)})["systemMessage"])
            carlos.setup(repo)
            (carlos.state_dir(repo) / "MEMORY.md").write_text(DueTests.MEMORY, encoding="utf-8")
            out = carlos.due({"cwd": str(repo)}, now=datetime(2026, 12, 10))
            self.assertIn("2 follow-ups due", out["systemMessage"])

    def test_a_carlos_session_is_told_how_to_run_the_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            out = carlos.due({"cwd": str(repo), "agent_type": "notion-dev:carlos"})
            self.assertIn("carlos.py", out["hookSpecificOutput"]["additionalContext"])
            self.assertNotIn("hookSpecificOutput", carlos.due({"cwd": str(repo)}) or {})


class ReminderTests(unittest.TestCase):
    """The SessionStart reminder: one line when something is in flight, silent otherwise."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = make_repo(self.temp.name, opted_in=False)

    def tearDown(self):
        self.temp.cleanup()

    def stopped(self, *tickets):
        runs = self.repo / ".claude/notion-dev/runs"
        runs.mkdir(parents=True, exist_ok=True)
        for ticket in tickets:
            (runs / (ticket + ".json")).write_text(json.dumps({"state": "stopped", "phase": "implementation",
                                                               "heartbeat": iso(5)}), encoding="utf-8")

    def test_reminder_names_items_and_how_to_start_carlos(self):
        self.stopped("STO-42")
        out = carlos.due({"cwd": str(self.repo)})
        self.assertIn("1 item in flight (STO-42 stopped)", out["systemMessage"])
        self.assertIn("claude --agent notion-dev:carlos", out["systemMessage"])
        self.assertIn("do not act on them unasked", out["hookSpecificOutput"]["additionalContext"])

    def test_reminder_silent_when_nothing_in_flight(self):
        self.assertIsNone(carlos.due({"cwd": str(self.repo)}))

    def test_reminder_silent_without_notion_dev_config(self):
        self.stopped("STO-42")
        (self.repo / ".claude/notion-dev.config.json").unlink()
        self.assertIsNone(carlos.due({"cwd": str(self.repo)}))

    def test_reminder_silent_when_launched_or_switched_off(self):
        self.stopped("STO-42")
        (self.repo / ".claude/notion-dev.config.json").write_text('{"carlos": {}}', encoding="utf-8")
        carlos.setup(self.repo)
        (carlos.state_dir(self.repo) / "MEMORY.md").write_text(DueTests.MEMORY, encoding="utf-8")
        for env in ({"NOTION_DEV_LAUNCHED": "1"}, {"NOTION_DEV_CARLOS_DUE": "off"}):
            self.assertIsNone(carlos.due({"cwd": str(self.repo)}, env=env, now=datetime(2026, 12, 10)), env)

    def test_carlos_session_gets_no_reminder_line(self):
        self.stopped("STO-42")
        out = carlos.due({"cwd": str(self.repo), "agent_type": "notion-dev:carlos"})
        self.assertNotIn("in flight", json.dumps(out))
        self.assertIn("carlos.py", out["hookSpecificOutput"]["additionalContext"])

    def test_reminder_and_followups_share_one_message(self):
        self.stopped("STO-42")
        (self.repo / ".claude/notion-dev.config.json").write_text('{"carlos": {}}', encoding="utf-8")
        carlos.setup(self.repo)
        (carlos.state_dir(self.repo) / "MEMORY.md").write_text(DueTests.MEMORY, encoding="utf-8")
        out = carlos.due({"cwd": str(self.repo)}, now=datetime(2026, 12, 10))
        self.assertIn("2 follow-ups due", out["systemMessage"])
        self.assertIn("1 item in flight", out["systemMessage"])
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"].count("do not act on them unasked"), 1)

    def test_reminder_is_one_line_and_names_at_most_three(self):
        self.stopped("STO-1", "STO-2", "STO-3", "STO-4", "STO-5")
        line = carlos.render_inflight(carlos.inflight(self.repo))
        self.assertIn("5 items in flight (STO-1 stopped, STO-2 stopped, STO-3 stopped, +2 more)", line)
        self.assertNotIn("\n", line)

    def test_the_hook_never_fails_on_a_broken_marker(self):
        runs = self.repo / ".claude/notion-dev/runs"
        runs.mkdir(parents=True)
        (runs / "coordinator-STO-67.json").write_text(json.dumps({"state": "running", "state_path": 5}),
                                                      encoding="utf-8")
        with patch.object(carlos, "inflight", side_effect=TypeError("boom")):
            done = carlos.due({"cwd": str(self.repo)})
        self.assertIsNone(done)
        hook = subprocess.run([bash_exe(), str(HOOK), "due"], input=json.dumps({"cwd": str(self.repo)}),
                              capture_output=True, encoding="utf-8", cwd=str(self.repo))
        self.assertEqual(hook.returncode, 0, hook.stderr)

    def test_leftover_worktrees_alone_stay_silent(self):
        runs = self.repo / ".claude/notion-dev/runs"
        runs.mkdir(parents=True)
        (runs / "STO-50.json").write_text(json.dumps({"state": "complete"}), encoding="utf-8")
        path = self.repo.parent / "repo-worktrees" / "repo-STO-50"
        run("worktree", "add", "-q", "-b", "ticket/STO-50-x", str(path), cwd=self.repo)
        self.assertIsNone(carlos.render_inflight(carlos.inflight(self.repo)))
        self.assertIsNone(carlos.due({"cwd": str(self.repo)}))


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = make_repo(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def call(self, file, agent="notion-dev:carlos", tool="Write", cwd=None):
        return carlos.guard({"agent_type": agent, "tool_name": tool, "cwd": str(cwd or self.repo),
                             "tool_input": {"file_path": str(file)}})[0]

    def test_other_sessions_and_tools_are_never_blocked(self):
        self.assertFalse(self.call(self.repo / "src.py", agent="general-purpose"))
        self.assertFalse(carlos.guard({"tool_name": "Write", "cwd": str(self.repo),
                                       "tool_input": {"file_path": "/etc/passwd"}})[0])
        self.assertFalse(self.call(self.repo / "src.py", tool="Read"))

    def test_carlos_writes_only_his_state_and_drafts_under_either_agent_name(self):
        for agent in ("notion-dev:carlos", "carlos"):
            self.assertFalse(self.call(self.repo / ".claude/agent-memory/carlos/MEMORY.md", agent=agent))
            self.assertFalse(self.call(self.repo / "drafts/reply.md", agent=agent))
            self.assertTrue(self.call(self.repo / "src/app.py", agent=agent))
        self.assertTrue(self.call(self.repo / "knowledge/epic/x.md"))

    def test_traversal_and_lookalike_folders_are_blocked(self):
        self.assertTrue(self.call(self.repo / "drafts/../src/app.py"))
        self.assertTrue(self.call(self.repo / "drafts-other/x.md"))
        self.assertTrue(self.call("../outside.md"))

    def test_a_ticket_worktree_resolves_to_the_primary_root(self):
        worktree = self.repo.parent / "wt"
        run("worktree", "add", "-q", "-b", "side", str(worktree), cwd=self.repo)
        self.assertFalse(self.call(self.repo / "drafts/a.md", cwd=worktree.resolve()))
        self.assertTrue(self.call(worktree / "drafts/a.md", cwd=worktree.resolve()))

    def test_carlos_is_refused_when_the_root_cannot_be_found(self):
        with tempfile.TemporaryDirectory() as bare:
            blocked, reason = carlos.guard({"agent_type": "carlos", "tool_name": "Write", "cwd": bare,
                                            "tool_input": {"file_path": "x.md"}})
            self.assertTrue(blocked)
            self.assertIn("repository root", reason)

    @unittest.skipUnless(os.name == "posix" or os.environ.get("MSYSTEM"), "needs bash")
    def test_the_hook_wrapper_blocks_carlos_with_exit_2_and_passes_others(self):
        payload = {"agent_type": "notion-dev:carlos", "tool_name": "Write", "cwd": str(self.repo),
                   "tool_input": {"file_path": str(self.repo / "src.py")}}
        def hook(data):
            return subprocess.run([bash_exe(), str(HOOK), "guard"], input=json.dumps(data), encoding="utf-8",
                                  capture_output=True).returncode
        self.assertEqual(hook(payload), 2)
        self.assertEqual(hook({**payload, "agent_type": "other"}), 0)
        self.assertEqual(subprocess.run([bash_exe(), str(HOOK), "nonsense"], input="{}", encoding="utf-8").returncode, 0)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = make_repo(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_setup_creates_the_orphan_branch_and_push_shares_it_with_another_machine(self):
        self.assertEqual(carlos.setup(self.repo), 0)
        memory = carlos.state_dir(self.repo) / "MEMORY.md"
        self.assertIn("## Follow-ups", memory.read_text(encoding="utf-8"))
        memory.write_text(memory.read_text(encoding="utf-8") + "- note\n", encoding="utf-8")
        self.assertEqual(carlos.push(self.repo), 0)
        second = make_clone(self.temp.name, self.repo)
        self.assertEqual(carlos.setup(second), 0)
        self.assertIn("- note", (carlos.state_dir(second) / "MEMORY.md").read_text(encoding="utf-8"))
        # a change on the first machine arrives through pull
        memory.write_text(memory.read_text(encoding="utf-8") + "- again\n", encoding="utf-8")
        carlos.push(self.repo)
        self.assertEqual(carlos.pull(second), 0)
        self.assertIn("- again", (carlos.state_dir(second) / "MEMORY.md").read_text(encoding="utf-8"))

    def test_the_state_folder_never_dirties_the_base_branch(self):
        carlos.setup(self.repo)
        carlos.setup(self.repo)                                     # idempotent, no duplicate exclude line
        self.assertEqual(run("status", "--porcelain", cwd=self.repo).stdout.strip(), "")
        exclude = (self.repo / ".git/info/exclude").read_text(encoding="utf-8")
        self.assertEqual(exclude.count(".claude/agent-memory/carlos/"), 1)

    def test_an_autostash_collision_is_reported_not_read_as_state(self):
        carlos.setup(self.repo)
        second = make_clone(self.temp.name, self.repo)
        carlos.setup(second)
        mine, theirs = (carlos.state_dir(r) / "MEMORY.md" for r in (self.repo, second))
        theirs.write_text(theirs.read_text(encoding="utf-8").replace("## Follow-ups", "## Follow-ups\n- [ ] 2026-12-01 · theirs"), encoding="utf-8")
        carlos.push(second)
        mine.write_text(mine.read_text(encoding="utf-8").replace("## Follow-ups", "## Follow-ups\n- [ ] 2026-12-01 · mine"), encoding="utf-8")
        self.assertEqual(carlos.pull(self.repo), 4)
        out = carlos.due({"cwd": str(self.repo)}, now=datetime(2026, 12, 10))
        self.assertIn("unresolved sync conflict", out["systemMessage"])
        self.assertNotIn("follow-up", out["systemMessage"].split("conflict")[0])

    def test_a_setup_whose_first_push_failed_finishes_on_retry(self):
        origin = Path(run("remote", "get-url", "origin", cwd=self.repo).stdout.strip())
        hook = origin / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        with patch("sys.stderr"):
            self.assertEqual(carlos.setup(self.repo), 1)
        hook.unlink()
        self.assertEqual(carlos.setup(self.repo), 0)
        self.assertEqual(carlos.push(self.repo), 0)
        self.assertEqual(carlos.pull(self.repo), 0)

    def test_a_failing_git_read_is_not_reported_as_a_conflict(self):
        carlos.setup(self.repo)
        directory = carlos.state_dir(self.repo)
        with patch.object(carlos, "git", return_value=(False, "", "fatal: detected dubious ownership")):
            self.assertFalse(carlos.conflicted(directory))
        self.assertFalse(carlos.conflicted(directory))        # a clean worktree is no conflict either

    def test_commands_report_exit_3_when_not_set_up(self):
        for command in (carlos.pull, carlos.push, carlos.status):
            self.assertEqual(command(self.repo), 3)

    def test_adopt_karlos_carries_the_file_over_once(self):
        karlos = self.repo / ".claude/agent-memory/karlos"
        karlos.mkdir(parents=True)
        (karlos / "MEMORY.md").write_text("# Karlos state\n\n## Follow-ups\n- [ ] 2026-12-10 · x\n", encoding="utf-8")
        carlos.setup(self.repo)
        self.assertEqual(carlos.adopt_karlos(self.repo), 0)
        text = (carlos.state_dir(self.repo) / "MEMORY.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Carlos state"))
        self.assertIn("2026-12-10 · x", text)
        self.assertEqual(carlos.adopt_karlos(self.repo), 1)        # never over existing content


def make_clone(parent, repo):
    clone = Path(parent) / "clone"
    origin = run("remote", "get-url", "origin", cwd=repo).stdout.strip()
    run("clone", "-q", origin, str(clone), cwd=parent)
    for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
        run("config", key, value, cwd=clone)
    return clone.resolve()


class PromptTests(unittest.TestCase):
    def test_new_info_prompt_quotes_each_fact_names_the_epics_and_ends_non_interactive(self):
        prompt = carlos.new_info_prompt(['Talles said "ship 2.1"', "second fact"], ["STO-60", "STO-61"])
        lines = prompt.split("\n")
        self.assertEqual(lines[0], '/notion-dev:new-info "Talles said \\"ship 2.1\\"" --epic STO-60 --epic STO-61')
        self.assertTrue(lines[1].endswith("--epic STO-61 --non-interactive"))
        carlos.check_launch_prompt(prompt)

    def test_a_fact_is_one_line_and_an_epic_is_a_key(self):
        for facts, epics in ((["a\nb"], []), ([""], []), ([], []), (["ok"], ["STO-1; rm -rf /"])):
            with self.assertRaises(Invalid):
                carlos.new_info_prompt(facts, epics)

    def test_only_notion_dev_commands_launch(self):
        for bad in ("rm -rf /", "/other:cmd x", "/notion-dev:run-epic STO-1\nrm -rf /",
                    "/notion-dev:ticket STO-1\r\n", "/notion-dev:new-info \"a\"\n/notion-dev:ticket STO-2"):
            with self.assertRaises(Invalid, msg=bad):
                carlos.check_launch_prompt(bad)
        carlos.check_launch_prompt("/notion-dev:run-epic STO-60 --non-interactive")


class ToolCommandTests(unittest.TestCase):
    def test_windows_paths_reach_bash_with_forward_slashes(self):
        self.assertEqual(carlos.shell_word("C:\\Python313\\python.exe"), "C:/Python313/python.exe")
        self.assertEqual(carlos.shell_word("C:\\Program Files\\Python\\python.exe"), '"C:/Program Files/Python/python.exe"')
        self.assertEqual(carlos.shell_word("/usr/bin/python3"), "/usr/bin/python3")


class LaunchTests(unittest.TestCase):
    def test_launch_uses_the_roles_model_and_effort_and_never_a_bypass_flag(self):
        with tempfile.TemporaryDirectory() as tmp, patch("coordinator.launch", return_value={"id": "ab12cd34", "session": "s"}) as launch:
            repo = make_repo(tmp)
            result = carlos.launch_unit(repo, "/notion-dev:run-epic STO-60", "record")
            self.assertEqual(result["id"], "ab12cd34")
            cwd, prompt, model, effort = launch.call_args.args
            self.assertEqual((cwd, prompt, model, effort), (str(repo), "/notion-dev:run-epic STO-60", "sonnet", "medium"))
            for args in launch.call_args.args:
                self.assertNotIn("dangerously", str(args))
            with self.assertRaises(Invalid):
                carlos.launch_unit(repo, "/notion-dev:run-epic STO-60", "build-product")


class RolesTests(unittest.TestCase):
    def test_carlos_roles_default_per_the_spec_and_accept_overrides(self):
        import roles
        self.assertEqual(roles.resolve({}, "carlos"), ("sonnet", "medium"))
        self.assertEqual(roles.resolve({}, "carlos-advisor"), ("opus", "high"))
        self.assertEqual(roles.resolve({"models": {"carlos": {"effort": "low"}}}, "carlos"), ("sonnet", "low"))


def iso(hours_ago=0.0):
    from datetime import timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


class InflightTests(unittest.TestCase):
    """`carlos.py inflight`: offline, read-only, each item with the command that resumes it."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = make_repo(self.temp.name, opted_in=False)
        self.runs = self.repo / ".claude/notion-dev/runs"

    def tearDown(self):
        self.temp.cleanup()

    def marker(self, name, **body):
        self.runs.mkdir(parents=True, exist_ok=True)
        path = self.runs / (name + ".json")
        path.write_text(json.dumps(body), encoding="utf-8")      # json.dumps writes no newline; Path.write_text(newline=) is 3.10+
        return path

    def worktree(self, ticket, slug="thing"):
        path = self.repo.parent / (self.repo.name + "-worktrees") / ("repo-" + ticket)
        run("worktree", "add", "-q", "-b", "ticket/" + ticket + "-" + slug, str(path), cwd=self.repo)
        return path

    def items(self, root=None):
        return carlos.inflight(root or self.repo)["items"]

    def only(self):
        items = self.items()
        self.assertEqual(len(items), 1, items)
        return items[0]

    def test_stopped_ticket_resumes_with_ticket(self):
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(30))
        item = self.only()
        self.assertEqual((item["kind"], item["resume"]), ("ticket-run", "/notion-dev:ticket STO-42"))

    def test_live_running_ticket_has_no_command(self):
        self.marker("STO-42", state="running", phase="implementation", heartbeat=iso(0.1))
        item = self.only()
        self.assertIsNone(item["resume"])
        self.assertIn("another session", item["note"])

    def test_stale_running_ticket_resumes(self):
        self.marker("STO-42", state="running", phase="implementation", heartbeat=iso(3))
        self.assertEqual(self.only()["resume"], "/notion-dev:ticket STO-42")

    def test_review_phase_resumes_with_finalize_and_pr(self):
        self.marker("STO-42", state="stopped", phase="review", heartbeat=iso(5), branch="ticket/STO-42-x")
        results = self.repo / ".claude/notion-dev/results"
        results.mkdir(parents=True)
        (results / "s1.json").write_text(json.dumps({"ticket": "STO-42", "pr": 17}), encoding="utf-8")
        self.assertEqual(self.only()["resume"], "/notion-dev:finalize 17")

    def test_review_phase_without_result_points_at_branch(self):
        self.marker("STO-42", state="stopped", phase="record", heartbeat=iso(5), branch="ticket/STO-42-x")
        item = self.only()
        self.assertEqual(item["resume"], "/notion-dev:finalize")
        self.assertIn("gh pr list --state all --head ticket/STO-42-x", item["note"])

    def test_ticket_launched_by_epic_run_folds_under_it(self):
        state = self.repo / ".claude/notion-dev/coordinator/STO-67-x.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"epic": "STO-67", "status": "running",
                                     "launches": [{"ticket": "STO-42"}]}), encoding="utf-8")
        self.marker("coordinator-STO-67", run="coordinator-STO-67", state="running", heartbeat=iso(5),
                    claude_session="abc", state_path=str(state))
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(5))
        item = self.only()
        self.assertEqual((item["kind"], item["resume"]), ("epic-run", "/notion-dev:run-epic STO-67"))
        self.assertEqual(item["tickets"], ["STO-42"])

    def test_live_epic_run_names_its_session_without_promising_attach(self):
        self.marker("coordinator-STO-67", run="coordinator-STO-67", state="running", heartbeat=iso(0.1),
                    claude_session="abc12345")
        item = self.only()
        self.assertIsNone(item["resume"])
        self.assertIn("running in session abc12345", item["note"])
        self.assertIn("if it is a background session", item["note"])

    def test_a_build_that_opened_its_pr_resumes_with_finalize(self):
        # A product build ends at the open PR with its marker at phase `build` (references/phases.md).
        self.marker("STO-42", state="stopped", phase="build", heartbeat=iso(5), branch="ticket/STO-42-x")
        results = self.repo / ".claude/notion-dev/results"
        results.mkdir(parents=True)
        (results / "s1.json").write_text(json.dumps({"ticket": "STO-42", "pr": 17}), encoding="utf-8")
        self.assertEqual(self.only()["resume"], "/notion-dev:finalize 17")

    def test_a_result_with_a_bom_still_gives_its_pr(self):
        self.marker("STO-42", state="stopped", phase="review", heartbeat=iso(5), branch="ticket/STO-42-x")
        results = self.repo / ".claude/notion-dev/results"
        results.mkdir(parents=True)
        (results / "s1.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"ticket": "STO-42", "pr": 17}).encode())
        self.assertEqual(self.only()["resume"], "/notion-dev:finalize 17")

    def test_a_mistyped_field_skips_only_that_marker(self):
        self.marker("coordinator-STO-67", state="complete", heartbeat=iso(5), state_path=5)
        self.marker("coordinator-STO-68", state="running", heartbeat=iso(5), state_path=str(self.repo / "x.json"))
        (self.repo / "x.json").write_text(json.dumps({"status": "running", "launches": 7}), encoding="utf-8")
        self.marker("STO-42", state="stopped", phase=["odd"], heartbeat=iso(5))
        kinds = sorted(i["kind"] + ":" + (i.get("epic") or i.get("ticket")) for i in self.items())
        self.assertIn("ticket-run:STO-42", kinds)

    def test_a_project_key_with_a_hyphen_lists_its_worktrees(self):
        (self.repo / ".claude/notion-dev.config.json").write_text(json.dumps({"project": {"key": "BTC-GW"}}),
                                                                  encoding="utf-8")
        path = self.repo.parent / "repo-worktrees" / "repo-BTC-GW-12"
        run("worktree", "add", "-q", "-b", "ticket/BTC-GW-12-thing", str(path), cwd=self.repo)
        item = self.only()
        self.assertEqual((item["ticket"], item["resume"]), ("BTC-GW-12", "/notion-dev:ticket BTC-GW-12"))

    def test_finished_epic_run_is_not_in_flight(self):
        state = self.repo / ".claude/notion-dev/coordinator/STO-67-x.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"epic": "STO-67", "status": "complete", "launches": []}), encoding="utf-8")
        self.marker("coordinator-STO-67", state="complete", heartbeat=iso(5), state_path=str(state))
        self.assertEqual(self.items(), [])

    def test_complete_marker_worktree_is_leftover(self):
        self.marker("STO-50", state="complete", phase="complete", heartbeat=iso(50))
        self.worktree("STO-50")
        result = carlos.inflight(self.repo)
        item = result["items"][0]
        self.assertEqual((item["kind"], item["resume"]), ("leftover-worktree", None))
        self.assertIn("merged", item["note"])
        self.assertEqual(carlos.inflight_count(result), 0)

    def test_markerless_ticket_worktree_resumes(self):
        self.worktree("STO-50")
        item = self.only()
        self.assertEqual((item["kind"], item["resume"]), ("worktree", "/notion-dev:ticket STO-50"))

    def test_a_worktree_with_a_live_marker_is_listed_once(self):
        self.marker("STO-50", state="stopped", phase="implementation", heartbeat=iso(5))
        self.worktree("STO-50")
        self.assertEqual(self.only()["kind"], "ticket-run")

    def test_preflight_and_complete_markers_are_ignored(self):
        self.marker("preflight-s-1", state="running", phase="preflight", heartbeat=iso(0))
        self.marker("STO-41", state="complete", phase="complete", heartbeat=iso(5))
        self.assertEqual(self.items(), [])

    def test_unreadable_markers_are_skipped(self):
        self.runs.mkdir(parents=True)
        (self.runs / "STO-1.json").write_text("{half", encoding="utf-8")
        (self.runs / "STO-2.json").write_text("[1, 2]", encoding="utf-8")
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat="not a time")
        self.assertEqual(self.only()["resume"], "/notion-dev:ticket STO-42")

    def test_no_runs_directory_is_empty(self):
        self.assertEqual(carlos.inflight(self.repo), {"items": []})
        self.assertFalse((self.repo / ".claude/notion-dev").exists(), "inflight must not create directories")

    def test_reads_the_primary_from_a_worktree(self):
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(5))
        inside = self.worktree("STO-42")
        self.assertEqual(carlos.inflight(carlos.main_root(inside))["items"][0]["ticket"], "STO-42")

    def test_worktree_paths_are_forward_slashed(self):
        self.worktree("STO-50", slug="odd-name")
        item = self.only()
        self.assertNotIn("\\", item["path"])
        self.assertNotIn("\n", item["label"])

    def test_cli_prints_the_json(self):
        self.marker("STO-42", state="stopped", phase="implementation", heartbeat=iso(5))
        done = subprocess.run([sys.executable, str(SCRIPTS / "carlos.py"), "inflight"], cwd=str(self.repo),
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["items"][0]["resume"], "/notion-dev:ticket STO-42")


if __name__ == "__main__":
    unittest.main()
