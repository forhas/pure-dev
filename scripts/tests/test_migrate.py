"""`migrate.py`: a notion-dev 3.x project to 4.0.0 — the config, Carlos's state and its leftovers.

Fixtures are SYNTHETIC: invented project, people and items.
"""
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "plugins/notion-dev/scripts"
FIXTURES = ROOT / "scripts/fixtures/migrate"
sys.path.insert(0, str(SCRIPTS))
import card
import migrate
import setup_project
import workflow
from runtime import Invalid

SCHEMA = json.loads((ROOT / "plugins/notion-dev/schema/notion-dev.config.schema.json").read_text(encoding="utf-8"))
LINE = "this project's config is from notion-dev 3.x: run /notion-dev:setup to migrate"
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}


def old_config():
    return json.loads((FIXTURES / "config-3.6.1.json").read_text(encoding="utf-8"))


def errors(value, rule, where="config"):
    """The JSON-schema keywords the config schema uses; there is no validator in the standard library."""
    if "$ref" in rule:
        rule = SCHEMA["definitions"][rule["$ref"].rsplit("/", 1)[1]]
    found = []
    kind = rule.get("type")
    if kind and (not isinstance(value, TYPES[kind]) or (kind != "boolean" and isinstance(value, bool))):
        return [where + " is not a " + kind]
    if "enum" in rule and value not in rule["enum"]:
        found.append(where + " is not one of the enum")
    if isinstance(value, str):
        if "pattern" in rule and not re.search(rule["pattern"], value):
            found.append(where + " does not match the pattern")
        if len(value) < rule.get("minLength", 0):
            found.append(where + " is too short")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < rule.get("minimum", value):
            found.append(where + " is below the minimum")
    if isinstance(value, list):
        for index, item in enumerate(value):
            found += errors(item, rule.get("items", {}), "%s[%d]" % (where, index))
    if isinstance(value, dict):
        found += [where + " lacks " + key for key in rule.get("required", ()) if key not in value]
        declared = rule.get("properties", {})
        extra = rule.get("additionalProperties", True)
        for key, item in value.items():
            if key in declared:
                found += errors(item, declared[key], where + "." + key)
            elif extra is False:
                found.append(where + " does not allow " + key)
            elif isinstance(extra, dict):
                found += errors(item, extra, where + "." + key)
    return found


class MigrateConfigTests(unittest.TestCase):
    def test_the_old_config_is_invalid_and_the_migrated_one_is_valid(self):
        self.assertTrue(errors(old_config(), SCHEMA), "the validator must reject the 3.x config")
        new, _ = migrate.migrate_config(old_config())
        # The tickets move next, with `import_notion.py`; everything else already fits.
        self.assertEqual(errors(new, SCHEMA), ["config lacks tickets", "config does not allow ticketSystem"])
        new = setup_project.moved_config(new, {"repo": "dana/shop", "owner": "dana", "delivers": False})
        self.assertEqual(errors(new, SCHEMA), [])

    def test_keys_are_moved_and_dropped(self):
        old = old_config()
        new, changes = migrate.migrate_config(old)
        self.assertEqual(new["sources"], old["carlos"]["sources"])
        self.assertEqual(new["priorityOrder"], old["carlos"]["priorityOrder"])
        self.assertEqual(new["models"], {"record": {"effort": "low"}})
        self.assertNotIn("carlos", new)
        for key in ("draftsDir", "policyFile", "stateBranch"):
            self.assertNotIn(key, json.dumps(new))
            self.assertTrue([c for c in changes if key in c], key)
        self.assertIn("carlos", old, "the input is not modified")

    def test_an_existing_top_level_key_wins_and_the_conflict_is_reported(self):
        old = old_config()
        old["sources"] = [{"name": "kept", "rank": 1, "read": "true"}]
        old["priorityOrder"] = ["kept first"]
        new, changes = migrate.migrate_config(old)
        self.assertEqual([s["name"] for s in new["sources"]], ["kept"])
        self.assertEqual(new["priorityOrder"], ["kept first"])
        conflicts = [c for c in changes if c.startswith("conflict")]
        self.assertEqual(len(conflicts), 2, changes)
        self.assertIn("harbor mail", conflicts[0])

    def test_an_emptied_models_block_is_dropped(self):
        old = old_config()
        del old["models"]["record"]
        self.assertNotIn("models", migrate.migrate_config(old)[0])

    def test_a_current_config_is_unchanged(self):
        new, _ = migrate.migrate_config(old_config())
        self.assertEqual(migrate.migrate_config(new), (new, []))
        self.assertFalse(migrate.is_old(new))

    def test_a_models_role_alone_marks_the_config_as_old(self):
        self.assertTrue(migrate.is_old({"models": {"carlos": {}}}))
        self.assertTrue(migrate.is_old({"carlos": {}}))


