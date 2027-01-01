import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from unittest import mock

from cs_tool import server, store
from tests.base import HomeCase


class ServerTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.states = {}
        for target, value in (("cs_tool.topics.runtime", lambda *a: self.states),
                              ("cs_tool.opener.new_terminal", mock.Mock(return_value=None)),
                              ("cs_tool.summarize.run_claude", mock.Mock(side_effect=RuntimeError("offline")))):
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.srv = server.Server(idle=0.5, first_idle=20, poll=0.1)
        self.thread = threading.Thread(target=self.srv.run, daemon=True)
        self.thread.start()
        self.addCleanup(self.srv.stop)

    def add(self, sid, **fields):
        store.update(sid, lambda _: dict(store.new_record(sid), **fields))

    def get(self, path, headers=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.srv.port, path), headers=headers or {})
        return urllib.request.urlopen(req, timeout=5)

    def post(self, body, key=None, headers=None, raw=None):
        data = raw if raw is not None else json.dumps(body).encode("utf-8")
        head = {"X-Cs-Key": self.srv.key if key is None else key, "Content-Type": "application/json", **(headers or {})}
        req = urllib.request.Request("http://127.0.0.1:%d/api" % self.srv.port, data=data, headers=head)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, {}

    def status_of(self, path, headers=None):
        try:
            with self.get(path, headers) as r:
                return r.status
        except urllib.error.HTTPError as e:
            with e:
                return e.code

    def test_key_and_host_are_required(self):
        self.add("a")
        self.assertEqual(self.status_of("/"), 403)
        self.assertEqual(self.status_of("/events?k=wrong"), 403)
        self.assertEqual(self.status_of("/?k=" + self.srv.key), 200)
        self.assertEqual(self.status_of("/?k=" + self.srv.key, {"Host": "evil.example"}), 403)
        self.assertEqual(self.post({"action": "close", "ids": ["a"]}, key="wrong")[0], 403)
        self.assertEqual(self.post({"action": "close", "ids": ["a"]}, headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(store.load("a")["state"], "open")

    def test_close_many_and_reopen(self):
        self.add("a")
        self.add("b")
        self.assertEqual(self.post({"action": "close", "ids": ["a", "b"]})[0], 200)
        self.assertEqual([store.load(i)["state"] for i in "ab"], ["done", "done"])
        self.post({"action": "reopen", "ids": ["a"]})
        self.assertEqual([store.load(i)["state"] for i in "ab"], ["open", "done"])

    def test_edit_next_status_and_add(self):
        self.add("a")
        self.post({"action": "next", "id": "a", "text": "  call\nDana "})
        self.post({"action": "status", "id": "a", "status": "other", "person": "Dana"})
        rec = store.load("a")
        self.assertEqual((rec["manual_next"], rec["manual_status"], rec["manual_person"]), ("call Dana", "other", "Dana"))
        self.post({"action": "status", "id": "a", "status": ""})
        self.assertEqual((store.load("a")["manual_status"], store.load("a")["manual_person"]), ("", ""))
        self.post({"action": "add", "text": "check invoice"})
        self.assertIn("check invoice", [r["first_prompt"] for r in store.all_records()[0]])

    def test_bad_requests(self):
        self.add("a")
        for body in ({"action": "run"}, {"action": "close", "ids": ["../x"]}, {"action": "close", "ids": ["missing"]},
                     {"action": "status", "id": "a", "status": "x"}, {"action": "next", "id": "a", "text": 5},
                     {"action": "add", "text": " "}, [1]):
            self.assertEqual(self.post(body)[0], 400, body)
        self.assertEqual(self.post(None, raw=b"{")[0], 400)

    def test_double_open_starts_one_terminal(self):
        from cs_tool import opener
        self.add("a")
        with mock.patch("cs_tool.opener.platform", return_value="windows"):
            results = []
            threads = [threading.Thread(target=lambda: results.append(self.post({"action": "open", "id": "a"})))
                       for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(opener.new_terminal.call_count, 1)
        self.assertTrue(all(code == 200 and body["ok"] for code, body in results))

    def test_second_open_long_after_the_first_starts_no_copy(self):
        from cs_tool import opener
        self.add("a")
        shell = mock.Mock(pid=77)
        shell.poll.return_value = None
        opener.new_terminal.return_value = shell
        with mock.patch("cs_tool.opener.platform", return_value="windows"), \
                mock.patch("cs_tool.opener.focus_session", return_value=True):
            self.post({"action": "open", "id": "a"})
            started = self.srv.starting["a"]
            self.srv.starting["a"] = (started[0], started[1] - 3600)
            self.assertTrue(self.post({"action": "open", "id": "a"})[1]["ok"])
            self.assertEqual(opener.new_terminal.call_count, 1)
            shell.poll.return_value = 0  # the owner closed that terminal
            self.post({"action": "open", "id": "a"})
        self.assertEqual(opener.new_terminal.call_count, 2)

    def test_hung_state_query_does_not_hold_back_topics(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.add("a", topic="First")
        with mock.patch("cs_tool.topics.runtime", lambda *a: release.wait(20) and {}):
            srv = server.Server(idle=1, first_idle=20, poll=0.1)
            threading.Thread(target=srv.run, daemon=True).start()
            self.addCleanup(srv.stop)
            deadline = time.time() + 3
            while time.time() < deadline and not srv.payload()["topics"]:
                time.sleep(0.05)
            self.assertEqual([t["runtime"] for t in srv.payload()["topics"]], ["unknown"])

    def test_unknown_state_makes_no_summary_call(self):
        from cs_tool import summarize
        self.add("a", turns=[{"seq": 1, "role": "user", "text": "x"}], seq=1)
        self.states = None
        self.post({"action": "refresh"})
        time.sleep(0.4)
        self.assertEqual(summarize.run_claude.call_count, 0)

    def test_window_title_names_the_wsl_machine(self):
        with mock.patch("cs_tool.opener.platform", return_value="wsl"), \
                mock.patch.dict("os.environ", {"WSL_DISTRO_NAME": "Ubuntu<x>"}):
            self.assertEqual(server.title(), "Open topics - cs (Ubuntu<x>)")
            self.assertIn(b"<title>Open topics - cs (Ubuntu&lt;x&gt;)</title>", server.page())

    def test_events_push_changes_and_server_stops_after_last_client(self):
        self.add("a", topic="First")
        self.srv.update()
        r = self.get("/events?k=" + self.srv.key)

        def event():
            while True:
                line = r.readline().decode("utf-8")
                if line.startswith("data: "):
                    return json.loads(line[6:])

        self.assertEqual(event()["topics"][0]["title"], "First")
        self.add("b", topic="Second")
        deadline = time.time() + 5
        titles = []
        while "Second" not in titles and time.time() < deadline:
            titles = [t["title"] for t in event()["topics"]]
        self.assertIn("Second", titles)
        r.close()
        self.thread.join(8)
        self.assertFalse(self.thread.is_alive())
        self.assertFalse((store.home() / "ui.json").exists())

    def test_the_server_waits_for_a_running_review(self):
        srv = server.Server(idle=0, first_idle=0, poll=0.05)
        srv.pages.entries["/x"] = {"state": "reviewing", "facts": None, "at": None, "asked": False, "judge": True, "since": "2026-01-01T00:00:00Z"}
        with mock.patch.object(srv.pages, "views", lambda *_: {}):
            thread = threading.Thread(target=srv.run, daemon=True)
            thread.start()
            thread.join(0.6)
            self.assertTrue(thread.is_alive())
            srv.pages.entries["/x"]["state"] = "idle"
            thread.join(5)
            self.assertFalse(thread.is_alive())

    def test_a_change_goes_on_when_the_window_closes(self):
        """The server leaves with the last window, but not before the change is made."""
        from cs_tool import card
        began, go, made = threading.Event(), threading.Event(), []

        def request(root, body, timeout):
            if body["op"] == "list":
                return {"version": 1, "ok": False, "message": "No.", "tickets": [], "board": None, "text": None, "undo": None}, None
            began.set()
            go.wait(20)
            made.append(body["args"]["title"])
            return {"version": 1, "ok": True, "message": "", "tickets": [], "board": None, "text": None, "undo": None}, None

        with mock.patch.object(card, "request", request), mock.patch("cs_tool.projects.known", lambda: ["/x"]):
            window = self.get("/events?k=" + self.srv.key)
            body = {"action": "ticket", "project": "/x", "op": "create", "args": {"title": "Count", "type": "bug", "body": "", "to_decide": True, "once": "a1"}}
            sending = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=10)
            sending.request("POST", "/api", json.dumps(body), {"X-Cs-Key": self.srv.key, "Content-Type": "application/json"})
            self.assertTrue(began.wait(10))
            sending.close()
            window.close()
            self.thread.join(2.5)       # it idles out after half a second
            self.assertTrue(self.thread.is_alive())
            go.set()
            self.thread.join(10)
        self.assertEqual((made, self.thread.is_alive()), (["Count"], False))

    def test_failed_refresh_shows_a_warning_and_keeps_topics(self):
        self.add("a", topic="First", turns=[{"seq": 1, "role": "user", "text": "x"}], seq=1)
        self.post({"action": "refresh"})
        deadline = time.time() + 5
        while time.time() < deadline and not self.srv.payload()["warnings"]:
            time.sleep(0.05)
        payload = self.srv.payload()
        self.assertIn("offline", payload["warnings"][0])
        self.assertEqual(payload["topics"][0]["title"], "First")
