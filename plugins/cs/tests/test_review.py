import copy
import json
import time
import unittest
from datetime import date
from unittest import mock

from cs_tool import facts, issues, judge, review, store, summarize
from tests.test_judge import BASIC, fix, matter, reply, verdict
from tests.test_card import RepoCase

NOW = 1_900_000_000.0
TODAY = date(2027, 1, 10)


class ReviewCase(RepoCase):
    def setUp(self):
        super().setUp()
        self.root = self.repo()
        for n, sid in enumerate("abc"):
            self.add(sid, cwd=self.root, topic=sid.title(), status="you", action="Go on", updated=1000.0 + n, summarized_seq=1)
        self.carried = []
        self.found = self.collect()

    def collect(self, **changes):
        base = {k: v for k, v in copy.deepcopy(BASIC).items() if k != "warnings"}
        with mock.patch.object(facts, "_provided", lambda *_: ({**base, "warnings": []}, "")):
            out = facts.collect(self.root, store.all_records()[0], {}, "")
        out.update(changes)
        return out

    def carry(self, source, target):
        self.carried.append((source["id"], target["id"]))
        return ["Knows a thing."]

    def run_with(self, raw, found=None, now=NOW, **options):
        ask = raw if callable(raw) else lambda *_: raw
        return review.run(self.root, found or self.found, now, ask=ask, carry_text=options.get("carry", self.carry))

    def present(self, states=None, found=None, today=TODAY):
        return review.present(review.load(self.root), found, store.all_records()[0], states or {}, today, NOW)

    def matters(self, **options):
        return {m["id"]: m for m in self.present(**options)["matters"]}

    def rows(self, **options):
        return {r["id"]: r for m in self.present(**options)["matters"] for r in m["members"]}


class CostTest(ReviewCase):
    def test_time_and_tokens_of_every_call_are_kept(self):
        self.run_with(reply(matter(members="abc")))
        self.assertEqual({k: review.load(self.root)["cost"][k] for k in ("calls", "input", "output")}, {"calls": 0, "input": 0, "output": 0})
        replies = {judge.SYSTEM: json.dumps(reply(matter(members="abc"), verdicts={"rec:a": verdict("merge", "b")})), judge.CARRY: '["One."]'}

        def claude(prompt, system="", usage=None, **_):
            usage.append({"input": 1000, "output": 10})
            return replies[system]

        with mock.patch.object(summarize, "run_claude", claude), mock.patch("cs_tool.merge.source_text", lambda _: "text"):
            review.run(self.root, self.found, NOW)
        cost = review.load(self.root)["cost"]
        self.assertEqual((cost["calls"], cost["input"], cost["output"], type(cost["seconds"])), (2, 2000, 20, int))
        with mock.patch.object(summarize, "run_claude", side_effect=RuntimeError("offline")):
            review.run(self.root, self.found, NOW + 9999)
        self.assertEqual(review.load(self.root)["cost"], cost)      # it belongs to the review that is shown


