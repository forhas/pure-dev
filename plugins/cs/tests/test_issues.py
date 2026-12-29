import json
from unittest import mock

from cs_tool import card, cli, hook, issues, summarize
from tests.base import HomeCase


class IssuesTest(HomeCase):
    def log(self):
        return issues.path().read_text(encoding="utf-8")

    def test_a_repeat_is_counted_in_its_own_section(self):
        for observed in ("one", "one", "two"):
            issues.record("a:b", "failed", "here", "x", observed, "y")
        issues.record("c:d", "failed", "here", "x", "z", "y")
        issues._seen.clear()  # a later process
        issues.record("a:b", "failed", "here", "x", "one", "y")
        text = self.log()
        self.assertEqual(text.count("## a:b\n"), 1)
        # "two" is another observation of the same signature; the repeat of "one" in one process is not.
        first, second = text.split("## c:d\n")
        self.assertIn("**Occurrences**: 3", first)
        self.assertIn("**Occurrences**: 1", second)
        self.assertNotIn("\r", text)

    def test_a_repeat_after_a_harvest_removed_the_section_is_recorded_again(self):
        issues.record("a:b", "failed", "here", "x", "one", "y")
        issues.path().unlink()
        issues.record("a:b", "failed", "here", "x", "one", "y")
        self.assertIn("## a:b\n", self.log())

    def test_private_shapes_are_removed(self):
        text = issues.clean("at C:\\Users\\dana\\x.py and '/home/dana/a b/c' for dana@example.com "
                            "see https://example.com/p id 0123456789abcdef0123456789abcdef "
                            "in team.slack.com/archives/C1234567890 by U1234567890, notion.so/abc")
        for secret in ("dana", "example.com", "0123456789abcdef", "slack.com", "C1234567890", "U1234567890",
                       "notion.so"):
            self.assertNotIn(secret, text)

    def test_spaced_paths_hosts_and_request_ids_are_removed(self):
        for text in ("C:\\Users\\Dana Smith\\x.py failed", "open /home/dana smith/a b/y failed",
                     "no such folder C:\\Users\\Dana Smith", "D:\\Work Files\\dana smith\\z",
                     "connect 10.0.0.5:5432 db.smith.corp:5432 req_011CSmith00 org_smith1234567"):
            cleaned = issues.clean(text)
            for secret in ("Dana", "dana", "Smith", "smith", "10.0.0.5"):
                self.assertNotIn(secret, cleaned, text)
        self.assertEqual(issues.clean("KeyError at store.py:57 < hook.py:90"), "KeyError at store.py:57 < hook.py:90")
        self.assertEqual(issues.clean("timed out and/or failed"), "timed out and/or failed")

    def test_a_hook_crash_is_recorded_without_the_message(self):
        with mock.patch("cs_tool.hook.handle", side_effect=KeyError("secret prompt")), \
                mock.patch("sys.stdin") as stdin:
            stdin.buffer.read.return_value = b"{}"
            self.assertEqual(hook.main(), 0)
        self.assertIn("## crash:hook-KeyError\n", self.log())
        self.assertNotIn("secret prompt", self.log())

    def test_a_bad_summary_reply_is_recorded_without_its_text(self):
        rec = {"name": "n", "id": "abc"}
        summarize._failed(rec, "unexpected summary: 'secret work'")
        self.assertIn("## summary:bad-reply\n", self.log())
        self.assertNotIn("secret work", self.log())

    def test_a_failed_card_is_recorded(self):
        with mock.patch("cs_tool.card._run_provider", return_value={"error": "timed out after 20 s"}):
            card.run_provider(self.tmp, "2026-01-01T00:00:00Z")
        self.assertIn("## card:timed-out-after-20-s\n", self.log())

    def test_the_report_command_blocks_the_prompt_and_records(self):
        payload = {"hook_event_name": "UserPromptSubmit", "session_id": "s", "prompt": "/cs:report Open did nothing"}
        out = json.loads(hook.handle(payload, {}))
        self.assertEqual(out["decision"], "block")
        self.assertIn("**Observed**: Open did nothing", self.log())

    def test_cs_report_writes_a_section_each_time(self):
        with mock.patch("builtins.print"):
            cli.main(["report", "one"])
            cli.main(["report", "one"])
        self.assertEqual(self.log().count("## report:"), 2)

    def test_recording_never_raises(self):
        with mock.patch("cs_tool.store.home", side_effect=OSError("no disk")):
            self.assertFalse(issues.record("a:b", "failed", "w", "e", "o", "f"))
