"""offer.py: the card lifecycle behind `new-info --offer` / `--apply`.

The code, not the model, decides whether the owner's reply was a plain yes after the card.
State runs against a throwaway repo with a bare `origin`.
"""
import copy
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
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


def rows_for(facts):
    """The accepted check's rows that match every pointer-sourced fact on the card."""
    return [{"id": item["id"], "verdict": item["check"]["verdict"], "source": "reproducible",
             "narrowed": item["fact"] if item["check"]["verdict"] == "narrowed" else None,
             "citation": item["check"]["citation"], "evidence": item["source"],
             "fact": "the wording before narrowing" if item["check"]["verdict"] == "narrowed" else item["fact"]}
            for item in facts if isinstance(item, dict) and item.get("source") != "you" and isinstance(item.get("check"), dict)]


class OfferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-offer-")
        self.addCleanup(self.temp.cleanup)
        self.repo = make_repo(self.temp.name)
        self.session = "sess-A"

    def card(self, facts, dirty=False, session=None, at=T0, checks="match"):
        checks = rows_for(facts) if checks == "match" else checks
        return offer.make_card(self.repo, session or self.session, {"dirty": dirty, "facts": facts}, at, checks)

    def assertUnbound(self, facts, checks, fact_id):
        with self.assertRaises(Invalid) as caught:
            self.card(facts, checks=checks)
        self.assertIn(fact_id, str(caught.exception))
        self.assertEqual(list(offer.offers_dir(self.repo, self.session).glob("card-*.json")), [])

    def test_card_binds_to_the_accepted_check(self):
        self.card([you(), pointer()])
        self.card([you()], checks=None)

    def test_card_refuses_a_verdict_the_check_did_not_give(self):
        rows = [dict(rows_for([pointer()])[0], verdict="unsupported")]
        self.assertUnbound([pointer()], rows, "F2")

    def test_card_refuses_a_citation_the_check_did_not_give(self):
        rows = [dict(rows_for([pointer()])[0], citation="PR #1 is open")]
        self.assertUnbound([pointer()], rows, "F2")

    def test_card_refuses_narrowed_wording_the_check_did_not_give(self):
        narrowed = dict(pointer(verdict="narrowed"), fact="PR #1 was approved.")
        rows = [dict(rows_for([narrowed])[0], narrowed="PR #1 was reviewed.")]
        self.assertUnbound([narrowed], rows, "F2")
        self.card([narrowed])

    def test_card_refuses_wording_the_check_did_not_check(self):
        for verdict in ("supported", "unverifiable"):
            with self.subTest(verdict):
                rows = [dict(rows_for([pointer(verdict=verdict)])[0], fact="PR #1 was opened.")]
                self.assertUnbound([pointer(verdict=verdict)], rows, "F2")

    def test_card_refuses_a_source_the_check_did_not_check(self):
        rows = [dict(rows_for([pointer()])[0], evidence="PR #2")]
        self.assertUnbound([pointer()], rows, "F2")

    def test_card_refuses_an_accepted_check_with_every_checked_fact_dropped(self):
        rows = rows_for([pointer()]) + rows_for([pointer(id="F3")])
        self.assertUnbound([you()], rows, "F2")
        self.assertUnbound([you()], rows, "F3")

    def test_card_refuses_to_drop_a_checked_fact(self):
        rows = rows_for([pointer()]) + rows_for([pointer(id="F3")])
        self.assertUnbound([pointer()], rows, "F3")
        self.assertUnbound([you(), dict(you(id="F3"))], rows_for([pointer(id="F3")]), "F3")

    def test_card_refuses_a_pointer_fact_the_check_did_not_cover(self):
        self.assertUnbound([pointer(), pointer(id="F4")], rows_for([pointer()]), "F4")

    def test_card_refuses_pointer_facts_without_a_check(self):
        self.assertUnbound([you(), pointer()], None, "F2")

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

    def test_unverifiable_fact_is_recorded_and_marked(self):
        unreached = pointer(verdict="unverifiable", citation="an email; not reachable read-only")
        text = self.card([unreached])["text"]
        self.assertTrue(text.startswith("Record 1 fact?"))
        self.assertIn("   source: PR #1 — unverifiable: an email; not reachable read-only", text.split("\n"))
        self.assertNotIn("checked: unverifiable", text)

    def test_unverifiable_fact_must_record_something(self):
        with self.assertRaises(Invalid):
            self.card([pointer(verdict="unverifiable", epics=[], bundle="no")])
        self.card([pointer(verdict="unverifiable", epics=[], bundle="bundle-only")])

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

    def test_stored_prompt_is_only_the_verdict(self):
        secret = "ship the private build to Acme on Friday"
        self.say(secret)
        saved = offer.offers_dir(self.repo, self.session) / "last-prompt.json"
        self.assertNotIn("Acme", saved.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), {"yes": False, "at": T1})
        self.say("yes")
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), {"yes": True, "at": T1})

    def test_record_without_yes_does_not_confirm(self):
        made = self.card([you()])
        saved = offer.offers_dir(self.repo, self.session) / "last-prompt.json"
        saved.write_text(json.dumps({"prompt": "yes", "at": T1}), encoding="utf-8")
        ok, why = offer.confirm(self.repo, self.session, made["card"])
        self.assertFalse(ok)
        self.assertEqual(self.state(made), "proposed")

    def test_record_prompt_prunes_stale_sessions(self):
        old = offer.offers_dir(self.repo, "sess-old")
        (old / "card-x.json").write_text("{}", encoding="utf-8")
        recent = offer.offers_dir(self.repo, "sess-recent")
        (recent / "card-y.json").write_text("{}", encoding="utf-8")
        stray = old.parent / "stray.txt"
        stray.write_text("not a session", encoding="utf-8")
        past = offer.time.time() - 15 * 86400
        for path in (old / "card-x.json", old, stray):
            os.utime(str(path), (past, past))
        aged = offer.time.time() - 13 * 86400
        os.utime(str(recent / "card-y.json"), (aged, aged))
        self.say("yes")
        self.assertFalse(old.exists())
        self.assertTrue((recent / "card-y.json").exists())
        self.assertTrue(stray.exists())
        self.assertTrue((offer.offers_dir(self.repo, self.session) / "last-prompt.json").exists())

    def test_prune_spares_the_calling_session(self):
        mine = offer.offers_dir(self.repo, self.session)
        (mine / "card-x.json").write_text("{}", encoding="utf-8")
        past = offer.time.time() - 15 * 86400
        os.utime(str(mine / "card-x.json"), (past, past))
        offer.prune_offers(self.repo, mine.name)
        self.assertTrue((mine / "card-x.json").exists())

    def test_prune_never_raises(self):
        offer.prune_offers(self.repo / "no-such-dir", "s")
        offer.prune_offers(None, "s")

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

    def test_pending_lists_confirmed_cards(self):
        waiting = self.card([you()], at=T0)
        self.say("yes", at=T1)
        offer.confirm(self.repo, self.session, waiting["card"])
        offer.apply_end(self.repo, self.session, waiting["card"], "waiting")
        self.card([you()], at="2026-12-24T10:10:00+00:00")
        done = self.card([you()], at="2026-12-24T10:11:00+00:00")
        self.say("yes", at="2026-12-24T10:12:00+00:00")
        offer.confirm(self.repo, self.session, done["card"])
        offer.apply_end(self.repo, self.session, done["card"], "applied")
        self.card([you()], session="sess-B")
        proposed = self.card([you()], at="2026-12-24T10:13:00+00:00")
        self.assertEqual(self.state(proposed), "proposed")
        self.assertEqual(offer.pending(self.repo, self.session), [{"card": waiting["card"], "created": T0}])
        offer.apply_end(self.repo, self.session, waiting["card"], "discarded")
        self.assertEqual(offer.pending(self.repo, self.session), [])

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

    def test_discard_keeps_confirmed(self):
        waiting = self.card([you()], at=T0)
        self.say("yes", at=T1)
        self.assertTrue(offer.confirm(self.repo, self.session, waiting["card"])[0])
        offer.apply_end(self.repo, self.session, waiting["card"], "waiting")
        proposed = self.card([you()], at="2026-12-24T10:10:00+00:00")
        self.assertEqual(offer.discard(self.repo, self.session), 1)
        self.assertEqual(self.state(proposed), "discarded")
        self.assertEqual(self.state(waiting), "confirmed")
        self.assertTrue(offer.confirm(self.repo, self.session, waiting["card"])[0])
        offer.apply_begin(self.repo, self.session, waiting["card"])

    def test_other_session_prompt_does_not_confirm(self):
        made = self.card([you()])
        self.say("yes", session="sess-B")
        ok, why = offer.confirm(self.repo, self.session, made["card"])
        self.assertFalse(ok)
        self.assertIn("no prompt recorded", why)
        self.assertFalse(offer.confirm(self.repo, "sess-B", made["card"])[0])

    def test_card_copied_to_another_session_does_not_confirm(self):
        made = self.card([you()])
        other = offer.offers_dir(self.repo, "sess-B")
        shutil.copy(made["path"], other / Path(made["path"]).name)
        offer.record_prompt(self.repo, "sess-B", "yes", T1)
        ok, why = offer.confirm(self.repo, "sess-B", made["card"])
        self.assertFalse(ok)
        self.assertIn("another session", why)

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
            {"id": "F1", "verdict": "supported", "source": "reproducible", "narrowed": None, "citation": "MERGED",
             "fact": "PR #1 merged.", "evidence": "gh pr view 1"}])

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
        done = subprocess.run(base + ["pending"], cwd=str(self.repo), capture_output=True, encoding="utf-8")
        self.assertEqual((done.returncode, json.loads(done.stdout)), (0, {"pending": []}), done.stderr)
        done = subprocess.run(base + ["apply-begin", "--card", "nope"], cwd=str(self.repo),
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 2)
        self.assertIn("error", json.loads(done.stderr))

    def test_cli_card_binds_pointer_facts_to_the_check(self):
        state, key = self.checked_worker()
        offer_json = Path(self.temp.name) / "offer.json"
        checked = dict(pointer(id="F1", citation="MERGED"), source="gh pr view 1")
        offer_json.write_text(json.dumps({"facts": [checked]}), encoding="utf-8")
        base = [sys.executable, str(SCRIPTS / "offer.py"), "--session", self.session, "card", "--input", str(offer_json)]
        for extra, says in (([], "need --state and --worker"), (["--state", str(state)], "together"),
                            (["--worker", key], "together")):
            done = subprocess.run(base + extra, cwd=str(self.repo), capture_output=True, encoding="utf-8")
            self.assertEqual(done.returncode, 2, extra)
            self.assertIn(says, json.loads(done.stderr)["error"], extra)
        done = subprocess.run(base + ["--state", str(state), "--worker", key], cwd=str(self.repo),
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        offer_json.write_text(json.dumps({"facts": [dict(checked, check={"verdict": "supported", "citation": "OPEN"})]}),
                              encoding="utf-8")
        done = subprocess.run(base + ["--state", str(state), "--worker", key], cwd=str(self.repo),
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 2)
        self.assertIn("F1", json.loads(done.stderr)["error"])


def payload_for(args, session="sess-A", cwd=None, agent=None, skill="notion-dev:new-info", tool="Skill"):
    data = {"session_id": session, "cwd": str(cwd or ROOT), "hook_event_name": "PreToolUse",
            "tool_name": tool, "tool_input": {"skill": skill, "args": args}}
    if agent:
        data["agent_type"] = agent
    return data


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-guard-")
        self.addCleanup(self.temp.cleanup)
        self.repo = make_repo(self.temp.name)
        (self.repo / ".claude").mkdir(exist_ok=True)
        (self.repo / ".claude/notion-dev.config.json").write_text("{}\n", encoding="utf-8")

    def check(self, args, env=None, **kw):
        kw.setdefault("cwd", self.repo)
        return offer.guard(payload_for(args, **kw), env or {})

    def test_other_tools_and_skills_allowed(self):
        self.assertFalse(offer.guard(payload_for("x", tool="Write"), {})[0])
        self.assertFalse(self.check("x", skill="superpowers:brainstorming")[0])

    def test_offer_allowed_interactive(self):
        self.assertFalse(self.check('"Tomer is PM" --source you --offer')[0])

    def test_bare_call_blocks(self):
        block, reason = self.check('"Tomer is PM"')
        self.assertTrue(block)
        self.assertIn("--offer", reason)

    def test_offer_with_rejected_flag_blocks(self):
        for extra in ("--route x", "--non-interactive", "--pr", "--spec-drift", "--apply c"):
            with self.subTest(extra):
                self.assertTrue(self.check('"f" --offer ' + extra)[0])

    def test_fact_text_flag_does_not_count(self):
        self.assertFalse(self.check('"the flag --apply was removed" --source you --offer')[0])

    def test_unparseable_args_block(self):
        block, reason = self.check('"unbalanced --offer')
        self.assertTrue(block)
        self.assertIn("could not read", reason)

    def test_launched_session_blocks(self):
        block, reason = self.check('"f" --offer', env={"NOTION_DEV_LAUNCHED": "1"})
        self.assertTrue(block)
        self.assertNotIn("This is a ticket run", reason)
        self.assertIn("launched", reason)

    def write_marker(self, name, age_minutes=0, **fields):
        runs = self.repo / ".claude/notion-dev/runs"
        runs.mkdir(parents=True, exist_ok=True)
        marker = runs / name
        body = {"state": "running", "claude_session": "sess-A", "non_interactive": True}
        body.update(fields)
        marker.write_text(json.dumps(body), encoding="utf-8")
        stamp = time.time() - age_minutes * 60
        os.utime(str(marker), (stamp, stamp))
        return marker

    def test_live_non_interactive_marker_blocks(self):
        (self.repo / ".claude/notion-dev/runs").mkdir(parents=True)
        (self.repo / ".claude/notion-dev/runs/bad.json").write_text("{", encoding="utf-8")
        self.write_marker("X-1.json")
        block, reason = self.check('"f" --offer')
        self.assertTrue(block)
        self.assertIn("non-interactive", reason)

    def test_finished_marker_does_not_block(self):
        self.write_marker("X-1.json", state="complete")
        self.assertFalse(self.check('"f" --offer')[0])

    def test_stale_marker_does_not_block(self):
        # A run whose marker stopped moving two hours ago is abandoned, not live: the
        # same STALE_MINUTES rule hooks/stop-guard.sh applies. Measured: a ticket run
        # whose PR merged without finalize kept blocking the card path for days.
        self.write_marker("X-1.json", age_minutes=offer.STALE_MINUTES + 1)
        self.assertFalse(self.check('"f" --offer')[0])
        self.write_marker("X-1.json", age_minutes=offer.STALE_MINUTES - 5)
        self.assertTrue(self.check('"f" --offer')[0])

    def test_interactive_live_run_may_offer(self):
        # The owner is present in an interactive run, and the card still needs their yes.
        self.write_marker("X-1.json", non_interactive=False)
        self.assertFalse(self.check('"f" --offer')[0])

    def test_other_sessions_marker_does_not_block(self):
        self.write_marker("X-1.json", claude_session="sess-B")
        self.assertFalse(self.check('"f" --offer')[0])

    def test_carlos_blocks(self):
        block, reason = self.check('"f" --offer', agent="notion-dev:carlos")
        self.assertTrue(block)
        self.assertIn("Carlos", reason)

    def test_apply_requires_confirmation(self):
        made = offer.make_card(self.repo, "sess-A", {"facts": [you()]}, T0)
        args = "--apply " + made["card"]
        block, reason = self.check(args)
        self.assertTrue(block)
        self.assertIn("plain yes", reason)
        offer.record_prompt(self.repo, "sess-A", "yes", T1)
        self.assertFalse(self.check(args)[0])
        self.assertEqual(json.loads(Path(made["path"]).read_text(encoding="utf-8"))["state"], "confirmed")
        self.assertTrue(self.check(args + " extra")[0])

    def test_apply_without_config_blocks(self):
        (self.repo / ".claude/notion-dev.config.json").unlink()
        block, reason = self.check("--apply offer-x")
        self.assertTrue(block)
        self.assertIn("notion-dev.config.json", reason)

    def cli(self, mode, text, cwd):
        return subprocess.run([sys.executable, str(SCRIPTS / "offer.py"), mode], input=text, cwd=str(cwd),
                              capture_output=True, encoding="utf-8")

    def test_record_prompt_cli_silent(self):
        done = self.cli("record-prompt", json.dumps({"session_id": "sess-A", "cwd": str(self.repo), "prompt": "yes"}), ROOT)
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        saved = self.repo / ".claude/notion-dev/offers/sess-A/last-prompt.json"
        self.assertIs(json.loads(saved.read_text(encoding="utf-8"))["yes"], True)
        saved.unlink()
        done = self.cli("record-prompt", "not json", self.repo)
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertFalse(saved.exists())

    def test_record_prompt_noop_without_config(self):
        (self.repo / ".claude/notion-dev.config.json").unlink()
        done = self.cli("record-prompt", json.dumps({"session_id": "s", "cwd": str(self.repo), "prompt": "yes"}), self.repo)
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertFalse((self.repo / ".claude/notion-dev").exists())
        plain = Path(self.temp.name) / "plain"
        plain.mkdir()
        done = self.cli("record-prompt", json.dumps({"session_id": "s", "cwd": str(plain), "prompt": "yes"}), plain)
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertEqual(list(plain.iterdir()), [])

    def test_hook_script_runs_guard(self):
        hook = ROOT / "plugins/notion-dev/hooks/new-info-hook.sh"
        # Git Bash on Windows, never System32's bash.exe (the WSL launcher).
        done = subprocess.run([shutil.which("bash") or "bash", str(hook), "guard"], input=json.dumps(payload_for('"Tomer is PM"', cwd=self.repo)),
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 2)
        self.assertIn("--offer", done.stderr)


if __name__ == "__main__":
    unittest.main()
