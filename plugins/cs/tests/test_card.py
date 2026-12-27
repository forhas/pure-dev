import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from cs_tool import card, cli, opener, projects, server, store, topics
from tests.base import ROOT, HomeCase

FIXTURE = ROOT / "tests" / "fixtures" / "card-basic.json"
NOW = 1_800_000_000.0
DAY = 86400


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


def can_symlink():
    """Windows needs a privilege to make symlinks."""
    with tempfile.TemporaryDirectory() as folder:
        try:
            os.symlink(folder, os.path.join(folder, "link"), target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError):
            return False
    return True


class RepoCase(HomeCase):
    def setUp(self):
        super().setUp()
        projects._cache.clear()
        self.addCleanup(projects._cache.clear)

    def repo(self, name="demo"):
        path = self.tmp / name
        path.mkdir(parents=True)
        git("init", "-q", cwd=path)
        git("commit", "-q", "--allow-empty", "-m", "first", cwd=path)
        return projects.main_checkout(str(path))

    def provider(self, root, body="", argv=None):
        """A fake provider. `body` is Python that runs after `args` is saved; default: print the fixture."""
        script = self.tmp / ("provider-%s.py" % Path(root).name)
        body = body or "sys.stdout.buffer.write(open(%r, 'rb').read())" % str(FIXTURE)
        script.write_text("import json, sys\nopen(%r, 'w').write(json.dumps(sys.argv[1:]))\n%s\n"
                          % (str(self.tmp / "args.json"), body), encoding="utf-8")
        folder = Path(root) / ".claude" / "notion-dev"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "card-provider.json").write_text(
            json.dumps({"version": 1, "argv": argv or [sys.executable, str(script)], "written": "x"}),
            encoding="utf-8")

    def add(self, sid, **fields):
        store.update(sid, lambda _: dict(store.new_record(sid), **fields))


