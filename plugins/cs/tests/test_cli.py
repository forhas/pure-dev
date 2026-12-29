import contextlib
import io
from unittest import mock

from cs_tool import cli, store
from tests.base import HomeCase


class CliCase(HomeCase):
    def setUp(self):
        super().setUp()
        for target in ("cs_tool.topics.runtime",):
            p = mock.patch(target, return_value={})
            p.start()
            self.addCleanup(p.stop)

    def add(self, sid, updated, **extra):
        def make(_):
            rec = store.new_record(sid)
            rec.update(first_prompt="prompt " + sid, **extra)
            rec["updated"] = updated
            return rec

        store.update(sid, make)

    def cs(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(list(argv))
        return code, out.getvalue()


class CliTest(CliCase):
    def test_list_shows_open_only_newest_first(self):
        self.add("old", 100)
        self.add("new", 200)
        self.add("closed", 300, state="done")
        _, out = self.cs("--no-refresh")
        self.assertLess(out.index("prompt new"), out.index("prompt old"))
        self.assertNotIn("prompt closed", out)

    def test_topic_prefers_name_then_summary(self):
        self.add("a", 100, name="nodes-upgrade", topic="Summary A")
        self.add("b", 200, topic="Summary B")
        _, out = self.cs("--no-refresh")
        self.assertIn("nodes-upgrade", out)
        self.assertNotIn("Summary A", out)
        self.assertIn("Summary B", out)

    def test_groups_in_order_with_running_numbers(self):
        self.add("n", 300, status="none", topic="Finished")
        self.add("o", 200, status="other", person="Talles", topic="Logs", action="Will send the log")
        self.add("y", 100, status="you", topic="Mail", action="Send the mail")
        _, out = self.cs("--no-refresh")
        order = [out.index(t) for t in ("Needs you", "Mail", "Send the mail", "Waiting for someone else", "Logs",
                                        "Talles", "Nothing left to do", "Finished")]
        self.assertEqual(order, sorted(order))
        self.cs("done", "3")
        self.assertEqual(store.load("n")["state"], "done")

    def test_show_prints_details_and_manual_command(self):
        self.add("y", 100, status="you", topic="Mail", action="Send", later=["Record it"], context="Draft ready.",
                 refs=["STO-29"])
        self.cs("--no-refresh")
        code, out = self.cs("show", "1")
        self.assertEqual(code, 0)
        for text in ("Send", "Record it", "Draft ready.", "STO-29", "claude --resume y"):
            self.assertIn(text, out)

    def test_working_session_is_not_summarized(self):
        turn = [{"seq": 1, "role": "user", "text": "x"}]
        self.add("busy", 100, turns=turn, seq=1)
        self.add("idle", 200, turns=turn, seq=1)
        live = {"busy": {"state": "running", "pid": 1, "name": ""}}
        with mock.patch("cs_tool.topics.runtime", return_value=live), \
                mock.patch("cs_tool.summarize.refresh", return_value=[]) as refresh:
            self.cs()
        self.assertEqual([r["id"] for r in refresh.call_args[0][0]], ["idle"])

    def test_done_uses_last_list_numbers(self):
        self.add("a", 100)
        self.cs("--no-refresh")
        self.add("b", 200)
        self.assertEqual(self.cs("done", "1")[0], 0)
        self.assertEqual((store.load("a")["state"], store.load("b")["state"]), ("done", "open"))

    def test_done_several_then_reopen(self):
        self.add("a", 100)
        self.add("b", 200)
        self.cs("--no-refresh")
        self.cs("done", "1", "2")
        self.assertEqual({store.load("a")["state"], store.load("b")["state"]}, {"done"})
        self.cs("all", "--no-refresh")
        self.cs("reopen", "2")
        self.assertEqual(store.load("a")["state"], "open")

    def test_next_sets_and_clears_manual(self):
        self.add("a", 100, next_step="auto step")
        self.cs("--no-refresh")
        self.cs("next", "1", "call", "Talles")
        _, out = self.cs("--no-refresh")
        self.assertIn("call Talles  (set by you)", out)
        self.cs("next", "1")
        self.assertIn("auto step", self.cs("--no-refresh")[1])

    def test_add_note_lists_and_closes(self):
        self.cs("add", "check", "X", "on", "Monday")
        self.assertIn("check X on Monday", self.cs("--no-refresh")[1])
        self.cs("done", "1")
        self.assertNotIn("check X on Monday", self.cs("--no-refresh")[1])

    def test_unknown_number_exits_1(self):
        self.cs("--no-refresh")
        code, out = self.cs("done", "7")
        self.assertEqual(code, 1)
        self.assertIn("7", out)

    def test_refresh_errors_and_damaged_files_print(self):
        self.add("a", 100, turns=[{"seq": 1, "role": "user", "text": "x"}], seq=1)
        (store.home() / "sessions" / "bad.json").write_text("{", encoding="utf-8")
        with mock.patch("cs_tool.summarize.refresh", return_value=["a: summary failed (offline)"]):
            code, out = self.cs()
        self.assertEqual(code, 0)
        self.assertIn("offline", out)
        self.assertIn("bad.json", out)
        self.assertIn("prompt a", out)

    def test_open_now_marker(self):
        self.add("a", 100)
        with mock.patch("cs_tool.topics.runtime", return_value={"a": {"state": "open", "pid": 1, "name": ""}}):
            self.assertIn("open now", self.cs("--no-refresh")[1])

    def test_command_on_a_record_damaged_after_the_list_exits_1(self):
        self.add("a", 100)
        self.cs("--no-refresh")
        (store.home() / "sessions" / "a.json").write_text("{", encoding="utf-8")
        for argv in (("done", "1"), ("1",), ("next", "1", "x")):
            code, out = self.cs(*argv)
            self.assertEqual(code, 1, argv)
            self.assertIn("damaged", out)


class WindowTest(CliCase):
    def test_browser_that_cannot_start_prints_the_address(self):
        with mock.patch("cs_tool.server.start", return_value=("http://127.0.0.1:9/k", False)), \
                mock.patch("cs_tool.opener.platform", return_value="wsl"), \
                mock.patch("cs_tool.opener.Path.exists", return_value=True), \
                mock.patch("cs_tool.opener.subprocess.Popen", side_effect=OSError(8, "Exec format error")):
            code, out = self.cs("ui")
        self.assertEqual(code, 0)
        self.assertIn("http://127.0.0.1:9/k", out)
        self.assertNotIn("Traceback", out)
