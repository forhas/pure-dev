"""Epic convergence: goal-based closure, filing rules, verified follow-ups, artifact-bound
PR claims, premise checks, the prose correction cap and the follow-up circuit breaker.

Synthetic epics and tickets only; no client data, live providers or spawned agents.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import test_review_repair as repair
from test_lean_workflow import runtime, workflow, ROOT, account_findings
import corrections
import recording
import scope
import ticket_model

FIXTURE = ROOT / "scripts/fixtures/evaluation"


def write_lf(path, text):
    """UTF-8/LF on both platforms; `Path.write_text(newline=)` needs Python 3.10."""
    with open(str(path), "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)

class PremiseHeadingTests(unittest.TestCase):
    def test_premises_end_at_the_next_heading_in_either_form(self):
        for opener in ("## Premises to verify", '<h2 color="orange">Premises to verify</h2>'):
            for closer in ("## Context", '<h2 color="gray">Context</h2>'):
                text = "\n".join(["# T", opener, "- the retry path exists", closer, "- Constraints: not a premise"])
                self.assertEqual(scope.premise_items(text), ["the retry path exists"], (opener, closer))
        self.assertEqual(scope.premise_items("## Context\n- a bullet\n"), [])

    def test_a_premise_with_invisible_characters_is_the_one_a_person_reads(self):
        text = "## Premises to verify\n\n- The fix in #\u200b12 still holds\n"
        self.assertEqual(scope.premise_items(text), ["The fix in #12 still holds"])
        for quoted in ("The fix in #12 still holds", "The fix in #\u200b12 still holds"):
            self.assertEqual(scope.premise_problems(text, [{"text": quoted, "verdict": "holds", "evidence": "git log"}]), [])


class SubmoduleInitTests(unittest.TestCase):
    def test_nothing_to_do_is_silent_and_a_failure_is_a_warning_never_an_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(workflow.init_submodules(tmp), "")
            (Path(tmp) / ".gitmodules").write_text('[submodule "x"]\n\tpath = x\n\turl = ./nowhere\n', encoding="utf-8")
            self.assertIn("submodules not initialised", workflow.init_submodules(tmp))   # tmp is no git worktree


class FilingRuleTests(unittest.TestCase):
    base = {"id": "code:1", "action": "file", "rationale": "separate work", "evidence": "finding text",
            "criterion": 2, "absorb_class": "none", "blocks_goal": "no", "blocks_goal_reason": "unrelated debt"}

    def test_a_complete_file_disposition_is_allowed(self):
        self.assertEqual(scope.disposition_problems(self.base), [])

    def test_mandatory_absorb_cases_cannot_be_filed(self):
        for name in scope.ABSORB_CLASSES:
            with self.subTest(absorb_class=name):
                problems = scope.disposition_problems({**self.base, "absorb_class": name})
                self.assertTrue(any(p.startswith("mandatory absorb") for p in problems), problems)

    def test_file_requires_criterion_absorb_check_and_goal_judgment(self):
        for missing in ("criterion", "absorb_class", "blocks_goal", "blocks_goal_reason"):
            value = dict(self.base); value.pop(missing)
            with self.subTest(missing=missing):
                self.assertTrue(scope.disposition_problems(value))

    def test_size_criterion_needs_the_threshold_or_a_second_design_question(self):
        size = {**self.base, "criterion": "3", "changed_lines": 150}
        self.assertTrue(scope.disposition_problems(size))
        self.assertEqual(scope.disposition_problems({**size, "changed_lines": 900}), [])
        self.assertEqual(scope.disposition_problems(size, threshold=100), [])
        self.assertEqual(scope.disposition_problems({**size, "second_design_question": "which queue owns retries"}), [])

    def test_no_consumer_drop_records_its_reopen_trigger(self):
        drop = {"id": "code:2", "action": "drop", "no_consumer": True}
        self.assertTrue(scope.disposition_problems(drop))
        self.assertEqual(scope.disposition_problems({**drop, "reopen_trigger": "customer re-enables path"}), [])


class JudgmentTests(unittest.TestCase):
    setUp = repair.ReviewRepairTests.setUp
    config = repair.ReviewRepairTests.config
    prepare = repair.ReviewRepairTests.prepare
    result = repair.ReviewRepairTests.result
    resolve = repair.ReviewRepairTests.resolve
    run_git = repair.ReviewRepairTests.run_git
    log = repair.ReviewRepairTests.log
    reviewed = repair.ReviewRepairTests.reviewed
    finding = staticmethod(repair.ReviewRepairTests.finding)
    published = repair.ReviewRepairTests.published

    def test_runtime_refuses_filing_the_tickets_own_gap_and_counts_goal_judgments(self):
        value = self.result(); value["claims"]["findings"] = [self.finding()]
        key = self.published(value)
        index = self.rt.result_view(key)
        for page in range(1, index["findings"]["pages"] + 1): self.rt.result_view(key, page=page)
        filed = {"id": "claims:1", "action": "file", "rationale": "known limitation", "evidence": "finding",
                 "criterion": 1, "absorb_class": "own-feature", "blocks_goal": "no", "blocks_goal_reason": "later"}
        judgment = {"result_sha256": index["result_sha256"], "dispositions": [filed]}
        with self.assertRaisesRegex(runtime.Invalid, "mandatory absorb"): self.rt.judge_findings(key, judgment)
        filed["absorb_class"] = "none"
        self.rt.judge_findings(key, judgment)
        metrics = self.rt.summary()["scope"]
        self.assertEqual(metrics["dispositions"], {"file": 1})
        self.assertEqual(metrics["filed_by_blocks_goal"], {"no": 1})

    def test_configured_threshold_governs_the_size_criterion(self):
        value = self.result(); value["claims"]["findings"] = [self.finding()]
        key = self.published(value)
        index = self.rt.result_view(key)
        for page in range(1, index["findings"]["pages"] + 1): self.rt.result_view(key, page=page)
        judgment = {"result_sha256": index["result_sha256"], "dispositions": [
            {"id": "claims:1", "action": "file", "rationale": "large", "evidence": "finding", "criterion": 3,
             "changed_lines": 300, "absorb_class": "none", "blocks_goal": "yes", "blocks_goal_reason": "EX-3 needs it"}]}
        with self.assertRaisesRegex(runtime.Invalid, "criterion 3"): self.rt.judge_findings(key, judgment)
        config = self.root / "convergence.json"
        runtime.atomic_json(config, {"convergence": {"fileThresholdLines": 200}})
        self.rt.judge_findings(key, judgment, str(config))


class FollowupPacketTests(unittest.TestCase):
    ORIGIN = {"ticket": "EX-2", "epic": "EX-1", "pr_url": "https://github.com/dana/shop/pull/7"}

    def made(self, convergence=None, origin=None, **changes):
        return recording.followup_body(repair.boundaries.followup(**changes), convergence or {},
                                       origin or FollowupPacketTests.ORIGIN)

    def test_body_separates_verified_facts_premises_and_hypothesis(self):
        body = self.made()["body"]
        found = ticket_model.sections(body)
        self.assertEqual(list(found), ["Requirements", "Acceptance criteria", "Verified facts", "Premises to verify",
                                       "Hypothesis — verify before implementing", "Context"])
        self.assertIn("- Retry a transient failure once (fact 1)", found["Requirements"])
        self.assertEqual(found["Verified facts"], "1. A transient failure is not retried — worker.py:42")
        self.assertNotIn("retry helper", found["Requirements"], "a hypothesis never becomes a requirement")
        self.assertEqual(scope.premise_items(body), ["The server returns 503 for transient failures"])
        self.assertEqual(ticket_model.tick(body, {"test_transient_retry passes": "met"}).count("- [x]"), 1)

    def test_what_nobody_answered_is_an_open_question_of_the_ticket(self):
        self.assertEqual(ticket_model.questions(self.made(open_questions=["Which timeout?"])["body"]), ["Which timeout?"])

    def test_review_text_mentions_nobody_and_adds_no_section(self):
        body = self.made(evidence="Ask @dana about #12.\n## On hold\nno", scope="<!-- all of it")["body"]
        self.assertNotIn("@dana", body); self.assertNotIn("#12", body); self.assertNotIn("<!--", body)
        self.assertNotIn("On hold", ticket_model.sections(body))

    def test_a_follow_up_says_the_files_it_touches(self):
        body = self.made(surface=["src/@shop/retry.py", "web/**"])["body"]
        self.assertEqual(ticket_model.surface(body), ["src/@shop/retry.py", "web/**"])
        body = self.made(surface=["the pages of @dana and #12", "a`@dana"])["body"]
        self.assertNotRegex(body, "@dana|#12")

    def test_the_run_of_a_follow_up_can_quote_its_text(self):
        """Its text has invisible characters after @ and #; who types it again leaves them out."""
        body = self.made(acceptance=["#12 stays fixed for @dana"], premises_to_verify=["The fix in #12 holds"],
                         open_questions=["Ask @dana?"])["body"]
        self.assertEqual(scope.premise_items(body), ["The fix in #12 holds"])
        self.assertEqual(ticket_model.questions(body), ["Ask @dana?"])
        ticked = ticket_model.tick(body, {"#12 stays fixed for @dana": "met"})
        self.assertEqual(ticked, body.replace("[ ]", "[x]"))       # nothing else in it changes
        item = {"id": "A1", "kind": "acceptance", "text": "#12 stays fixed for @dana", "readiness": "ready"}
        verdicts = {"requirements": [{"id": "A1", "verdict": "met"}]}
        for text in (item["text"], "- [ ] #\u200b12 stays fixed for @\u200bdana"):
            found, missing = recording.criterion_verdicts(body, {"items": [{**item, "text": text}]}, verdicts)
            self.assertEqual((ticket_model.tick(body, found), missing), (ticked, []))
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "ticket.md"; write_lf(source, body)
            rt = runtime.Runtime(Path(folder) / "state.json"); rt.init("quoted", "EX-3")
            rt.requirements(source, {"source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                                     "reviewed_whole_ticket": True, "items": [item]})

    def test_uncited_requirement_and_missing_goal_judgment_are_refused(self):
        for changes in ({"requirements": ["Retry once"]}, {"requirements": [{"text": "Retry", "facts": []}]},
                        {"requirements": [{"text": "Retry", "facts": [2]}]}, {"requirements": []},
                        {"verified_facts": [{"fact": "x", "citation": ""}]}, {"verified_facts": []},
                        {"blocks_goal": {"value": "maybe", "reason": "x"}}, {"blocks_goal": {"value": "yes"}},
                        {"acceptance": []}, {"type": "chore"}, {"title": " "}, {"title": "[EX-3] Bound retry"}, {"waits_for": ["soon"]},
                        {"lands_with": "soon"}, {"open_questions": "Which?"}, {"depends": []}):
            with self.subTest(changes=changes), self.assertRaises(ValueError): self.made(**changes)

    RULES = {"destinations": [{"match": "security", "to": "epic:EX-90"}, {"match": "gate", "to": "epic"},
                              {"match": "wish", "to": "backlog"}, {"match": "same", "to": "epic:EX-1"}],
             "metaDestination": "epic:EX-80", "nonGoalDestination": "epic:EX-70"}

    def test_who_decides_about_a_follow_up(self):
        """(blocks the goal, labels, config) -> the epic it joins, or the one proposed to the owner."""
        for goal, labels, config, joins, proposed in (
                ("yes", [], {}, "EX-1", None), ("no", [], {}, "", "EX-1"),
                ("no", ["Security"], self.RULES, "EX-90", None), ("yes", ["security"], self.RULES, "EX-90", None),
                ("no", ["gate"], self.RULES, "EX-1", None), ("yes", ["wish"], self.RULES, "", "EX-1"),
                ("no", [], self.RULES, "", "EX-70"), ("no", ["meta"], self.RULES, "", "EX-80"),
                ("yes", ["META"], {}, "", None), ("yes", ["meta"], {"metaDestination": "epic:EX-1"}, "", None),
                ("yes", ["meta", "same"], self.RULES, "", None)):
            with self.subTest(goal=goal, labels=labels, config=bool(config)):
                got = self.made(config, blocks_goal={"value": goal, "reason": "because"}, labels=labels)
                self.assertEqual((got["epic"], got["to_decide"]), (joins, not joins))
                self.assertEqual(re.findall("Proposed epic: (.+)", got["body"]), [proposed] if proposed else [])
        got = self.made(blocks_goal={"value": "yes", "reason": "x"}, origin={**self.ORIGIN, "epic": None})
        self.assertEqual((got["epic"], got["to_decide"]), ("", True))
        self.assertNotIn("Proposed epic", got["body"])

    def test_a_follow_up_never_waits_for_the_epic_it_goes_into(self):
        for goal in ("yes", "no"):      # joins it, or proposes it
            with self.subTest(goal), self.assertRaisesRegex(ValueError, "its own epic"):
                self.made(blocks_goal={"value": goal, "reason": "x"}, waits_for=["EX-1"])


class PrClaimTests(unittest.TestCase):
    facts = {"requirement": "Bound retries", "behavior": ["Retries once"], "validation": ["Suite passed"],
             "risks": [], "mandatory": []}

    def test_the_fixture_false_quantitative_claim_fails_rendering(self):
        body = (FIXTURE / "pr-body.md").read_text(encoding="utf-8")
        claim = next(line for line in body.splitlines() if "registry lookups" in line)
        with self.assertRaisesRegex(ValueError, "artifact"):
            recording.pr_body({**self.facts, "behavior": [claim]})

    def test_artifact_references_and_measured_facts_pass(self):
        referenced = "Memoization removes 50% of registry lookups (artifact: test_lookup_reduction_claim)"
        recording.pr_body({**self.facts, "behavior": [referenced]})
        measured = {"kind": "ratio", "numerator": 3, "denominator": 6, "unit": "lookups",
                    "population": "fixture workload", "source": "oracle/test_scheduler.py"}
        recording.pr_body({**self.facts, "behavior": {"lookups": measured}})
        for harmless in ("Fixes EX-12 and HTTP 404 handling in v2.3", "Adds retries to worker 2"):
            recording.pr_body({**self.facts, "behavior": [harmless]})
        for figure in ("3x faster", "cuts 120 ms", "saves 4 KB", "removes 2 round-trips"):
            with self.subTest(figure=figure), self.assertRaises(ValueError):
                recording.pr_body({**self.facts, "validation": [figure]})

    def test_body_budget_warns_without_failing(self):
        with tempfile.TemporaryDirectory() as temp:
            facts = Path(temp) / "facts.json"
            runtime.atomic_json(facts, {**self.facts, "behavior": ["Retries once. " * 400]})
            config = Path(temp) / "config.json"
            runtime.atomic_json(config, {"convergence": {"prBodyBudget": 500}})
            result = workflow.render_pr_body(str(facts), str(Path(temp) / "body.md"), str(config))
            self.assertIn("warning", result)
            small = workflow.render_pr_body(str(facts), str(Path(temp) / "body2.md"))
            self.assertIn("warning", small)
            runtime.atomic_json(config, {"convergence": {"prBodyBudget": 100000}})
            self.assertNotIn("warning", workflow.render_pr_body(str(facts), str(Path(temp) / "body3.md"), str(config)))


class PremiseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="premises-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.ticket = root / "ticket.md"
        write_lf(self.ticket, "## Requirements\n\n- Retry once\n\n## Premises to verify\n\n"
                               "- The server returns 503 for transient failures\n- The helper is unused\n\n"
                               "## Hypothesis — verify before implementing\n\n- Wrap the call\n")
        self.rt = runtime.Runtime(root / "state.json")
        self.rt.init("premises", "EX-2")
        self.rt.requirements(self.ticket, {
            "source_sha256": hashlib.sha256(self.ticket.read_bytes()).hexdigest(), "reviewed_whole_ticket": True,
            "items": [{"id": "R1", "kind": "requirement", "text": "Retry once", "readiness": "ready"}]})

    def check(self, verdict="holds", **extra):
        return [{"text": "The server returns 503 for transient failures", "verdict": "holds", "evidence": "api.py:10"},
                {"text": "The helper is unused", "verdict": verdict, "evidence": "grep shows 2 callers", **extra}]

    def test_readiness_waits_for_every_premise(self):
        self.assertIn("check every premise", " ".join(self.rt.ready()["reasons"]))
        with self.assertRaisesRegex(runtime.Invalid, "unchecked premise"): self.rt.premises(self.check()[:1])
        with self.assertRaisesRegex(runtime.Invalid, "correction"): self.rt.premises(self.check("false"))
        result = self.rt.premises(self.check("false", correction="comment posted: the helper has 2 callers"))
        self.assertEqual(result["false"], 1)
        self.assertTrue(self.rt.ready()["passed"])
        self.assertEqual(self.rt.summary()["scope"]["premises"], {"holds": 1, "false": 1})

    def test_a_moot_ticket_stops_with_a_drop_recommendation(self):
        result = self.rt.premises(self.check("moot"))
        self.assertEqual(result["action"], "stop and recommend drop")
        self.assertIn("recommend drop", " ".join(self.rt.ready()["reasons"]))

    def test_tickets_without_premises_are_unaffected(self):
        self.assertEqual(scope.premise_items("## Requirements\n\n- x\n"), [])
        self.assertEqual(scope.premise_items("## Premises to verify\n\nNone.\n"), [])


class ProseCapTests(unittest.TestCase):
    def test_third_prose_rewrite_of_one_claim_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            state = str(Path(temp) / "state.json")
            item = {"claim": "lookups", "method": "rewrite"}
            corrections.prose_cap(state, "review-1", [item])
            corrections.prose_cap(state, "review-2", [item])
            corrections.prose_cap(state, "review-2", [item])  # the same round again is idempotent
            with self.assertRaisesRegex(ValueError, "artifact reference or remove"):
                corrections.prose_cap(state, "review-3", [item])
            corrections.prose_cap(state, "review-3", [{"claim": "lookups", "method": "artifact"}])
            corrections.prose_cap(state, "review-3", [{"claim": "other", "method": "rewrite"}])
            with self.assertRaises(ValueError):
                corrections.prose_cap(state, "review-4", [{"claim": "x", "method": "reword"}])
            with self.assertRaisesRegex(ValueError, "claims finding names its claim"):
                corrections.prose_cap(state, "review-4", [{"id": "claims:1", "claim": None, "method": ""}])
            corrections.prose_cap(state, "review-4", [{"id": "code_review:1", "claim": None, "method": ""}])


class GenericityTests(unittest.TestCase):
    """Every project-specific rule is a config value or project file, with a neutral fallback."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="genericity-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def config(self, **convergence):
        path = self.root / "config.json"
        runtime.atomic_json(path, {"convergence": convergence})
        return str(path)

    def cli(self, *args):
        proc = subprocess.run([sys.executable, workflow.__file__, *args], capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_failure_mode_classes_come_from_config_then_project_file_then_neutral_fallback(self):
        listed = self.cli("failure-modes", "--config", self.config(failureModeClasses=["reentrancy", "access control"]),
                          "--project", str(self.root))
        self.assertEqual(listed["classes"], ["reentrancy", "access control"])
        write_lf(self.root / "threats.md", "# Threat model\n\nIntro prose.\n\n- client-acted verdicts\n1. upstream outage\n")
        referenced = self.cli("failure-modes", "--config", self.config(failureModeReference="threats.md"), "--project", str(self.root))
        self.assertEqual((referenced["classes"], referenced["source"]), (["client-acted verdicts", "upstream outage"], "threats.md"))
        neutral = self.cli("failure-modes", "--config", self.config(), "--project", str(self.root))
        self.assertEqual(neutral["source"], "neutral fallback")
        self.assertEqual(neutral["classes"], list(scope.NEUTRAL_FAILURE_MODES))
        for word in ("endpoint", "upstream", "customer", "DTO", "wire"):
            self.assertNotIn(word, " ".join(scope.NEUTRAL_FAILURE_MODES), "the fallback names no project type")
        write_lf(self.root / "empty.md", "no bullets here\n")
        with self.assertRaisesRegex(ValueError, "lists no classes"):
            scope.failure_mode_classes({"failureModeReference": "empty.md"}, str(self.root))

    def test_project_units_and_spec_citations_decide_what_a_figure_is(self):
        facts = {"requirement": "Seed window", "behavior": [], "validation": ["Suite passed"], "risks": [], "mandatory": []}
        units = ["bps", "ETH", "tests"]
        for claim in ("slippage stays under 32 bps", "seeds 1 ETH", "769 tests pass"):
            recording.pr_body({**facts, "behavior": [claim]})  # generic defaults do not know these units
            with self.subTest(claim=claim), self.assertRaisesRegex(ValueError, "artifact"):
                recording.pr_body({**facts, "behavior": [claim]}, units)
        recording.pr_body({**facts, "behavior": ["769 tests pass (artifact: forge test --json)"]}, units)
        recording.pr_body({**facts, "behavior": ["the seed window is 14 days (spec: §9)"]})
        for unsupported in ("latency fell 50% (spec: timeout §2)",
                            "the window is 14 days (spec: §9) and cuts 120 ms per call",
                            "(spec: §9) the window is 14 days"):
            with self.subTest(unsupported=unsupported), self.assertRaises(ValueError):
                recording.pr_body({**facts, "behavior": [unsupported]})
        with self.assertRaises(ValueError):
            recording.pr_body({**facts, "behavior": ["the seed window is 14 days"]})
        facts_file = self.root / "facts.json"
        runtime.atomic_json(facts_file, {**facts, "behavior": ["769 tests pass"]})
        with self.assertRaisesRegex(ValueError, "artifact"):
            workflow.render_pr_body(str(facts_file), str(self.root / "a.md"), self.config(figureUnits=units))
        workflow.render_pr_body(str(facts_file), str(self.root / "b.md"), self.config())

    def test_changed_lines_excludes_declared_generated_paths(self):
        repo = self.root / "repo"; repo.mkdir()
        git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
        git("init", "-q"); git("config", "user.email", "t@example.invalid"); git("config", "user.name", "t")
        write_lf(repo / "src.txt", "a\n"); git("add", "."); git("commit", "-qm", "base"); git("branch", "base")
        (repo / "gen").mkdir()
        write_lf(repo / "src.txt", "a\nb\nc\n")
        write_lf(repo / "gen" / "out.json", "x\n" * 900)
        write_lf(repo / "package-lock.json", "y\n" * 50)
        git("add", "."); git("commit", "-qm", "change")
        counted = self.cli("changed-lines", "--worktree", str(repo), "--base", "base",
                           "--config", self.config(generatedPaths=["gen/", "*-lock.json"]))
        self.assertEqual(counted["changed_lines"], 2)
        self.assertEqual(counted["excluded_generated"], {"gen/out.json": 900, "package-lock.json": 50})
        self.assertEqual(self.cli("changed-lines", "--worktree", str(repo), "--base", "base")["changed_lines"], 952)

    def test_changed_lines_survives_a_non_utf8_tracked_name(self):
        repo = self.root / "raw"; repo.mkdir()
        git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
        git("init", "-q"); git("config", "user.email", "t@example.invalid"); git("config", "user.name", "t")
        write_lf(repo / "a.txt", "a\n"); git("add", "."); git("commit", "-qm", "base"); git("branch", "base")
        try:
            name = os.fsencode(str(repo)) + b"/gen-\xff.txt"
            with open(name, "wb") as stream: stream.write(b"x\n" * 3)
        except (OSError, ValueError):
            self.skipTest("this filesystem refuses non-UTF-8 names")
        write_lf(repo / "a.txt", "a\nb\n"); git("add", "-A"); git("commit", "-qm", "change")
        counted = self.cli("changed-lines", "--worktree", str(repo), "--base", "base",
                           "--config", self.config(generatedPaths=["gen-*"]))
        self.assertEqual(counted["changed_lines"], 1)
        self.assertEqual(list(counted["excluded_generated"].values()), [3])

    def test_routing_rules_then_meta_then_goal_judgment(self):
        conv = {"destinations": [{"match": "severity:(critical|high)", "to": "epic:EX-90"}, {"match": "wish", "to": "related"}],
                "metaDestination": "epic:EX-80", "nonGoalDestination": "epic:EX-70"}
        for goal, labels, config, destination, accepted in (
                ("no", ["severity:critical"], conv, "epic:EX-90", True), ("yes", ["SEVERITY:HIGH"], conv, "epic:EX-90", True),
                ("yes", ["wish"], conv, "related", False), ("yes", ["meta"], conv, "epic:EX-80", False),
                ("yes", ["severity:low"], conv, "epic", True), ("no", [], conv, "epic:EX-70", False),
                ("no", [], {}, "backlog", False), ("no", ["meta"], {}, "backlog", False)):
            with self.subTest(goal=goal, labels=labels):
                found = scope.route_followup(goal, labels, config)
                self.assertEqual((found[0], found[2]), (destination, accepted))
        self.assertTrue(scope.disposition_problems({"action": "drop", "labels": "security"}))

    def test_declared_folds_round_trip_from_packet_to_scan(self):
        body = FollowupPacketTests.made(self, lands_with="EX-7")["body"]
        pages = self.root / "pages.json"
        runtime.atomic_json(pages, [{"key": "EX-8", "text": body}, {"key": "EX-9", "text": "please fold into EX-70 later"},
                                    {"key": "EX-10", "text": "Land before [EX-7], it shares the schema"},
                                    {"key": "EX-11", "text": "land with EX-7-hotfix branch"},
                                    {"key": "EX-12", "text": "merge into EX-7."},
                                    {"key": "EX-13", "text": "Do not land with EX-7; it must not merge into EX-7"},
                                    {"key": "EX-14", "text": "never fold into EX-7. Update: land with EX-7 after all"},
                                    {"key": "EX-7", "text": "fold into EX-7"}])
        found = self.cli("fold-scan", "--ticket", "EX-7", "--pages", str(pages))["declared"]
        self.assertEqual([f["key"] for f in found], ["EX-8", "EX-10", "EX-12", "EX-14"])

    def test_schema_declares_every_new_key(self):
        schema = json.loads((ROOT / "plugins/notion-dev/schema/notion-dev.config.schema.json").read_text(encoding="utf-8"))
        keys = schema["properties"]["convergence"]["properties"]
        for key in ("failureModeClasses", "failureModeReference", "figureUnits", "generatedPaths",
                    "destinations", "metaDestination", "briefRetrieveShare"):
            self.assertIn(key, keys)
        self.assertFalse(schema["properties"]["convergence"]["additionalProperties"])


if __name__ == "__main__":
    unittest.main()