class UncertainTest(ReviewCase):
    def test_new_turns_without_a_summary_are_marked(self):
        store.update("a", lambda r: dict(r, turns=[{"seq": 9, "role": "user", "text": "There is a bug"}]))
        self.assertEqual({s["rec"]: s["unread"] for s in self.collect()["sessions"]}, {"a": True, "b": False, "c": False})

    def test_no_close_while_the_running_state_is_unknown(self):
        self.run_with(reply(matter(members="abc"), verdicts={"rec:a": verdict("close")}))
        page = review.present(review.load(self.root), None, store.all_records()[0], None, TODAY, NOW)
        self.assertEqual([r["verdict"] for r in page["matters"][0]["members"] if r["id"] == "a"], ["keep"])
        self.assertEqual(self.rows()["a"]["verdict"], "close")

    def test_what_did_not_fit_is_kept_with_the_review(self):
        with mock.patch.object(facts, "PROMPT_CHARS", 3000):
            self.run_with(reply(matter(members="abc")))
        cut = review.load(self.root)["review"]["cut"]
        self.assertEqual(cut["sources"], ["Client mail"])
        self.assertIn("left out", cut["notes"][0])

    def test_a_review_sees_details_on_their_way(self):
        store.update("a", lambda r: dict(r, carry=[{"from": "x", "title": "X", "facts": ["One."]}]))
        self.assertEqual({s["rec"]: s["received"] for s in self.collect()["sessions"]}, {"a": ["One."], "b": [], "c": []})

    def test_message_text_is_shown_but_not_stored(self):
        items = [dict(self.found["items"][0], id="src:0:x", subject="", text="A very private line")]
        found = self.collect(items=items)
        self.run_with(reply(matter(members="abc", evidence=["src:0:x"])), found)
        self.assertNotIn("private", "".join(p.read_text(encoding="utf-8") for p in store.home().rglob("*") if p.is_file()))
        self.assertIn("A very private line", self.present(found=found)["evidence"]["src:0:x"]["label"])
        self.assertIn("dana@example.com", self.present()["evidence"]["src:0:x"]["label"])

    def test_only_an_own_next_step_counts_as_typed(self):
        self.run_with(reply(matter(members="abc", next={"text": "Go", "kind": "open_session", "target": "rec:a"})))
        review.type_next(self.root, "m1", "", "parked", "")
        m = self.matters()["m1"]
        self.assertEqual((m["next"]["kind"], m["move"], m["typed"], m["typed_next"]), ("open_session", "parked", True, False))