class RunProviderTest(RepoCase):
    def test_the_fixture_is_returned_and_the_arguments_are_passed(self):
        root = self.repo()
        self.provider(root)
        result = card.run_provider(root, "2026-12-20T09:00:00Z")
        self.assertEqual(result, json.loads(FIXTURE.read_text(encoding="utf-8")))
        self.assertEqual(json.loads((self.tmp / "args.json").read_text()),
                         ["--since", "2026-12-20T09:00:00Z", "--root", root])

    def test_missing_provider_is_no_card(self):
        root = self.repo()
        self.assertFalse(card.has_provider(root))
        self.assertIsNone(card.run_provider(root, "x"))

    def test_failures_are_reasons(self):
        root = self.repo()
        cases = (("sys.stderr.write('boom\\n'); sys.exit(3)", "exit code 3: boom"),
                 ("print('{nope')", "invalid JSON"),
                 ("print(json.dumps({'version': 2}))", "unsupported card version"),
                 ("print(json.dumps({'version': 1, 'sections': [{}], 'actions': []}))", "invalid card"),
                 ("sys.stdout.buffer.write(b'\\xff')", "invalid JSON"))
        for body, reason in cases:
            self.provider(root, body)
            self.assertIn(reason, card.run_provider(root, "x")["error"], body)

    def test_timeout_kills_the_child(self):
        root = self.repo()
        mark = self.tmp / "late"
        self.provider(root, "import time; time.sleep(2); open(%r, 'w')" % str(mark))
        with mock.patch("cs_tool.card.TIMEOUT", 0.5):
            self.assertIn("timed out", card.run_provider(root, "x")["error"])
        time.sleep(2.2)
        self.assertFalse(mark.exists())

    def prompted(self, root, prompt):
        data = {"version": 1, "sections": [], "actions": [{"label": "Go", "prompt": prompt}]}
        self.provider(root, "print(%r)" % json.dumps(data))
        return card.run_provider(root, "x")

    def assert_refused(self, prompt):
        self.assertEqual(self.prompted(self.repo(), prompt), {"error": "invalid card"})

    def test_a_prompt_that_reads_as_an_option_is_refused(self):
        self.assert_refused("--mcp-config=x.json")

    def test_a_prompt_with_a_double_quote_is_refused(self):
        self.assert_refused('x" & calc & "y')

    def test_a_prompt_with_a_percent_sign_is_refused(self):
        self.assert_refused("say %PATH%")

    def test_a_prompt_with_a_control_character_is_refused(self):
        self.assert_refused("one\ntwo")

    def test_a_prompt_over_500_characters_is_refused(self):
        self.assert_refused("x" * 501)

    def test_a_prompt_with_a_cmd_metacharacter_or_other_character_is_refused(self):
        root = self.repo()
        for prompt in ("x&calc", "a|b", "a^b", "a<b", "a`b", "caf\u00e9", "status\n", " x", ""):
            self.assertEqual(self.prompted(root, prompt), {"error": "invalid card"}, repr(prompt))

    def test_the_status_prompt_passes(self):
        root = self.repo()
        for prompt in ("/notion-dev:status", "/notion-dev:status 2026-12-20", "x" * 500):
            result = self.prompted(root, prompt)
            self.assertEqual(result["actions"][0]["prompt"], prompt)

    def test_bad_provider_file_and_missing_program(self):
        root = self.repo()
        self.provider(root, argv="python card.py")
        self.assertIn("card-provider.json", card.run_provider(root, "x")["error"])
        self.provider(root, argv=[str(self.tmp / "no-such-program")])
        self.assertIn("error", card.run_provider(root, "x"))


    def test_a_provider_file_tracked_by_git_is_not_run(self):
        root = self.repo()
        self.provider(root)
        git("add", "-f", ".claude/notion-dev/card-provider.json", cwd=root)
        self.assertEqual(card.run_provider(root, "x"), {"error": "card-provider.json is tracked by git"})
        self.assertFalse((self.tmp / "args.json").exists())

    @unittest.skipUnless(can_symlink(), "symlinks")
    def test_a_provider_behind_a_symlinked_directory_is_not_run(self):
        for link in (".claude", os.path.join(".claude", "notion-dev")):
            root = self.repo("linked-%d" % len(link))
            self.provider(root)
            path, payload = Path(root) / link, Path(root) / "payload"
            path.rename(payload)
            os.symlink(os.path.relpath(payload, path.parent), path, target_is_directory=True)
            git("add", "-f", ".claude", "payload", cwd=root)
            self.assertEqual(card.run_provider(root, "x"), {"error": "card-provider.json path contains a symlink"}, link)
            self.assertFalse((self.tmp / "args.json").exists(), link)

    @unittest.skipUnless(can_symlink(), "symlinks")
    def test_a_symlinked_provider_file_is_not_run(self):
        root = self.repo()
        self.provider(root)
        pointer = Path(root) / ".claude" / "notion-dev" / "card-provider.json"
        pointer.rename(Path(root) / "payload.json")
        os.symlink(Path(root) / "payload.json", pointer)
        self.assertEqual(card.run_provider(root, "x"), {"error": "card-provider.json path contains a symlink"})
        self.assertFalse((self.tmp / "args.json").exists())

    def test_a_script_that_is_gone_says_how_to_republish_it(self):
        root = self.repo()
        self.provider(root, argv=[sys.executable, str(self.tmp / "old-version" / "card.py")])
        self.assertEqual(card.run_provider(root, "x")["error"], "the provider's plugin version is gone; "
                         "start a Claude Code session in demo to republish it")


