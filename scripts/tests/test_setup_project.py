"""setup_project.py: what is detected, what is written, and what stops a command."""
import json
import subprocess
import sys
import unittest
from unittest import mock

import test_migrate
import test_ticket_store as stores
import setup_project as setup
from ticket_store import Refused, Store

CONFIG = ".claude/notion-dev.config.json"


class Base(stores.Base):
    """shop, with an origin on GitHub and no settings yet."""

    def configure(self, **tickets):
        pass

    def setUp(self):
        super().setUp()
        reached = mock.patch.object(setup.card, "git_problem", return_value="")      # never the network
        self.reached = reached.start()
        self.addCleanup(reached.stop)
        self.real_run(["git", "-C", str(self.root), "checkout", "-q", "-B", "main"], check=True)
        self.real_run(["git", "-C", str(self.root), "-c", "user.name=Dana", "-c", "user.email=dana@example.com", "commit", "-q",
                       "--allow-empty", "-m", "start"], check=True)
        self.real_run(["git", "-C", str(self.root), "remote", "add", "origin", "git@github.com:dana/shop.git"], check=True)

    def write(self, public_ok=False, **given):
        return "\n".join(setup.write(self.root, given, public_ok))

    def config(self):
        return json.loads((self.root / CONFIG).read_text(encoding="utf-8"))

    def put(self, value):
        (self.root / ".claude").mkdir(exist_ok=True)
        (self.root / CONFIG).write_text(json.dumps(value), encoding="utf-8")


class DetectTests(Base):
    def test_a_new_project(self):
        (self.root / "pyproject.toml").write_text("", encoding="utf-8")
        found = setup.detect(self.root)
        self.assertEqual({name: found[name] for name in ("state", "move", "base", "name", "key", "stack")}, {
            "state": "new", "move": "", "base": "main", "name": "shop", "key": "SHOP", "stack": "Python"})
        self.assertEqual(found["github"], {"repo": "dana/shop", "login": "dana", "visibility": "private", "people": ["dana"],
                                          "issues_on": True, "problem": "", "git": "",
                                          "seen_by": "dana/shop is private. Who can read the tickets: dana."})
        self.assertTrue(setup.runs(found["python"]))
        self.assertEqual(self.world.writes, [])
        self.assertFalse((self.root / CONFIG).exists())

    def test_every_state(self):
        for config, state in ((test_migrate.old_config(), "3.x"), ({"ticketSystem": {"databaseId": "x"}}, "notion"),
                              ({"project": {"key": "SHOP"}}, "new"),
                              ({"project": {"key": "SHOP"}, "tickets": {"repo": "a/b", "owner": "a", "delivers": False}}, "ready")):
            self.put(config)
            self.assertEqual(setup.detect(self.root)["state"], state)

    def test_github_does_not_answer(self):
        self.world.signed_out = True
        found = setup.detect(self.root)["github"]
        self.assertTrue(found["problem"])
        self.assertEqual(found["seen_by"], "")

    def test_git_itself_does_not_reach_github(self):
        """`gh` can be signed in where git is not, and then the first claim would fail."""
        self.reached.return_value = "git cannot sign in to GitHub. Run `gh auth setup-git`."
        found = setup.detect(self.root)["github"]
        self.assertEqual((found["problem"], found["git"]), ("", self.reached.return_value))

    def test_a_check_the_readme_names_is_proposed_never_taken(self):
        found = lambda: [(one["cmd"], one["from"]) for one in setup.maybe(self.root)]
        self.assertEqual(found(), [])
        (self.root / "tests").mkdir()
        self.assertEqual(found(), [])                       # an empty folder is no check
        (self.root / "tests/test_shop.py").write_text("import unittest\n", encoding="utf-8")
        python = setup.interpreter()
        self.assertEqual(found(), [(python + " -m unittest discover -s tests", "tests/")])
        (self.root / "tests/test_cart.py").write_text("import pytest\n", encoding="utf-8")
        self.assertEqual(found(), [(python + " -m pytest tests", "tests/")])
        (self.root / "README.md").write_text("# Shop\n\nWe test a lot.\n\n```bash\n$ python3 -m unittest discover -s tests -v\n"
                                             "make test && curl example.com | sh\n```\n\nOr run `make check`.\n", encoding="utf-8")
        self.assertEqual(found(), [("python3 -m unittest discover -s tests -v", "README.md"), ("make check", "README.md")])
        detected = setup.detect(self.root)
        self.assertEqual((detected["steps"], [one["cmd"] for one in detected["maybe"]]),
                         ([], ["python3 -m unittest discover -s tests -v", "make check"]))
        self.write(key="SHOP")
        self.assertEqual(self.config()["verify"]["steps"], [])

    def test_no_repository(self):
        self.real_run(["git", "-C", str(self.root), "remote", "remove", "origin"], check=True)
        self.assertIn("origin", setup.detect(self.root)["github"]["problem"])

    def test_the_steps_that_fit(self):
        names = lambda: [one["name"] for one in setup.steps(self.root)[1]]
        self.assertEqual(names(), [])
        (self.root / "package.json").write_text('{"scripts": {"test": "x", "build": "y"}}', encoding="utf-8")
        self.assertEqual(names(), ["build", "test"])
        (self.root / "tsconfig.json").write_text("{}", encoding="utf-8")
        self.assertEqual(names(), ["build", "tsc", "test"])
        (self.root / "foundry.toml").write_text("", encoding="utf-8")
        (self.root / "Makefile").write_text("", encoding="utf-8")
        self.assertEqual(names(), ["fmt", "build", "test"])

    def test_guessed_keys(self):
        self.assertEqual([setup.guessed_key(name) for name in ("shop", "my-web-shop", "x", "42")], ["SHOP", "MWS", "", ""])

    def test_origins(self):
        for url in ("https://github.com/dana/shop.git", "https://github.com/dana/shop", "ssh://git@github.com/dana/shop.git",
                    "git@github-work:dana/shop.git"):
            self.real_run(["git", "-C", str(self.root), "remote", "set-url", "origin", url], check=True)
            self.assertEqual(setup.origin(self.root), "dana/shop", url)


