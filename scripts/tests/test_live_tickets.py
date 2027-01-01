"""scripts/analysis/live-tickets.py takes its repository away again, whatever becomes of the run. A `gh` of our own stands in."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "analysis/live-tickets.py"
# Knows one repository. What the plugin asks fails after a moment, so that the parts go on and print.
GH = """#!%s
import datetime, json, os, sys, time
home, args = os.environ["LIVE_TEST"], sys.argv[1:]
state, log, mode = os.path.join(home, "state.json"), os.path.join(home, "log"), os.environ.get("LIVE_MODE", "")
with open(log, "a") as out:
    out.write(json.dumps(args) + "\\n")
def reply(status, body):
    print("HTTP/2.0 %%d x\\nx-oauth-scopes: delete_repo, repo\\n\\n%%s" %% (status, json.dumps(body)))
    sys.exit(0 if status == 200 else 1)
if args == ["api", "-i", "user"]:
    reply(200, {"login": "dana"})
if args[:2] == ["repo", "create"]:
    if mode != "never":
        at = datetime.datetime.now(datetime.timezone.utc).strftime("%%Y-%%m-%%dT%%H:%%M:%%SZ")
        with open(state, "w") as out:
            json.dump({"full_name": args[2], "private": True, "description": args[-1], "created_at": at, "shows": time.time() + (4 if mode == "late" else 0)}, out)
    sys.exit(1 if mode else 0)
if args[:2] == ["repo", "delete"]:
    assert args[2:] == [json.load(open(state))["full_name"], "--yes"]
    os.remove(state)
    sys.exit(0)
if args[0] == "api" and args[-1].startswith("repos/") and "--method" not in args:
    there = json.load(open(state)) if os.path.exists(state) else None
    reply(200, there) if there and there["shows"] <= time.time() else reply(404, {})
time.sleep(0.2)
reply(422, {"message": "not in this test"})
"""
RUN = """import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("live", sys.argv.pop(1))
live = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live)
live.LOOK_FOR = 8
live.PARTS = (live.PARTS * 4)[:int(sys.argv.pop(1))]
os._exit(live.main())
"""


@unittest.skipIf(os.name == "nt", "the stand-in is a script without .exe, and Windows sends no such signals")
class TheRepositoryGoes(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        for name in ("bin", "temporary"):
            (self.home / name).mkdir()
        (self.home / "bin/gh").write_text(GH % sys.executable, encoding="utf-8")
        (self.home / "bin/gh").chmod(0o755)

    def start(self, *args, parts=1, mode="", **more):
        env = dict(os.environ, LIVE_TEST=str(self.home), LIVE_MODE=mode, TMPDIR=str(self.home / "temporary"),
                   PATH="%s%s%s" % (self.home / "bin", os.pathsep, os.environ["PATH"]))
        return subprocess.Popen([sys.executable, "-c", RUN, str(SCRIPT), str(parts), *args], env=env, stdout=subprocess.PIPE,
                                encoding="utf-8", **more)

    def asked(self, *first):
        calls = map(json.loads, (self.home / "log").read_text(encoding="utf-8").splitlines())
        return [call for call in calls if call[:len(first)] == list(first)]

    def gone(self):
        self.assertFalse((self.home / "state.json").exists(), "the repository is still there")
        self.assertEqual(list((self.home / "temporary").iterdir()), [])

    def test_nobody_reads_any_more_and_it_is_stopped(self):
        for number in (signal.SIGINT, signal.SIGHUP):
            for closed in (True, False):        # or the reader is there and does not read: a full pipe
                with self.subTest(number=number, closed=closed), self.start(parts=5, stderr=subprocess.DEVNULL) as process:
                    process.stdout.readline()
                    if closed:
                        process.stdout.close()
                    until = time.monotonic() + 20
                    while not (self.home / "state.json").exists() and time.monotonic() < until:
                        time.sleep(0.05)
                    time.sleep(1.5)
                    process.send_signal(number)
                    try:
                        self.assertEqual(process.wait(40), 1)
                    finally:
                        process.kill()
                    self.gone()
        self.assertEqual(len(self.asked("repo", "delete")), 4)

    def ends(self, *args, **more):
        with self.start(*args, parts=0, **more) as process:
            said = process.stdout.read()
        return process.returncode, said, self.asked("repo", "create")[-1][2].split("/")[1]

    def test_a_run_to_the_end(self):
        code, said, _ = self.ends()
        self.assertEqual((code, said.count("ok     the repository is deleted")), (0, 1), said)
        self.gone()

    def test_a_creation_without_an_answer_that_shows_late(self):
        code, said, _ = self.ends(mode="late")
        self.assertEqual((code, said.count("the repository is deleted")), (1, 1), said)
        self.gone()

    def test_a_creation_that_never_shows(self):
        for args in ((), ("--leave",)):
            code, said, name = self.ends(*args, mode="never")
            self.assertEqual(code, 1)
            self.assertIn("GitHub does not show it", said)
            self.assertIn("gh repo delete %s --yes" % name, said)
            self.assertNotRegex(said, r"(?m)^ok|stays|dana")
        self.assertEqual(self.asked("repo", "delete"), [])

    def test_leave(self):
        code, said, name = self.ends("--leave")
        self.assertEqual(code, 0)
        self.assertRegex(said, r"stays.*gh repo delete %s --yes" % name)
        self.assertTrue((self.home / "state.json").exists())


if __name__ == "__main__":
    unittest.main()