class CarlosItemsTests(unittest.TestCase):
    def test_unchecked_follow_ups_and_open_items_only(self):
        items = migrate.carlos_items((FIXTURES / "MEMORY.md").read_text(encoding="utf-8"))
        self.assertEqual(items, [
            {"kind": "follow-up", "due": "2031-03-04", "text": 'ask Imre about the "beacon" export',
             "source": "mail 2031-03-01"},
            {"kind": "follow-up", "due": "2031-04-10", "text": "check the sandbox quota and report it to Imre",
             "source": "ZZQ-12"},
            {"kind": "open-item", "due": None, "text": "decide whether the old importer stays", "source": "ZZQ-7"},
            {"kind": "open-item", "due": None, "text": "the dashboard colours are unsettled", "source": None}])

    def test_crlf_state_reads_the_same(self):
        text = (FIXTURES / "MEMORY.md").read_text(encoding="utf-8")
        self.assertEqual(migrate.carlos_items(text.replace("\n", "\r\n")), migrate.carlos_items(text))


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          check=True, capture_output=True, encoding="utf-8").stdout


class Project(unittest.TestCase):
    """A repository as 3.6.x left it: the config, the state worktree on its orphan branch, the exclude line."""

    def setUp(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(base), ignore_errors=True)
        self.remote, self.root = base / "remote.git", base / "lantern"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True, capture_output=True)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True)
        git(self.root, "remote", "add", "origin", str(self.remote))
        git(self.root, "config", "user.name", "t")
        git(self.root, "config", "user.email", "t@example.com")
        (self.root / ".claude").mkdir()
        self.config = self.root / ".claude/notion-dev.config.json"
        shutil.copyfile(str(FIXTURES / "config-3.6.1.json"), str(self.config))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "base")
        self.state = self.root / ".claude/agent-memory/carlos"
        git(self.root, "worktree", "add", "-q", "--detach", str(self.state))
        git(self.state, "checkout", "-q", "--orphan", "carlos-state")
        git(self.state, "rm", "-rfq", ".")
        shutil.copyfile(str(FIXTURES / "MEMORY.md"), str(self.state / "MEMORY.md"))
        git(self.state, "add", "MEMORY.md")
        git(self.state, "commit", "-qm", "carlos: state")
        git(self.state, "push", "-q", "-u", "origin", "carlos-state")
        self.exclude = self.root / ".git/info/exclude"
        self.exclude.write_text("# mine\n*.tmp\n/.claude/agent-memory/carlos/\n", encoding="utf-8")

    def cli(self, *args, code=0):
        done = subprocess.run([sys.executable, str(SCRIPTS / "migrate.py"), args[0], "--root", str(self.root),
                               *args[1:]], capture_output=True)
        self.assertEqual(done.returncode, code, done.stderr.decode("utf-8", "replace"))
        self.assertNotIn(b"\r", done.stdout)
        return done.stdout.decode("utf-8"), done.stderr.decode("utf-8")