class DueTest(ReviewCase):
    def test_due(self):
        entry = review.load(self.root)
        self.assertTrue(review.due(entry, {}, NOW, False))
        self.run_with(reply(matter(members="abc")))
        entry = review.load(self.root)
        same, other = self.found, dict(self.found, epics=[])
        for prints, minutes, asked, want in ((same, 60, False, False), (same, 60, True, False), (other, 29, False, False),
                                             (other, 29, True, True), (other, 31, False, True)):
            self.assertEqual(review.due(entry, prints, NOW + minutes * 60, asked), want, (prints, minutes, asked))

    def test_going_offline_and_back_is_no_reason_for_a_review(self):
        sha = lambda with_it: [dict(t, **{"text_sha": "a" + t["key"]} if with_it else {}) for t in self.found["tickets"]]
        self.run_with(reply(matter(members="abc")), self.collect(tickets=sha(True)))
        for tickets in (sha(False), sha(True), [{k: v for k, v in t.items() if k != "text"} for t in sha(True)]):
            self.assertFalse(review.due(review.load(self.root), self.collect(tickets=tickets), NOW + 9999, True))
        self.run_with(reply(matter(members="abc")), self.collect(tickets=sha(False)))
        self.assertFalse(review.due(review.load(self.root), self.collect(tickets=sha(True)), NOW + 9999, True))

    def outages(self):
        runs = [dict(r, pr_merged=False, clearable=False) for r in self.found["runs"]]
        yield self.collect(unread=["prs", "runs"], prs=[], runs=runs)
        with mock.patch.object(facts.card, "has_provider", lambda *_: True), mock.patch.object(
                facts.card, "command", lambda *_: (["x"], None)), mock.patch.object(
                facts.card, "execute", lambda *_: (None, "exit-code", "broken")), mock.patch.object(issues, "record"):
            yield facts.collect(self.root, store.all_records()[0], {}, "")

    def test_an_outage_starts_no_review(self):
        due = lambda found, asked=False: review.due(review.load(self.root), found, NOW + 9999, asked)
        for away in self.outages():
            self.assertFalse(due(away))                 # nor when there is no review yet
            self.assertTrue(due(away, True))
        self.run_with(reply(matter(members="abc")))
        for away in self.outages():
            self.assertEqual((due(away), due(away, True)), (False, True))
        self.assertFalse(due(self.found, True))         # all back
        store.change("a", updated=5000.0)               # something else changed meanwhile
        for away in self.outages():
            self.assertEqual((due(away), due(away, True)), (False, True))
        self.assertTrue(due(self.collect()))

    def test_only_what_a_review_cannot_do_without_stops_it(self):
        due = lambda found, asked=False: review.due(review.load(self.root), found, NOW + 9999, asked)
        for name in ("done", "items", "releases"):
            self.assertTrue(due(self.collect(unread=[name])))       # never reviewed, and `git fetch` fails for good
        self.run_with(reply(matter(members="abc")), self.collect(unread=["done"]))
        self.assertEqual((due(self.collect(unread=["done"])), due(self.collect(unread=["done"]), True)), (False, True))
        lost, *rest = self.found["items"]
        self.assertFalse(due(self.collect(unread=["items"], items=rest)))
        self.assertTrue(due(self.collect(unread=["items"], items=[dict(rest[0], text="An answer."), *rest[1:]])))
        for name in ("tickets", "epics", "runs", "prs"):
            self.assertFalse(due(self.collect(unread=[name, "done"], items=rest)))

    def test_a_change_during_an_outage_is_found_afterwards(self):
        due = lambda found, asked=False: review.due(review.load(self.root), found, NOW + 9999, asked)
        self.run_with(reply(matter(members="abc")))
        for away in self.outages():
            self.run_with(reply(matter(members="abc")), away)      # the owner asked for one in between
            self.assertFalse(due(self.collect()))
            self.assertTrue(due(self.collect(), True))             # this one can see what the last one could not
            self.assertTrue(due(self.collect(prs=[])))
            self.assertTrue(due(self.collect(runs=[dict(r, state="gone") for r in self.found["runs"]])))

    def test_a_failed_review_is_not_repeated_at_once(self):
        self.run_with(mock.Mock(side_effect=ValueError("x")))
        entry = review.load(self.root)
        self.assertFalse(review.due(entry, {}, NOW + 60, False))
        self.assertTrue(review.due(entry, {}, NOW + 60, True))
        self.assertTrue(review.due(entry, {}, NOW + 31 * 60, False))

    def test_failed_review_keeps_the_last_one(self):
        self.run_with(reply(matter(members="abc")))
        with mock.patch.object(issues, "record") as record:
            self.run_with(mock.Mock(side_effect=ValueError("secret words of the owner")), now=NOW + 9999)
        self.assertNotIn("secret", json.dumps(record.call_args.args))
        self.assertTrue(record.call_args.args[0].startswith("review:"))
        entry = review.load(self.root)
        self.assertEqual((entry["at"], entry["review"]["overview"]), (NOW, "Fine."))
        self.assertTrue(entry["problem"])
        self.run_with(reply(matter(members="abc")), now=NOW + 99999)
        self.assertEqual(review.load(self.root)["problem"], "")

    def test_a_damaged_file_is_as_no_review(self):
        self.run_with(reply(matter(members="abc")))
        review.path(self.root).write_text("{", encoding="utf-8")
        self.assertIsNone(review.load(self.root)["review"])