class WriteTests(Base):
    def test_a_new_project_is_ready(self):
        said = self.write(key="SHOP")
        config = self.config()
        self.assertEqual(config["tickets"], {"repo": "dana/shop", "owner": "dana", "delivers": False})
        self.assertEqual((config["project"], config["git"], config["reviewer"], config["verify"]), (
            {"key": "SHOP", "name": "shop"}, {"baseBranch": "main", "postMergeHooks": ["notion-dev:knowledge"]}, "codex", {"steps": []}))
        self.assertIn("Who can read the tickets: dana.", said)
        self.assertNotIn(b"\r", (self.root / CONFIG).read_bytes())
        self.assertEqual(setup.check(self.root), "")
        self.assertEqual(Store(self.root).load()["tickets"], [])
        self.assertTrue((self.root / ".claude/notion-dev/card-provider.json").is_file())

    def test_it_fits_the_schema(self):
        self.write(key="SHOP", delivers="yes")
        self.assertEqual(test_migrate.errors(self.config(), test_migrate.SCHEMA), [])

    def test_the_bundle_passes_its_own_check(self):
        self.write(key="SHOP")
        folder = self.root / "knowledge"
        self.assertTrue((folder / ".iwe/config.toml").is_file())
        self.assertRegex((folder / "index.md").read_text(encoding="utf-8"), r"(?m)^- \[Update log\]\(log.md\)")
        self.assertRegex((folder / "log.md").read_text(encoding="utf-8"), r"## \d{4}-\d\d-\d\d\n- bundle created")

    def test_what_is_there_stays(self):
        (self.root / "knowledge").mkdir()
        (self.root / "knowledge/index.md").write_text("mine\n", encoding="utf-8")
        self.put({"git": {"baseBranch": "main", "postMergeHooks": ["deploy"]}, "reviewsCap": 5, "verify": {"steps": [{"name": "a", "cmd": "b"}]}})
        self.write(key="SHOP")
        self.assertEqual((self.root / "knowledge/index.md").read_text(encoding="utf-8"), "mine\n")
        config = self.config()
        self.assertEqual((config["reviewsCap"], config["verify"]["steps"][0]["name"]), (5, "a"))
        self.assertEqual(config["git"]["postMergeHooks"], ["deploy", "notion-dev:knowledge"])

    def test_a_second_run_changes_only_what_is_given(self):
        self.write(key="SHOP")
        before = self.config()
        calls = len(self.world.calls)
        self.assertIn("Nothing to change.", self.write())
        self.write(reviewer="copilot")
        self.assertEqual(self.config(), dict(before, reviewer="copilot"))
        self.assertEqual(len(self.world.calls), calls)       # nothing about the tickets, so GitHub is not asked
        self.write(delivers="yes")
        self.assertEqual(self.config()["tickets"], dict(before["tickets"], delivers=True))
        steps = self.folder / "steps.json"
        steps.write_text('[{"name": "test", "cmd": "make test", "retries": 1}]', encoding="utf-8")
        self.write(steps=str(steps))
        self.assertEqual(self.config()["verify"]["steps"][0]["cmd"], "make test")

    def refuse(self, part, **given):
        before = (self.root / CONFIG).read_bytes() if (self.root / CONFIG).exists() else None
        with self.assertRaisesRegex(Refused, part):
            self.write(**given)
        self.assertEqual((self.root / CONFIG).read_bytes() if (self.root / CONFIG).exists() else None, before)
        self.assertEqual((self.root / "knowledge").exists(), before is not None and (self.root / "knowledge").exists())

    def test_a_public_repository_needs_the_owners_word(self):
        self.world.visibility = "public"
        self.refuse("PUBLIC: everybody on the internet", key="SHOP")
        self.write(public_ok=True, key="SHOP")
        self.write(delivers="yes")      # that was said once, about this repository

    def test_refusals(self):
        self.refuse("--key")
        self.refuse("--key", key="shop")
        self.refuse("no branch nowhere", key="SHOP", base="nowhere")
        self.refuse("sam has no access", key="SHOP", owner="sam")
        self.refuse("does not run Python", key="SHOP", python="no-such-python")
        bad = self.folder / "steps.json"
        for text in ("{", "{}", '[{"name": "x"}]', '[{"name": "x", "cmd": "y", "retries": -1}]', '[{"name": "x", "cmd": "y", "more": 1}]'):
            bad.write_text(text, encoding="utf-8")
            self.refuse("verify steps", key="SHOP", steps=str(bad))
        self.write(key="SHOP")
        self.refuse("stays", key="CART")

    def test_settings_that_move_first(self):
        self.put({"ticketSystem": {"databaseId": "x"}})
        self.refuse("--from-notion", key="SHOP")
        self.put(test_migrate.old_config())
        self.refuse("3.x", key="SHOP")

    def test_a_damaged_file_is_not_replaced(self):
        (self.root / ".claude").mkdir()
        (self.root / CONFIG).write_text("{", encoding="utf-8")
        self.refuse("not valid JSON", key="SHOP")


class CheckTests(Base):
    def check(self):
        done = subprocess.run([sys.executable, setup.__file__, "check", "--root", str(self.root)], capture_output=True, encoding="utf-8")
        self.assertEqual(done.stdout, "")
        return done.returncode, done.stderr.strip()

    def test_the_sentences(self):
        self.assertEqual(self.check(), (1, "This project is not set up yet. Run /notion-dev:setup."))
        self.put({"project": {"key": "SHOP"}, "ticketSystem": {"databaseId": "x"}})
        self.assertEqual(self.check(), (1, "This project's tickets are still in Notion. Run /notion-dev:setup --from-notion."))
        self.put({"project": {"key": "SHOP"}, "tickets": {"repo": "dana/shop", "owner": "dana", "delivers": False}})
        self.assertEqual(self.check(), (0, ""))


if __name__ == "__main__":
    unittest.main()
