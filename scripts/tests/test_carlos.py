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


if __name__ == "__main__":
    unittest.main()