class PresentTest(ReviewCase):
    def test_session_changed_during_review(self):
        def ask(*_):
            store.change("a", updated=5000.0)
            self.add("new", cwd=self.root, topic="New")
            store.change("c", state="done")
            return reply(matter(members="abc"), verdicts={"rec:a": verdict("close"), "rec:b": verdict("close")})
        self.run_with(ask)
        shown = self.matters()
        self.assertEqual({r["id"]: r["verdict"] for r in shown["m1"]["members"]}, {"a": "keep", "b": "close"})
        self.assertEqual([r["id"] for r in shown["unsorted"]["members"]], ["new"])

    def test_a_running_session_is_not_offered_for_closing(self):
        self.run_with(reply(matter(members="abc"), verdicts={"rec:a": verdict("close"), "rec:b": verdict("close")}))
        rows = self.rows(states={"a": {"state": "running"}, "b": {"state": "open"}})
        self.assertEqual([rows[k]["verdict"] for k in "ab"], ["keep", "close"])

    def test_moves_survive_the_next_review(self):
        self.run_with(reply(matter("m1", "ab"), matter("m2", "c"), verdicts={"rec:a": verdict("merge", "b")}))
        review.move(self.root, "a", "m2")
        where = lambda: {m: [r["id"] for r in v["members"]] for m, v in self.matters().items()}
        self.assertEqual(where(), {"m1": ["b"], "m2": ["c", "a"]})
        self.assertEqual(self.rows()["a"]["verdict"], "keep")
        seen = []
        self.run_with(lambda f, previous, pinned: seen.append(previous) or reply(matter("m1", "ab"), matter("m2", "c")))
        self.assertEqual([m["members"] for m in seen[0]], [["b"], ["c", "a"]])
        self.assertEqual(where(), {"m1": ["b"], "m2": ["c", "a"]})
        for bad in (("ghost", "m2"), ("a", "m9"), ("a", "unsorted")):
            with self.assertRaises(ValueError):
                review.move(self.root, *bad)

    def test_typed_text_wins_and_ends_with_its_matter(self):
        self.run_with(reply(matter("m1", "ab"), matter("m2", "c")))
        review.type_next(self.root, "m1", "Call Dana", "person", "Dana")
        shown = self.matters()["m1"]
        self.assertEqual((shown["next"]["text"], shown["move"], shown["person"], shown["typed"]), ("Call Dana", "person", "Dana", True))
        pinned = []
        self.run_with(lambda f, previous, pins: pinned.append(pins) or reply(matter("m2", "abc")))
        self.assertEqual(pinned[0]["m1"]["members"], ["a", "b"])
        self.assertEqual(self.matters()["m1"]["next"]["text"], "Call Dana")
        for sid in "ab":
            store.change(sid, state="done")
        self.assertNotIn("m1", self.matters())
        self.run_with(reply(matter("m2", "c")), self.collect())
        self.assertEqual(review.load(self.root)["typed"], {})
        review.type_next(self.root, "m2", "X", "", "")
        self.assertEqual((self.matters()["m2"]["next"]["text"], self.matters()["m2"]["move"]), ("X", "you"))
        review.type_next(self.root, "m2", "", "", "")
        self.assertFalse(self.matters()["m2"]["typed"])
        for bad in (("m9", "x", "", ""), ("m2", "x", "nonsense", "")):
            with self.assertRaises(ValueError):
                review.type_next(self.root, *bad)

    def test_dismissed_returns_only_with_new_evidence(self):
        one = fix("set_ticket_status", evidence=("ticket:SHOP-20", "rec:a", "src:0:s1"), key="SHOP-20", status="merged")
        raw = reply(matter(members="abc"), fixes=[one], verdicts={"rec:b": verdict("close", evidence=("rec:b", "src:0:s1"))})
        self.run_with(raw)
        ident = self.present()["fixes"][0]["id"]
        review.dismiss(self.root, ident)
        review.dismiss(self.root, "verdict:b")

        def shown():
            page = self.present()
            return len(page["fixes"]), self.rows()["b"]["verdict"], sorted(d["id"] for d in page["dismissed"])
        away = (0, "keep", sorted([ident, "verdict:b"]))
        self.assertEqual(shown(), away)
        store.change("a", updated=7000.0)       # more work in a cited session says nothing about the ticket
        raw["fixes"][0]["evidence"] = ["rec:a", "ticket:SHOP-20"]
        self.run_with(raw, self.collect())
        self.assertEqual(shown(), away)
        found = self.collect()
        next(t for t in found["tickets"] if t["key"] == "SHOP-20")["status"] = "in-progress"
        store.change("b", updated=7000.0)
        found["sessions"] = self.collect()["sessions"]
        self.run_with(raw, found)
        self.assertEqual(shown(), (1, "close", []))
        review.dismiss(self.root, ident)
        review.dismiss(self.root, ident, back=True)
        self.assertEqual(len(self.present()["fixes"]), 1)
        with self.assertRaises(ValueError):
            review.dismiss(self.root, "ghost")

    def test_a_dismissed_fact_stays_away_in_other_words(self):
        fact = lambda text: reply(matter(members="abc"), fixes=[fix("add_fact", fact=text, source="src:0:s1")])
        self.run_with(fact("The logs are fine."))
        review.dismiss(self.root, self.present()["fixes"][0]["id"])
        self.run_with(fact("The logs look fine."))
        self.assertEqual(self.present()["fixes"], [])

    def test_a_new_reply_brings_a_dismissed_fact_back(self):
        fact = lambda text: reply(matter(members="abc"), fixes=[fix("add_fact", fact=text, source="src:0:s1")])
        self.run_with(fact("The logs are fine."))
        review.dismiss(self.root, self.present()["fixes"][0]["id"])
        found = self.collect()
        item = next(i for i in found["items"] if i["id"] == "src:0:s1")
        item.update(time="2026-12-19 09:00Z", text=item["text"] + "\nWe switch providers.")
        self.run_with(fact("You switch providers."), found)
        self.assertEqual(len(self.present()["fixes"]), 1)

    def test_a_next_step_typed_during_a_review_stays(self):
        self.run_with(reply(matter("m1", "ab"), matter("m2", "c", evidence=["ticket:SHOP-20"])))

        def ask(*_):
            review.type_next(self.root, "m2", "Call Dana", "person", "Dana")
            return reply(matter("m1", "abc"))
        review.run(self.root, self.found, NOW, ask=ask, carry_text=lambda *_: [])
        shown = {m["id"]: (m["next"]["text"], m["move"], [r["id"] for r in m["members"]]) for m in self.present()["matters"]}
        self.assertEqual(shown["m2"], ("Call Dana", "person", ["c"]))
        self.assertEqual(sorted(shown["m1"][2]), ["a", "b"])
        self.assertIn("ticket:SHOP-20", self.present()["evidence"])

    def test_a_next_step_on_a_draft_alone_stays(self):
        raw = reply(matter("m1", "abc"), matter("m2", (), evidence=["src:0:d1"]))
        self.run_with(raw)
        review.type_next(self.root, "m2", "Call Dana first", "", "")
        self.run_with(raw)
        self.assertEqual(self.matters()["m2"]["next"]["text"], "Call Dana first")

    def test_a_note_of_a_matter_stays_there(self):
        self.run_with(reply(matter("m1", "ab"), matter("m2", "c")))
        early = review.add_note(self.root, "m1", "Ask for the logs", "")["id"]
        added = []

        def ask(*_):        # the owner adds another one while the review runs
            added.append(review.add_note(self.root, "m1", "Second", "2027-01-08")["id"])
            return reply(matter("m1", "ab"), {**matter("m2", "c"), "members": ["rec:c", "rec:" + early]})

        self.run_with(ask, self.collect(), NOW + 9999)
        self.assertEqual(set(self.matters()["m1"]["members"][n]["id"] for n in range(4)), {"a", "b", early, added[0]})
        self.run_with(reply(matter("m7", "abc")), self.collect(), NOW + 19999)
        self.assertLessEqual({early, added[0]}, {r["id"] for r in self.matters()["m1"]["members"]})

    def test_a_note_placed_while_a_review_collects_or_judges_stays(self):
        self.run_with(reply(matter("m1", "ab"), matter("m2", "c")))
        found = self.collect()                                  # the facts of the next review are collected ...
        store.add_note("Of no matter", None, self.root)
        note = review.add_note(self.root, "m1", "Ask", "")["id"]        # ... and then the owner adds a note
        self.run_with(reply(matter("m1", "ab"), matter("m2", "c")), found, NOW + 9999)
        self.assertIn(note, {r["id"] for r in self.matters()["m1"]["members"]})
        self.run_with(reply(matter("m1", "ab"), {**matter("m2", "c"), "members": ["rec:c", "rec:" + note]}), self.collect(), NOW + 19999)
        self.assertIn(note, {r["id"] for r in self.matters()["m1"]["members"]})
        store.change(note, state="done")
        self.run_with(reply(matter("m1", "ab"), matter("m2", "c")), self.collect(), NOW + 29999)
        self.assertEqual(review.load(self.root)["moved"], {})

    def test_a_matter_without_records_stays_for_a_note_added_meanwhile(self):
        self.run_with(reply(matter("m1", "abc"), matter("m2", (), evidence=["src:0:d1"])))
        added = []

        def ask(*_):
            added.append(review.add_note(self.root, "m2", "Ask", "")["id"])
            return reply(matter("m1", "abc"))

        self.run_with(ask, self.collect(), NOW + 9999)
        self.assertEqual([r["id"] for r in self.matters()["m2"]["members"]], added)

    def test_a_note_needs_a_real_matter(self):
        self.run_with(reply(matter("m1", "ab")))
        count = len(store.all_records()[0])
        for ident, due in (("m9", ""), (judge.UNSORTED, ""), ("m1", "soon")):
            with self.assertRaises(ValueError):
                review.add_note(self.root, ident, "x", due)
        self.assertEqual(len(store.all_records()[0]), count)

    def test_a_moved_session_stays_when_the_review_drops_its_matter(self):
        self.run_with(reply(matter("m1", "ab"), matter("m2", "c")))
        review.move(self.root, "a", "m2")
        self.run_with(reply(matter("m1", "abc")))
        self.assertEqual({m: sorted(r["id"] for r in v["members"]) for m, v in self.matters().items()}, {"m1": ["b"], "m2": ["a", "c"]})

    def test_due_note(self):
        note = store.add_note("Renew the certificate", "2027-01-16", self.root)["id"]
        for reviewed in (False, True):
            if reviewed:
                self.run_with(reply(matter(members=("a", "b", "c", note), move="parked")), self.collect())
            before, due, late, early = [
                next(m for m in self.present(today=d)["matters"] if note in [r["id"] for r in m["members"]])
                for d in (TODAY, date(2027, 1, 16), date(2027, 1, 20), date(2027, 1, 1))]
            self.assertEqual((before["due"], due["due"], late["due"], early["due"]),
                             ("due 2027-01-16", "due today", "overdue since 2027-01-16", ""))
            self.assertNotEqual(before["move"], "you")
            self.assertEqual((due["move"], late["move"]), ("you", "you"))

    def test_applying_expires_after_24_hours(self):
        self.run_with(reply(matter(members="abc"), fixes=[fix("clear_run", key="SHOP-31")]))
        ident = self.present()["fixes"][0]["id"]
        for hours, want in ((23, "applying"), (25, "")):
            review.change(self.root, lambda e: e["applying"].update({ident: {"file": "f", "at": NOW - hours * 3600}}))
            self.assertEqual(self.present()["fixes"][0]["state"], want)
        review.change(self.root, lambda e: (e["applying"].clear(), e["failed"].update({ident: "It is live."})))
        self.assertEqual((self.present()["fixes"][0]["state"], self.present()["fixes"][0]["note"]), ("failed", "It is live."))

    def test_a_fix_that_newer_facts_rule_out_is_hidden(self):
        self.run_with(reply(matter(members="abc"), fixes=[fix("set_ticket_status", key="SHOP-20", status="merged")]))
        found = self.collect()
        next(t for t in found["tickets"] if t["key"] == "SHOP-20")["resolved"] = True
        self.assertEqual((len(self.present()["fixes"]), len(self.present(found=found)["fixes"])), (1, 0))

    def test_no_source_text_on_disk(self):
        self.found["items"][0]["text"] += "\nzebraword"
        self.run_with(reply(matter(members="abc", evidence=["src:0:d1"])))
        for path in store.home().rglob("*"):
            if path.is_file():
                self.assertNotIn("zebraword", path.read_text(encoding="utf-8"), path)

    def test_never_reviewed(self):
        self.add("b", cwd=self.root, topic="B", status="other", person="Dana", action="Dana answers")
        self.add("c", cwd=self.root, topic="C", status="none")
        page = self.present()
        self.assertEqual([(g["title"], [m[len("rec:"):] for m in g["matters"]]) for g in page["groups"]],
                         [("Needs you", ["a"]), ("Waiting for someone else", ["b"]), ("Nothing left to do", ["c"])])
        self.assertEqual((page["matters"][0]["title"], page["matters"][0]["next"]["text"]), ("A", "Go on"))

    def test_the_window_can_name_and_link_what_a_step_or_fix_points_to(self):
        self.run_with(reply(matter(members="abc", next={"text": "Send", "kind": "read_draft", "target": "src:0:d1"}),
                            fixes=[fix("set_ticket_status", key="SHOP-20", status="merged")]))
        page = self.present()
        self.assertEqual(page["evidence"]["src:0:d1"]["link"], "https://mail.example.com/d1")
        title = next(t["title"] for t in BASIC["tickets"] if t["key"] == "SHOP-20")
        self.assertEqual(page["fixes"][0]["text"], "Mark SHOP-20 %s as merged" % title)

    def test_groups(self):
        self.run_with(reply(matter("m1", "a", move="person", person="Dana"), matter("m2", "b", move="parked"),
                            matter("m3", "c"), matter("m4", "", move="person", person="Lee", evidence=["pr:193"]),
                            matter("m5", "", move="person", person="dana", evidence=["src:0:d1"])))
        self.assertEqual([(g["title"], g["matters"]) for g in self.present()["groups"]],
                         [("Your move", ["m3"]), ("Waiting for Dana", ["m1", "m5"]), ("Waiting for Lee", ["m4"]), ("Parked", ["m2"])])

    def test_a_matter_ends_when_its_last_session_closes_unless_its_step_stands_alone(self):
        draft = {"text": "Send it", "kind": "read_draft", "target": "src:0:d1"}
        self.run_with(reply(matter("m1", "ab"), matter("m2", "c", next=draft, evidence=["src:0:d1"])))
        for sid in "abc":
            store.change(sid, state="done")
        self.assertEqual(list(self.matters()), ["m2"])


