import json

from cs_tool import store, summarize
from tests.base import HomeCase

GOOD = json.dumps({"topic": "Litecoin", "waiting_on": "you", "next_step": "Send the email."})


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
        self.assertEqual((rec["topic"], rec["waiting_on"], rec["next_step"]), ("Litecoin", "you", "Send the email."))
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

        for run in (boom, lambda p: "not json", lambda p: '{"topic": 1}'):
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
