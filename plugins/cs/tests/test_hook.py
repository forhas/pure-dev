import json
import os
import subprocess
import sys

from cs_tool import hook, store
from tests.base import ROOT, HomeCase


def prompt(text, sid="s1", cwd="."):
    return {"hook_event_name": "UserPromptSubmit", "session_id": sid, "cwd": cwd, "prompt": text}


def stop(text, sid="s1", cwd="."):
    return {"hook_event_name": "Stop", "session_id": sid, "cwd": cwd, "last_assistant_message": text}


class HookTest(HomeCase):
    def test_prompt_creates_open_record(self):
        out = hook.handle(prompt("add litecoin"), {})
        rec = store.load("s1")
        self.assertEqual(out, "")
        self.assertEqual(rec["state"], "open")
        self.assertEqual(rec["turns"][0]["text"], "add litecoin")
        self.assertEqual(rec["first_prompt"], "add litecoin")

    def test_stop_appends_assistant_turn(self):
        hook.handle(prompt("a"), {})
        hook.handle(stop("do b next"), {})
        self.assertEqual(store.load("s1")["turns"][-1], {"seq": 2, "role": "assistant", "text": "do b next"})

    def test_stop_without_record_is_ignored(self):
        hook.handle(stop("x"), {})
        self.assertIsNone(store.load("s1"))

    def test_unattended_is_ignored(self):
        hook.handle(prompt("a"), {"CLAUDE_CODE_SESSION_ATTENDED": "0"})
        self.assertIsNone(store.load("s1"))

    def test_internal_call_is_ignored(self):
        hook.handle(prompt("a"), {"CS_INTERNAL": "1"})
        self.assertIsNone(store.load("s1"))

    def test_missing_attended_is_recorded(self):
        hook.handle(prompt("a"), {})
        self.assertIsNotNone(store.load("s1"))

    def test_slash_done_closes_and_blocks(self):
        hook.handle(prompt("a"), {})
        out = hook.handle(prompt("/done"), {})
        self.assertEqual(json.loads(out)["decision"], "block")
        self.assertEqual(store.load("s1")["state"], "done")

    def test_plugin_done_command_closes_and_blocks(self):
        hook.handle(prompt("a"), {})
        out = hook.handle(prompt("/cs:done"), {})
        self.assertEqual(json.loads(out)["decision"], "block")
        rec = store.load("s1")
        self.assertEqual(rec["state"], "done")
        self.assertEqual(len(rec["turns"]), 1)

    def test_done_with_arguments_closes_and_blocks(self):
        for i, text in enumerate(("/done now", "/cs:done 3", "/cs:done\nthanks")):
            sid = "a%d" % i
            hook.handle(prompt("a", sid=sid), {})
            out = hook.handle(prompt(text, sid=sid), {})
            self.assertEqual(json.loads(out)["decision"], "block", text)
            rec = store.load(sid)
            self.assertEqual((rec["state"], len(rec["turns"])), ("done", 1), text)

    def test_a_longer_command_name_is_an_ordinary_prompt(self):
        for i, text in enumerate(("/done-later", "/cs:donex now", "please /done")):
            sid = "b%d" % i
            self.assertEqual(hook.handle(prompt(text, sid=sid), {}), "", text)
            self.assertEqual(store.load(sid)["state"], "open", text)

    def test_the_setup_command_is_not_recorded(self):
        for text in ("/cs:setup", "/cs:setup now", "  /cs:setup\n"):
            self.assertEqual(hook.handle(prompt(text), {}), "", text)
            self.assertIsNone(store.load("s1"), text)

    def test_a_longer_setup_command_is_recorded(self):
        hook.handle(prompt("/cs:setups"), {})
        self.assertIsNotNone(store.load("s1"))

    def test_new_prompt_reopens(self):
        hook.handle(prompt("a"), {})
        hook.handle(prompt("/done"), {})
        hook.handle(prompt("one more thing"), {})
        self.assertEqual(store.load("s1")["state"], "open")

    def test_injected_messages_do_not_reopen(self):
        hook.handle(prompt("a"), {})
        hook.handle(prompt("/done"), {})
        for text in ("<task-notification>\n<x/>", "<system-reminder>\nhi"):
            hook.handle(prompt(text), {})
        rec = store.load("s1")
        self.assertEqual(rec["state"], "done")
        self.assertEqual(len(rec["turns"]), 1)

    def test_turns_are_bounded(self):
        for i in range(10):
            hook.handle(prompt("%d" % i + "x" * 9000), {})
        turns = store.load("s1")["turns"]
        self.assertLessEqual(sum(len(t["text"]) for t in turns), 16000)
        self.assertTrue(turns[-1]["text"].startswith("9"))

    def test_custom_title_is_read(self):
        t = self.tmp / "t.jsonl"
        t.write_text('{"type":"custom-title","customTitle":"old"}\njunk\n{"type":"custom-title","customTitle":"nodes-upgrade"}\n', encoding="utf-8")
        p = prompt("a")
        p["transcript_path"] = str(t)
        hook.handle(p, {})
        self.assertEqual(store.load("s1")["name"], "nodes-upgrade")

    def test_repo_root_from_a_worktree(self):
        repo, wt = self.tmp / "repo", self.tmp / "wt"
        repo.mkdir()
        git = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                        check=True, capture_output=True)
        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "i")
        git("worktree", "add", "-q", str(wt), "-b", "wt")
        hook.handle(prompt("a", cwd=str(wt)), {})
        rec = store.load("s1")
        self.assertEqual(os.path.realpath(rec["repo_root"]), os.path.realpath(repo))
        self.assertEqual(rec["branch"], "wt")

    def test_hook_cli_bad_json_exits_0_silent(self):
        p = subprocess.run([sys.executable, str(ROOT / "cs.py"), "hook"], input=b"x", capture_output=True)
        self.assertEqual((p.returncode, p.stdout), (0, b""))
        self.assertTrue((store.home() / "errors.log").exists())

    def test_hook_cli_utf8_roundtrip(self):
        env = dict(os.environ, CLAUDE_CODE_SESSION_ATTENDED="1", PYTHONIOENCODING="")
        data = json.dumps(prompt("שלום ▎"), ensure_ascii=False).encode("utf-8")
        p = subprocess.run([sys.executable, str(ROOT / "cs.py"), "hook"], input=data, capture_output=True, env=env)
        self.assertEqual((p.returncode, p.stdout), (0, b""))
        self.assertEqual(store.load("s1")["first_prompt"], "שלום ▎")

    def test_hook_loads_no_window_code(self):
        code = ("import sys, runpy, io; sys.argv = ['cs.py', 'hook']; sys.stdin = io.TextIOWrapper(io.BytesIO(b'{}'))\n"
                "try: runpy.run_path(r'%s', run_name='__main__')\nexcept SystemExit: pass\n"
                "print([m for m in ('http.server', 'cs_tool.server', 'cs_tool.cli') if m in sys.modules])" % (ROOT / "cs.py"))
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(p.stdout.strip(), "[]", p.stderr)