class CliTests(Project):
    def test_plan_reports_and_writes_nothing(self):
        before = self.config.read_bytes()
        plan = json.loads(self.cli("plan")[0])
        self.assertTrue(plan["needed"])
        self.assertTrue(plan["changes"])
        self.assertEqual(plan["project"], "lantern")
        self.assertEqual(len(plan["items"]), 4)
        self.assertEqual(plan["items"][0]["note"],
                         "cs add 'ask Imre about the \"beacon\" export' --due 2031-03-04")
        self.assertNotIn("--due", plan["items"][2]["note"])
        self.assertFalse([item for item in plan["items"] if "--project" in item["note"]])
        self.assertEqual(plan["items"][2]["ticket"], '/notion-dev:new "decide whether the old importer stays"')
        self.assertEqual(plan["duplicate_sources"], ["git history", "epic briefs"])
        self.assertEqual(Path(plan["worktree"]).resolve(), self.state.resolve())
        self.assertEqual((plan["branch"], plan["remote_branch"], plan["unpushed"], plan["exclude"]),
                         (True, True, 0, True))
        self.assertEqual(self.config.read_bytes(), before)

    def test_plan_reads_the_branch_when_the_worktree_is_gone(self):
        git(self.root, "worktree", "remove", str(self.state))
        plan = json.loads(self.cli("plan")[0])
        self.assertIsNone(plan["worktree"])
        self.assertEqual(len(plan["items"]), 4)

    def test_apply_config_writes_the_migrated_config_with_lf(self):
        self.assertTrue(json.loads(self.cli("apply-config")[0])["written"])
        data = self.config.read_bytes()
        self.assertNotIn(b"\r", data)
        self.assertEqual(json.loads(data.decode("utf-8")), migrate.migrate_config(old_config())[0])
        self.assertFalse(json.loads(self.cli("apply-config")[0])["written"])
        self.assertFalse(json.loads(self.cli("plan")[0])["needed"])

    def test_drop_sources_removes_the_named_ones(self):
        self.cli("apply-config")
        self.cli("drop-sources", "--name", "git history", "--name", "epic briefs")
        names = [s["name"] for s in json.loads(self.config.read_text(encoding="utf-8"))["sources"]]
        self.assertEqual(names, ["harbor mail"])
        self.cli("drop-sources", "--name", "nobody", code=2)

    def test_unexclude_keeps_the_line_while_the_worktree_exists(self):
        self.assertIn("worktree", self.cli("unexclude", code=2)[1])
        self.assertIn("agent-memory", self.exclude.read_text(encoding="utf-8"))
        git(self.root, "worktree", "remove", str(self.state))
        self.cli("unexclude")
        self.assertEqual(self.exclude.read_bytes(), b"# mine\n*.tmp\n")

    def test_check_stops_a_3x_config_and_then_one_in_notion(self):
        self.assertEqual(setup_project.check(self.root), LINE)
        self.cli("apply-config")
        self.assertEqual(setup_project.check(self.root), setup_project.STILL_IN_NOTION)


def step_four(main):
    """The commands `/notion-dev:setup` gives for the state, as argument lists for this fixture."""
    text = (ROOT / "plugins/notion-dev/references/setup-3x.md").read_text(encoding="utf-8")
    step = text.split("\n4. **State.**")[1].split("\n5. **Exclude line.**")[0]
    found = {}
    for block in re.findall(r"```bash\n(.*?)```", step, re.S):
        commands = [shlex.split(part.replace("<main>", main.as_posix()))
                    for part in block.strip().split(" && ")]
        found["commit" if "commit" in commands[-1] else commands[0][3] + " " + commands[0][4]] = commands
    return found