class CarryTest(ReviewCase):
    def test_carries_are_cached_and_an_empty_one_is_a_close(self):
        raw = reply(matter(members="abc"), verdicts={"rec:a": verdict("merge", "b"), "rec:c": verdict("merge", "b")})
        empty_for_c = lambda s, t: self.carry(s, t) if s["id"] == "a" else self.carried.append("c") or []
        self.run_with(raw, carry=empty_for_c)
        rows = self.rows()
        self.assertEqual((rows["a"]["verdict"], rows["a"]["carry"], rows["c"]["verdict"]), ("merge", ["Knows a thing."], "close"))
        self.run_with(raw, carry=empty_for_c)
        self.assertEqual(len(self.carried), 2)
        store.change("b", updated=9000.0)
        self.run_with(raw, self.collect(), carry=empty_for_c)
        self.assertEqual(len(self.carried), 4)

    def test_a_failed_carry_keeps_the_session(self):
        def broken(*_):
            raise RuntimeError("no")
        with mock.patch.object(issues, "record") as record:
            self.run_with(reply(matter(members="abc"), verdicts={"rec:a": verdict("merge", "b")}), carry=broken)
        self.assertEqual(self.rows()["a"]["verdict"], "keep")
        self.assertEqual(record.call_args.args[0].split(":")[0], "review")


if __name__ == "__main__":
    unittest.main()
