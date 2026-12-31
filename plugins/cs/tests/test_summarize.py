import json
import unittest
from unittest import mock

from cs_tool import store, summarize
from tests.base import HomeCase

GOOD = json.dumps({"topic": "Litecoin", "status": "you", "person": "", "action": "Send the email.",
                   "later": ["Record it"], "context": "Plan v5 is final.", "refs": ["STO-29"]})


class SummarizeTest(HomeCase):
    def record(self, **extra):
        def make(_):
            rec = store.new_record("s1")
            rec.update(extra)
            store.add_turn(rec, "user", "plan litecoin")
            store.add_turn(rec, "assistant", "send the email to Talles")
            return rec

        return store.update("s1", make)

    def test_success_sets_fields_and_clears_sent_turns(self):
        errors = summarize.refresh([self.record()], run=lambda p: GOOD)
        rec = store.load("s1")
        self.assertEqual(errors, [])
        self.assertEqual((rec["topic"], rec["status"], rec["action"], rec["later"], rec["refs"]),
                         ("Litecoin", "you", "Send the email.", ["Record it"], ["STO-29"]))
        self.assertEqual(rec["turns"], [])

    def test_an_older_snapshot_never_overwrites_a_newer_summary(self):
        old = self.record()

        def add(rec):
            store.add_turn(rec, "user", "newer question")
            return rec

        store.update("s1", add)
        newer = json.dumps({**json.loads(GOOD), "action": "Answer the newer question."})
        summarize.refresh([store.load("s1")], run=lambda p: newer)
        summarize.refresh([old], run=lambda p: GOOD)
        rec = store.load("s1")
        self.assertEqual(rec["action"], "Answer the newer question.")
        self.assertEqual(rec["turns"], [])

    def test_turn_added_during_call_survives(self):
        def run(prompt):
            def add(rec):
                store.add_turn(rec, "user", "late question")
                return rec

            store.update("s1", add)
            return GOOD

        summarize.refresh([self.record()], run=run)
        self.assertEqual([t["text"] for t in store.load("s1")["turns"]], ["late question"])

    def test_failure_keeps_turns_and_returns_error(self):
        def boom(prompt):
            raise RuntimeError("offline")

        bad_status = GOOD.replace('"you"', '"later"')
        bad_list = GOOD.replace('["Record it"]', '"Record it"')
        for run in (boom, lambda p: "not json", lambda p: '{"topic": 1}', lambda p: bad_status, lambda p: bad_list):
            errors = summarize.refresh([self.record()], run=run)
            self.assertEqual(len(errors), 1)
            rec = store.load("s1")
            self.assertEqual((len(rec["turns"]), rec["topic"]), (2, ""))

    def test_fenced_json_is_accepted(self):
        summarize.refresh([self.record()], run=lambda p: "```json\n%s\n```" % GOOD)
        self.assertEqual(store.load("s1")["topic"], "Litecoin")

    def test_previous_summary_and_turns_are_in_prompt(self):
        seen = []
        summarize.refresh([self.record(next_step="Old action")], run=lambda p: seen.append(p) or GOOD)
        self.assertIn("Old action", seen[0])
        self.assertIn("send the email to Talles", seen[0])

    def test_manual_next_is_not_overwritten(self):
        summarize.refresh([self.record(manual_next="mine")], run=lambda p: GOOD)
        self.assertEqual(store.load("s1")["manual_next"], "mine")

    def test_nothing_new_makes_no_call(self):
        rec = self.record()
        rec["turns"] = []
        self.assertEqual(summarize.refresh([rec], run=lambda p: self.fail("called")), [])

    def test_hung_call_does_not_block_the_list(self):
        import threading
        import time
        release = threading.Event()
        self.addCleanup(release.set)
        start = time.time()
        errors = summarize.refresh([self.record()], run=lambda p: release.wait(30) and GOOD, deadline=0.3)
        self.assertLess(time.time() - start, 5)
        self.assertIn("timed out", errors[0])
        self.assertEqual(len(store.load("s1")["turns"]), 2)

    def test_old_record_is_converted_once(self):
        def make(_):
            rec = store.new_record("old")
            rec.update(topic="Old", waiting_on="Talles", next_step="Chase Talles for the log")
            return rec

        rec = store.update("old", make)
        self.assertTrue(summarize.needs_refresh(rec))
        seen = []
        self.assertEqual(summarize.refresh([rec], run=lambda p: seen.append(p) or GOOD), [])
        self.assertIn("Chase Talles for the log", seen[0])
        self.assertFalse(summarize.needs_refresh(store.load("old")))

    def test_note_is_never_summarized(self):
        self.assertFalse(summarize.needs_refresh(store.new_record("n", "note")))

    def test_repo_root_is_filled_for_imported_records(self):
        import subprocess
        repo = self.tmp / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        summarize.refresh([self.record(cwd=str(repo))], run=lambda p: GOOD)
        self.assertTrue(store.load("s1")["repo_root"].endswith("repo"))


class UsageTest(unittest.TestCase):
    def call(self, **reply):
        done = mock.Mock(returncode=0, stdout=json.dumps({"result": "hi", **reply}), stderr="")
        usage = []
        with mock.patch.object(summarize.shutil, "which", lambda _: "claude"), mock.patch.object(summarize.subprocess, "run", lambda *_, **__: done):
            self.assertEqual(summarize.run_claude("x", usage=usage), "hi")
        return usage

    def test_tokens_include_the_cached_ones(self):
        self.assertEqual(self.call(usage={"input_tokens": 5, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 100, "output_tokens": 7}),
                         [{"input": 125, "output": 7}])

    def test_a_reply_without_a_count_is_still_a_reply(self):
        self.assertEqual(self.call(), [{"input": 0, "output": 0}])
        self.assertEqual(self.call(usage=None), [{"input": 0, "output": 0}])