class ProjectTest(RepoCase):
    def test_a_worktree_folder_belongs_to_the_main_checkout(self):
        root = self.repo()
        tree = self.tmp / "demo-worktrees" / "demo-X-1"
        git("worktree", "add", "-q", str(tree), cwd=root)
        (tree / "sub").mkdir()
        self.assertEqual(projects.main_checkout(str(tree / "sub")), root)
        self.add("a", cwd=str(tree), repo_root=root)
        view = topics.view(store.load("a"), {})
        self.assertEqual((view["project_path"], view["project"], view["worktree"]), (root, "demo", "X-1"))
        git("worktree", "remove", str(tree), cwd=root)
        self.assertEqual(topics.view(store.load("a"), {})["project_path"], root)  # by repo_root

    def test_no_repository_or_no_folder_is_no_project(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        self.assertEqual(projects.main_checkout(str(plain)), "")
        self.assertEqual(projects.main_checkout(str(self.tmp / "gone")), "")
        self.assertEqual(projects.main_checkout(""), "")


class VisitTest(HomeCase):
    def iso(self, seconds):
        return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def test_first_visit_is_seven_days_and_a_new_one_needs_two_hours(self):
        self.assertEqual(projects.visit("/p", NOW), self.iso(NOW - 7 * DAY))
        for later in (60, 7000, 14000):  # each within 2 h of the render before it
            self.assertEqual(projects.visit("/p", NOW + later), self.iso(NOW - 7 * DAY), later)
        self.assertEqual(projects.visit("/p", NOW + 14000 + 7201), self.iso(NOW))
        self.assertEqual(projects.visit("/p", NOW + 14000 + 7300), self.iso(NOW))
        self.assertEqual(projects.visit("/other", NOW), self.iso(NOW - 7 * DAY))

    def test_mark_seen_starts_a_visit_at_once(self):
        projects.visit("/p", NOW)
        self.assertEqual(projects.mark_seen("/p", NOW + 60), self.iso(NOW))
        self.assertEqual(projects.visit("/p", NOW + 120), self.iso(NOW))

    def test_a_damaged_file_starts_over(self):
        store.home().mkdir(parents=True)
        (store.home() / "projects.json").write_text('{"/p": 5', encoding="utf-8")
        self.assertEqual(projects.visit("/p", NOW), self.iso(NOW - 7 * DAY))


class NoteTest(RepoCase):
    TODAY = date(2026, 12, 27)

    def note(self, due, project=""):
        return topics.view(store.add_note("pay it", due=due, project=project), {}, self.TODAY)

    def test_before_the_due_date_waits_and_on_or_after_needs_you(self):
        v = self.note("2026-12-28")
        self.assertEqual((v["group"], v["person"], v["due_mark"]), ("other", "", "due 2026-12-28"))
        v = self.note("2026-12-27")
        self.assertEqual((v["group"], v["due_mark"]), ("you", "due today"))
        v = self.note("2026-12-20")
        self.assertEqual((v["group"], v["due_mark"]), ("you", "overdue since 2026-12-20"))
        v = self.note(None)
        self.assertEqual((v["group"], v["due_mark"]), ("you", ""))

    def test_a_note_keeps_its_project(self):
        root = self.repo()
        v = self.note(None, root)
        self.assertEqual((v["project_path"], v["project"]), (root, "demo"))

    def test_a_bad_date_is_refused(self):
        for bad in ("tomorrow", "2026-13-01", "20261227"):
            with self.assertRaises(ValueError):
                store.add_note("x", due=bad)

    def test_due_lists_seven_days_overdue_first(self):
        root = self.repo()
        for text, due in (("in eight", "2027-01-04"), ("in seven", "2027-01-03"), ("late", "2026-12-01"),
                          ("undated", None)):
            store.add_note(text, due=due, project=root)
        store.add_note("elsewhere", due="2026-12-27", project="/other")
        sections = card.cs_sections(root, "2026-12-20T00:00:00Z", store.all_records()[0], self.TODAY)
        due = next(s for s in sections if s["title"] == "Due")
        self.assertEqual([l["text"] for l in due["lines"]], ["overdue since 2026-12-01 · late",
                                                             "due 2027-01-03 · in seven"])
        self.assertEqual([l["tag"] for l in due["lines"]], ["warn", "fact"])

    def test_closed_topics_since_the_last_look(self):
        root = self.repo()
        self.add("old", cwd=root, repo_root=root, topic="Old one")
        self.add("new", cwd=root, repo_root=root, topic="New one")
        self.add("open", cwd=root, repo_root=root, topic="Still open")
        with mock.patch("time.time", return_value=NOW - 10 * DAY):
            store.change("old", state="done")
        with mock.patch("time.time", return_value=NOW):
            store.change("new", state="done")
        store.change("new", topic="New name")  # a later write does not move the closing time
        since = datetime.fromtimestamp(NOW - DAY, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        sections = card.cs_sections(root, since, store.all_records()[0], self.TODAY)
        closed = next(s for s in sections if s["title"] == "Closed topics")
        self.assertEqual([l["text"].split(" · ", 1)[1] for l in closed["lines"]], ["New name"])


class CliTest(RepoCase):
    def setUp(self):
        super().setUp()
        p = mock.patch("cs_tool.topics.runtime", return_value={})
        p.start()
        self.addCleanup(p.stop)

    def cs(self, *argv, cwd=None):
        out = io.StringIO()
        old = os.getcwd()
        os.chdir(cwd or self.tmp)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = cli.main(list(argv))
        finally:
            os.chdir(old)
        return code, out.getvalue()

    def notes(self):
        return {r["first_prompt"]: (r["due"], r["project"]) for r in store.all_records()[0]}

    def test_add_takes_the_project_of_the_folder_or_by_name(self):
        root = self.repo()
        self.cs("add", "inside", "--due", "2026-12-30", cwd=root)
        self.cs("add", "outside")
        self.cs("add", "named", "--project", "demo")
        self.assertEqual(self.notes(), {"inside": ("2026-12-30", root), "outside": ("", ""), "named": ("", root)})

    def test_add_takes_a_folder_of_a_project_cs_has_no_record_of(self):
        root = self.repo()
        inner = Path(root) / "inner"
        inner.mkdir()
        self.assertEqual(self.cs("add", "by folder", "--project", str(inner))[0], 0)
        self.assertEqual(self.cs("add", "x", "--project", str(self.tmp))[0], 2)  # a folder in no repository
        self.assertEqual(self.notes(), {"by folder": ("", root)})

    def test_add_refuses_a_bad_date_or_an_unknown_project(self):
        for argv in (("add", "x", "--due", "soon"), ("add", "x", "--project", "nope"), ("add", "x", "--due"),
                     ("add", "--due", "2026-12-30")):
            self.assertEqual(self.cs(*argv)[0], 2, argv)
        self.assertEqual(self.notes(), {})

    def test_card_prints_provider_and_cs_sections_and_counts_as_a_render(self):
        root = self.repo()
        self.provider(root)
        store.add_note("renew key", due=date.today().isoformat(), project=root)
        code, out = self.cs("card", cwd=root)
        self.assertEqual(code, 0, out)
        order = [out.index(t) for t in ("demo", "since ", "In flight", "STO-42 stopped", "Tickets",
                                        "tickets as of 2026-12-10 (stale)", "Sources", "! slack: timed out",
                                        "Due", "due today · renew key", "/notion-dev:status")]
        self.assertEqual(order, sorted(order))
        self.assertIn("last_render", json.loads((store.home() / "projects.json").read_text())[os.path.normcase(root)])

    def test_card_by_name_without_provider_and_with_a_failing_one(self):
        root = self.repo()
        store.add_note("x", project=root)
        code, out = self.cs("card", "demo")
        self.assertEqual(code, 1)
        self.assertIn("No card", out)
        self.assertNotIn("card unavailable", out)
        self.provider(root, "sys.exit(7)")
        code, out = self.cs("card", "demo")
        self.assertEqual(code, 1)
        self.assertIn("card unavailable: exit code 7", out)
        self.assertEqual(self.cs("card")[0], 1)  # not inside a repository
        self.assertEqual(self.cs("card", "nope")[0], 2)


class OpenerTest(HomeCase):
    def launch(self, where, rec):
        with mock.patch("cs_tool.opener.platform", return_value=where), \
                mock.patch("shutil.which", return_value="claude"), \
                mock.patch("cs_tool.opener._focus_helper"), \
                mock.patch("subprocess.CREATE_NEW_CONSOLE", 16, create=True), \
                mock.patch("subprocess.Popen") as popen, \
                mock.patch("cs_tool.opener._powershell") as shell, \
                mock.patch.dict("os.environ", {"WSL_DISTRO_NAME": "Ubuntu"}):
            ok, _ = opener.open_prompt(rec, "/notion-dev:status")
        return ok, popen, shell

    def test_windows_runs_claude_with_the_prompt_in_the_main_checkout(self):
        ok, popen, _ = self.launch("windows", str(self.tmp))
        self.assertTrue(ok)
        self.assertEqual(popen.call_args[0][0][-1], "& 'claude' '/notion-dev:status'")
        self.assertEqual(popen.call_args[1]["cwd"], str(self.tmp))

    def test_wsl_runs_claude_with_the_prompt_in_the_main_checkout(self):
        import base64
        ok, _, shell = self.launch("wsl", str(self.tmp))
        self.assertTrue(ok)
        packed = shell.call_args[0][0].split("echo ")[1].split("|")[0]
        self.assertIn("&& claude /notion-dev:status; exec bash", base64.b64decode(packed).decode())
        self.assertIn(str(self.tmp), base64.b64decode(packed).decode())

    def test_linux_and_a_missing_folder_open_nothing(self):
        for where, root in (("linux", str(self.tmp)), ("windows", str(self.tmp / "gone"))):
            ok, popen, shell = self.launch(where, root)
            self.assertFalse(ok, where)
            self.assertFalse(popen.called or shell.called)

    def test_the_manual_command(self):
        with mock.patch("cs_tool.opener.platform", return_value="linux"):
            self.assertEqual(opener.prompt_command("/a b", "/notion-dev:status"),
                             "cd '/a b' && claude /notion-dev:status")
        with mock.patch("cs_tool.opener.platform", return_value="windows"):
            self.assertEqual(opener.prompt_command("C:\\a", "say it"),
                             "Set-Location -LiteralPath 'C:\\a'; claude 'say it'")


class ServerCardTest(RepoCase):
    def setUp(self):
        super().setUp()
        self.now = time.time()  # closing times come from the real clock
        for target, value in (("cs_tool.topics.runtime", lambda *a: {}),
                              ("cs_tool.opener.new_terminal", mock.Mock(return_value=None)),
                              ("cs_tool.summarize.run_claude", mock.Mock(side_effect=RuntimeError("offline")))):
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.root = self.repo()
        self.add("a", cwd=self.root, repo_root=self.root, topic="Work")
        self.srv = server.Server(idle=30, first_idle=30, poll=0.1, clock=lambda: self.now)
        threading.Thread(target=self.srv.run, daemon=True).start()
        self.addCleanup(self.srv.stop)

    def post(self, body):
        req = urllib.request.Request("http://127.0.0.1:%d/api" % self.srv.port, data=json.dumps(body).encode(),
                                     headers={"X-Cs-Key": self.srv.key})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"{}")

    def wait(self, ready):
        deadline = time.time() + 8
        while time.time() < deadline:
            data = self.srv.payload()
            shown = data.get("cards", {}).get(self.root)
            if shown is not None and ready(shown):
                return shown
            self.srv.wake.set()
            time.sleep(0.05)
        self.fail("card not ready: %r" % self.srv.payload().get("cards"))

    def runs(self):
        return (self.tmp / "count").read_text().count("x") if (self.tmp / "count").exists() else 0

    def counting(self):
        self.provider(self.root, "open(%r, 'a').write('x')\nsys.stdout.buffer.write(open(%r, 'rb').read())"
                      % (str(self.tmp / "count"), str(FIXTURE)))

    def test_projects_are_listed_and_selecting_one_shows_its_card(self):
        self.provider(self.root)
        self.wait_projects()
        self.assertEqual(self.post({"action": "card", "project": self.root})[0], 200)
        shown = self.wait(lambda c: c["sections"])
        self.assertEqual(shown["sections"][0]["title"], "In flight")
        self.assertEqual(shown["actions"][0]["label"], "Talk it through")
        self.assertIn("claude", shown["actions"][0]["command"])
        self.assertTrue(shown["since"])
        self.post({"action": "done", "id": "a"})
        self.wait(lambda c: c["sections"][-1]["title"] == "Closed topics")

    def wait_projects(self):
        self.srv.update()
        self.assertEqual(self.srv.payload()["projects"], [{"id": self.root, "name": "demo"}])

    def test_a_project_with_only_closed_topics_stays_in_the_selector(self):
        self.post({"action": "done", "id": "a"})
        self.wait_projects()
        self.assertEqual([t["closed"] for t in self.srv.payload()["topics"]], [True])

    def test_the_provider_runs_at_most_once_a_minute_and_mark_seen_runs_it_again(self):
        self.counting()
        self.post({"action": "card", "project": self.root})
        first = self.wait(lambda c: not c["loading"])
        self.now += 30
        self.post({"action": "card", "project": self.root})
        time.sleep(0.5)
        self.assertEqual(self.runs(), 1)
        self.now += 31
        self.post({"action": "card", "project": self.root})
        self.wait(lambda c: not c["loading"] and self.runs() == 2)
        self.post({"action": "seen", "project": self.root})
        self.wait(lambda c: not c["loading"] and c["since"] != first["since"] and self.runs() == 3)

    def test_a_slow_provider_does_not_block_and_a_failure_is_one_line(self):
        self.provider(self.root, "import time; time.sleep(1.5); sys.exit(2)")
        started = time.time()
        self.post({"action": "card", "project": self.root})
        self.post({"action": "add", "text": "while it runs"})
        self.assertLess(time.time() - started, 1.2)
        shown = self.wait(lambda c: c["error"])
        self.assertEqual((shown["error"], shown["sections"], shown["actions"]), ("exit code 2", [], []))

    def test_no_provider_is_no_card(self):
        self.assertEqual(self.post({"action": "card", "project": self.root})[0], 200)
        self.srv.update()
        self.assertEqual(self.srv.payload()["cards"], {})

    def test_an_action_opens_the_prompt_in_the_main_checkout(self):
        self.provider(self.root)
        self.post({"action": "card", "project": self.root})
        self.wait(lambda c: c["actions"])
        with mock.patch("cs_tool.opener.platform", return_value="windows"):
            code, body = self.post({"action": "card_action", "project": self.root, "index": 0})
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertEqual(opener.new_terminal.call_args[0][0],
                         {"cwd": self.root, "repo_root": self.root, "prompt": "/notion-dev:status"})

    def test_bad_card_requests(self):
        self.provider(self.root)
        self.post({"action": "card", "project": self.root})
        self.wait(lambda c: c["actions"])
        for body in ({"action": "card_action", "project": self.root, "index": 1},
                     {"action": "card_action", "project": self.root, "index": -1},
                     {"action": "card_action", "project": self.root, "index": True},
                     {"action": "card_action", "project": self.root, "index": "0"},
                     {"action": "card_action", "project": self.root},
                     {"action": "card", "project": str(self.tmp)},
                     {"action": "seen", "project": 4},
                     {"action": "add", "text": "x", "due": "soon"},
                     {"action": "add", "text": "x", "project": str(self.tmp)}):
            self.assertEqual(self.post(body)[0], 400, body)
        self.assertFalse(opener.new_terminal.called)

    def test_add_note_with_due_and_project(self):
        code, _ = self.post({"action": "add", "text": "later", "due": "2099-01-01", "project": self.root})
        self.assertEqual(code, 200)
        rec = next(r for r in store.all_records()[0] if r["kind"] == "note")
        self.assertEqual((rec["due"], rec["project"]), ("2099-01-01", self.root))
