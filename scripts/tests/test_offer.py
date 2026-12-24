"""offer.py: the card lifecycle behind `new-info --offer` / `--apply`.

The code, not the model, decides whether the owner's reply was a plain yes after the card.
State runs against a throwaway repo with a bare `origin`.
"""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_runtime as support
from test_runtime import runtime, ROOT

SCRIPTS = ROOT / "plugins/notion-dev/scripts"
sys.path.insert(0, str(SCRIPTS))
import offer
from runtime import Invalid

T0 = "2026-12-24T10:00:00+00:00"
T1 = "2026-12-24T10:05:00+00:00"
BRIEF_X = "knowledge/epic/STO-306-x.md"
BRIEF_Y = "knowledge/epic/STO-67-y.md"


def run(*args, cwd):
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, encoding="utf-8").stdout.strip()


def make_repo(parent):
    bare = Path(parent) / "origin.git"
    run("init", "--bare", "-q", str(bare), cwd=parent)
    repo = Path(parent) / "repo"
    run("init", "-q", "-b", "main", str(repo), cwd=parent)
    for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
        run("config", key, value, cwd=repo)
    run("remote", "add", "origin", str(bare), cwd=repo)
    (repo / "knowledge/epic").mkdir(parents=True)
    (repo / BRIEF_X).write_text("x\n", encoding="utf-8")
    (repo / BRIEF_Y).write_text("y\n", encoding="utf-8")
    run("add", "-A", cwd=repo)
    run("commit", "-q", "-m", "init", cwd=repo)
    run("push", "-q", "-u", "origin", "main", cwd=repo)
    return repo.resolve()


def epic(key, brief, blob="b"):
    return {"epic": key, "brief": brief, "blob": blob, "change": "adds a line", "diff": "+ a line"}


def you(id="F1", epics=None, bundle="yes"):
    return {"id": id, "fact": "The owner decided X.", "source": "you", "check": None,
            "epics": [epic("STO-306", BRIEF_X)] if epics is None else epics, "bundle": bundle}


def pointer(id="F2", verdict="supported", citation="PR #1 merged", epics=None, bundle="yes"):
    return {"id": id, "fact": "PR #1 merged.", "source": "PR #1",
            "check": {"verdict": verdict, "citation": citation},
            "epics": [epic("STO-67", BRIEF_Y)] if epics is None else epics, "bundle": bundle}


class OfferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-offer-")
        self.addCleanup(self.temp.cleanup)
        self.repo = make_repo(self.temp.name)
        self.session = "sess-A"

    def card(self, facts, dirty=False, session=None, at=T0):
        return offer.make_card(self.repo, session or self.session, {"dirty": dirty, "facts": facts}, at)

    def say(self, text, at=T1, session=None):
        offer.record_prompt(self.repo, session or self.session, text, at)

    def state(self, made, session=None):
        path = Path(made["path"])
        return json.loads(path.read_text(encoding="utf-8"))["state"]

    def test_plain_yes_accepts(self):
        for text in ("yes", "Y", "ok.", "Okay!", "go ahead", "do it please", "  yes  ", "confirm", "approve", "apply", "do it"):
            self.assertTrue(offer.is_plain_yes(text), text)

    def test_plain_yes_rejects(self):
        for text in ("yes but drop STO-12", "yes, and", "no", "hmm", "yess", ""):
            self.assertFalse(offer.is_plain_yes(text), text)

    def test_card_renders_owner_and_checked_facts(self):
        text = self.card([you(), pointer()])["text"]
        lines = text.split("\n")
        self.assertEqual(lines[0], "Record 2 facts?")
        self.assertIn("1. The owner decided X.", lines)
        self.assertIn("   source: you, this session", lines)
        self.assertIn("   STO-306 brief: adds a line", lines)
        self.assertIn("   bundle: yes", lines)
        self.assertIn("2. PR #1 merged.", lines)
        self.assertIn("   source: PR #1 — checked: supported", lines)
        self.assertEqual(lines[-1], "Reply yes to record them, or no and what to change.")

    def test_dirty_adds_last_line(self):
        text = self.card([you()], dirty=True)["text"]
        self.assertTrue(text.endswith("Your checkout has uncommitted changes: I'll record this after you commit."))
        self.assertIn("Reply yes to record it, or no and what to change.", text)

    def test_unsupported_fact_listed_not_counted(self):
        bad = pointer(verdict="unsupported", citation="PR #1 is open", epics=[], bundle="no")
        text = self.card([you(), bad])["text"]
        self.assertTrue(text.startswith("Record 1 fact?"))
        self.assertIn("2. not recorded: PR #1 merged. — PR #1 is open", text)

    def test_pointer_source_requires_check(self):
        bad = pointer()
        bad["check"] = None
        with self.assertRaises(Invalid):
            self.card([bad])

    def test_you_source_rejects_check(self):
        bad = you()
        bad["check"] = {"verdict": "supported", "citation": "c"}
        with self.assertRaises(Invalid):
            self.card([bad])

    def test_validation_rules(self):
        cases = {
            "dup ids": [you("F1"), you("F1")],
            "multiline": [dict(you(), fact="a\nb")],
            "bad verdict": [pointer(verdict="maybe")],
            "empty citation": [pointer(citation=" ")],
            "unsupported with epics": [pointer(verdict="unsupported")],
            "records nothing": [you(epics=[], bundle="no")],
            "bad bundle": [you(bundle="maybe")],
            "bad epic key": [you(epics=[epic("sto-1", BRIEF_X)])],
            "empty diff": [you(epics=[dict(epic("STO-1", BRIEF_X), diff="")])],
        }
        for label, facts in cases.items():
            with self.subTest(label), self.assertRaises(Invalid):
                self.card(facts)

    def test_prompt_before_card_fails(self):
        self.say("yes", at=T0)
        made = self.card([you()], at=T1)
        ok, why = offer.confirm(self.repo, self.session, made["card"])
        self.assertFalse(ok)
        self.assertIn("no answer after the card", why)

    def test_yes_after_card_confirms(self):
        made = self.card([you()])
        self.say("yes")
        ok, _ = offer.confirm(self.repo, self.session, made["card"])
        self.assertTrue(ok)
        self.assertEqual(self.state(made), "confirmed")

    def test_not_plain_yes_fails(self):
        made = self.card([you()])
        self.say("yes but drop STO-12")
        ok, _ = offer.confirm(self.repo, self.session, made["card"])
        self.assertFalse(ok)
        self.assertEqual(self.state(made), "proposed")

    def test_missing_prompt_record_fails(self):
        made = self.card([you()])
        ok, why = offer.confirm(self.repo, self.session, made["card"])
        self.assertFalse(ok)
        self.assertIn("no prompt recorded", why)

    def test_digest_mismatch_fails(self):
        made = self.card([you()])
        self.say("yes")
        path = Path(made["path"])
        data = json.loads(path.read_text(encoding="utf-8"))
        data["facts"][0]["fact"] = "Something else."
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertFalse(offer.confirm(self.repo, self.session, made["card"])[0])

    def test_confirmed_card_skips_prompt_rules(self):
        made = self.card([you()])
        self.say("yes")
        self.assertTrue(offer.confirm(self.repo, self.session, made["card"])[0])
        self.say("later", at="2026-12-24T10:09:00+00:00")
        self.assertTrue(offer.confirm(self.repo, self.session, made["card"])[0])

    def test_applied_card_refused(self):
        made = self.card([you()])
        self.say("yes")
        offer.confirm(self.repo, self.session, made["card"])
        offer.apply_begin(self.repo, self.session, made["card"])
        offer.apply_end(self.repo, self.session, made["card"], "applied")
        self.assertEqual(self.state(made), "applied")
        self.assertFalse(offer.confirm(self.repo, self.session, made["card"])[0])
        with self.assertRaises(Invalid):
            offer.apply_begin(self.repo, self.session, made["card"])

    def test_apply_end_outcomes(self):
        for outcome, state in (("waiting", "confirmed"), ("stale", "discarded"), ("discarded", "discarded")):
            made = self.card([you()])
            self.say("yes")
            offer.confirm(self.repo, self.session, made["card"])
            offer.apply_end(self.repo, self.session, made["card"], outcome)
            self.assertEqual(self.state(made), state, outcome)
        with self.assertRaises(Invalid):
            offer.apply_end(self.repo, self.session, made["card"], "bogus")

    def test_new_card_supersedes_proposed(self):
        a = self.card([you()], at=T0)
        self.say("no, change X", at=T1)
        b = self.card([you()], at="2026-12-24T10:10:00+00:00")
        self.say("yes", at="2026-12-24T10:15:00+00:00")
        self.assertFalse(offer.confirm(self.repo, self.session, a["card"])[0])
        self.assertTrue(offer.confirm(self.repo, self.session, b["card"])[0])

    def test_new_card_keeps_confirmed(self):
        a = self.card([you()], at=T0)
        self.say("yes", at=T1)
        self.assertTrue(offer.confirm(self.repo, self.session, a["card"])[0])
        self.card([you()], at="2026-12-24T10:10:00+00:00")
        self.assertTrue(offer.confirm(self.repo, self.session, a["card"])[0])
        offer.apply_begin(self.repo, self.session, a["card"])

    def test_apply_begin_requires_confirmed(self):
        made = self.card([you()])
        with self.assertRaises(Invalid):
            offer.apply_begin(self.repo, self.session, made["card"])

    def test_discarded_card_cannot_confirm(self):
        made = self.card([you()])
        self.assertEqual(offer.discard(self.repo, self.session), 1)
        self.say("yes")
        self.assertFalse(offer.confirm(self.repo, self.session, made["card"])[0])
        self.assertEqual(offer.discard(self.repo, self.session), 0)

    def test_other_session_prompt_does_not_confirm(self):
        made = self.card([you()])
        self.say("yes", session="sess-B")
        ok, why = offer.confirm(self.repo, self.session, made["card"])
        self.assertFalse(ok)
        self.assertIn("no prompt recorded", why)
        self.assertFalse(offer.confirm(self.repo, "sess-B", made["card"])[0])

    def test_session_id_is_sanitised(self):
        self.assertEqual(offer.offers_dir(self.repo, "a/b c").name, "a_b_c")

    def test_stale_epics_per_brief(self):
        x = run("rev-parse", "HEAD:" + BRIEF_X, cwd=self.repo)
        y = run("rev-parse", "HEAD:" + BRIEF_Y, cwd=self.repo)
        made = self.card([you(epics=[epic("STO-306", BRIEF_X, x), epic("STO-67", BRIEF_Y, y)])])
        card = json.loads(Path(made["path"]).read_text(encoding="utf-8"))
        self.assertEqual(offer.stale_epics(self.repo, card, "main"), [])
        (self.repo / BRIEF_X).write_text("changed\n", encoding="utf-8")
        run("commit", "-qam", "change x", cwd=self.repo)
        run("push", "-q", "origin", "main", cwd=self.repo)
        self.assertEqual(offer.stale_epics(self.repo, card, "main"), ["STO-306"])

    def test_stale_missing_brief(self):
        gone = epic("STO-9", "knowledge/epic/none.md", "")
        card = {"facts": [you(epics=[gone, epic("STO-8", "knowledge/epic/none2.md", "abc")])]}
        self.assertEqual(offer.stale_epics(self.repo, card, "main"), ["STO-8"])

    def checked_worker(self, accept=True, terminate=False):
        state = Path(self.temp.name) / ("rt-%d" % (accept + 2 * terminate)) / "state.json"
        rt = runtime.Runtime(state, support.Clock())
        rt.init(run="offer-x", ticket="offer")
        facts_file = Path(self.temp.name) / "facts.json"
        facts_file.write_text(json.dumps({"facts": [
            {"id": "F1", "fact": "PR #1 merged.", "evidence": "gh pr view 1", "epics": ["STO-67"]}]}), encoding="utf-8")
        prepared = rt.prepare("fact-check", {"facts": str(facts_file)})
        key = prepared["worker"]
        rt.attach(key, "agent-" + key)
        rt.publish(key, {"report": "checked", "facts": [
            {"id": "F1", "verdict": "supported", "source": "reproducible", "narrowed": None, "citation": "MERGED"}]})
        rt.consume(key)
        if accept:
            rt.accept(key)
        if terminate:
            with rt.transaction() as data:
                data["workers"][key]["terminated"] = True
        return state, key

    def test_verdicts_from_accepted_check(self):
        state, key = self.checked_worker()
        self.assertEqual(offer.verdicts(state, key), [
            {"id": "F1", "verdict": "supported", "source": "reproducible", "narrowed": None, "citation": "MERGED"}])

    def test_verdicts_refuse_unaccepted_or_terminated(self):
        state, key = self.checked_worker(accept=False)
        with self.assertRaises(Invalid):
            offer.verdicts(state, key)
        state, key = self.checked_worker(terminate=True)
        with self.assertRaises(Invalid):
            offer.verdicts(state, key)

    def test_cli_card_and_discard(self):
        offer_json = Path(self.temp.name) / "offer.json"
        offer_json.write_text(json.dumps({"dirty": False, "facts": [you()]}), encoding="utf-8")
        base = [sys.executable, str(SCRIPTS / "offer.py"), "--session", self.session]
        done = subprocess.run(base + ["card", "--input", str(offer_json)], cwd=str(self.repo),
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)["card"].startswith("offer-"))
        done = subprocess.run(base + ["discard"], cwd=str(self.repo), capture_output=True, encoding="utf-8")
        self.assertEqual(json.loads(done.stdout), {"discarded": 1})
        done = subprocess.run(base + ["apply-begin", "--card", "nope"], cwd=str(self.repo),
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 2)
        self.assertIn("error", json.loads(done.stderr))


if __name__ == "__main__":
    unittest.main()