class DirtyWorktreeTests(Project):
    """Carlos left uncommitted notes: the plain removal refuses, committing them clears the way."""

    def run_commands(self, commands):
        return [subprocess.run(command, capture_output=True, encoding="utf-8") for command in commands]

    def test_plan_reports_the_uncommitted_state(self):
        self.assertEqual(json.loads(self.cli("plan")[0])["dirty"], [])
        with open(str(self.state / "MEMORY.md"), "a", encoding="utf-8") as stream:
            stream.write("- a late note\n")
        (self.state / "draft.md").write_text("draft\n", encoding="utf-8")
        dirty = json.loads(self.cli("plan")[0])["dirty"]
        self.assertEqual(sorted(line.split()[-1] for line in dirty), ["MEMORY.md", "draft.md"])

    def test_the_setup_commands_commit_the_edit_then_remove_the_worktree(self):
        commands = step_four(self.root)
        self.assertFalse([word for block in commands.values() for command in block for word in command
                          if word in ("--force", "-f") and "worktree" in command])
        with open(str(self.state / "MEMORY.md"), "a", encoding="utf-8") as stream:
            stream.write("- a late note\n")
        (self.state / "draft.md").write_text("draft\n", encoding="utf-8")
        refused = self.run_commands(commands["worktree remove"])[0]
        self.assertNotEqual(refused.returncode, 0, "uncommitted notes must block the removal")
        self.assertTrue(self.state.is_dir())
        for done in self.run_commands(commands["commit"]):
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(self.cli("plan")[0])["unpushed"], 1)
        removed = self.run_commands(commands["worktree remove"])[0]
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertFalse(self.state.exists())
        self.assertIn("- a late note", git(self.root, "show", "carlos-state:MEMORY.md"))
        self.assertIn("draft", git(self.root, "show", "carlos-state:draft.md"))


class RemoteQueryTests(Project):
    """`ls-remote` goes to the network, so `plan` asks only when there is 3.x state to report."""

    def asked(self):
        calls = []
        real = card.git

        def spy(args, *rest, **named):
            calls.append(args[0])
            return real(args, *rest, **named)

        with mock.patch.object(card, "git", spy):
            result = migrate.plan(self.root)
        return "ls-remote" in calls, result["remote_branch"]

    def test_a_3x_project_is_asked(self):
        self.assertEqual(self.asked(), (True, True))

    def test_a_migrated_project_with_no_state_is_not_asked(self):
        self.cli("apply-config")
        git(self.root, "worktree", "remove", str(self.state))
        git(self.root, "branch", "-qD", "carlos-state")
        git(self.root, "update-ref", "-d", "refs/remotes/origin/carlos-state")
        self.assertEqual(self.asked(), (False, False))

    def test_leftover_state_alone_is_asked(self):
        self.cli("apply-config")
        self.assertEqual(self.asked(), (True, True))


class GitEnvTests(unittest.TestCase):
    def test_git_never_opens_a_credential_window(self):
        with mock.patch.object(card.subprocess, "run", side_effect=OSError("stop")) as run:
            card.git(["status"], ".")
        self.assertEqual(run.call_args[1]["env"]["GCM_INTERACTIVE"], "never")

    def test_the_capped_runner_never_opens_one_either(self):
        with mock.patch.object(card.subprocess, "Popen", side_effect=OSError("stop")) as popen:
            with self.assertRaises(OSError):
                card.run_capped(["git", "fetch"], ".", 1)
        self.assertEqual(popen.call_args[1]["env"]["GCM_INTERACTIVE"], "never")


class LoadPointTests(Project):
    def test_preflight_stops_with_the_migrate_line(self):
        with self.assertRaisesRegex(Invalid, re.escape(LINE)):
            workflow.preflight(self.root, "s1")

    def test_the_coordinator_start_stops_with_the_migrate_line(self):
        done = subprocess.run([sys.executable, str(SCRIPTS / "coordinator.py"), "start", "--project",
                               str(self.root), "--epic", "ZZQ-1", "--session", "s1"], capture_output=True, encoding="utf-8")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(LINE, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
