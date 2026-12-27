import json
import os
import time

from cs_tool import importer, store
from tests.base import HomeCase


def user(text, **kw):
    return dict({"type": "user", "entrypoint": "cli", "cwd": "/p", "gitBranch": "main",
                 "message": {"role": "user", "content": text}}, **kw)


def reply(text):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "hidden"}, {"type": "text", "text": text}]}}


class ImportTest(HomeCase):
    def write(self, sid, lines, days_old=0, raw=""):
        d = self.tmp / "projects" / "p"
        d.mkdir(parents=True, exist_ok=True)
        path = d / (sid + ".jsonl")
        path.write_text(raw + "".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
        if days_old:
            t = time.time() - days_old * 86400
            os.utime(path, (t, t))

    def run_import(self):
        return importer.import_sessions(self.tmp / "projects")

    def test_import_adds_interactive_only(self):
        self.write("good", [user("plan litecoin"), reply("send the email"),
                            {"type": "custom-title", "customTitle": "ltc"}])
        self.write("bg", [user("x", sessionKind="bg")])
        self.write("sdk", [user("x", entrypoint="sdk-cli")])
        self.write("cmds", [user("<command-name>/plugin</command-name>"), user("meta", isMeta=True)])
        self.write("old", [user("x")], days_old=40)
        self.assertEqual(self.run_import(), (1, 4))
        rec = store.load("good")
        self.assertEqual((rec["name"], rec["cwd"], rec["branch"], rec["state"]), ("ltc", "/p", "main", "open"))
        self.assertEqual([(t["role"], t["text"]) for t in rec["turns"]],
                         [("user", "plan litecoin"), ("assistant", "send the email")])

    def test_the_setup_command_is_not_a_prompt(self):
        self.write("su", [user("<command-message>cs:setup</command-message>\n<command-name>/cs:setup</command-name>"),
                          reply("wrote the wrapper")])
        self.assertEqual(self.run_import(), (0, 1))
        self.assertIsNone(store.load("su"))

    def test_skill_command_counts_as_a_prompt(self):
        self.write("sk", [user("<command-message>x</command-message>\n<command-name>/notion-dev:ticket</command-name>\n"
                               "<command-args>STO-1</command-args>")])
        self.assertEqual(self.run_import(), (1, 0))
        self.assertEqual(store.load("sk")["first_prompt"], "/notion-dev:ticket STO-1")

    def test_import_is_idempotent_and_keeps_done(self):
        self.write("good", [user("a")])
        self.run_import()
        store.update("good", lambda r: dict(r, state="done"))
        self.assertEqual(self.run_import(), (0, 1))
        self.assertEqual(store.load("good")["state"], "done")

    def test_import_survives_damaged_line(self):
        self.write("good", [user("a")], raw='{broken\n[1]\n')
        self.assertEqual(self.run_import(), (1, 0))
