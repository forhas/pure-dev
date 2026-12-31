"""Epic convergence: goal-based closure, filing rules, verified follow-ups, artifact-bound
PR claims, premise checks, the prose correction cap and the follow-up circuit breaker.

Synthetic epics and tickets only; no client data, live providers or spawned agents.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_review_repair as repair
from test_lean_workflow import runtime, workflow, ROOT, account_findings
import corrections
import recording
import scope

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

    def test_destination_routes_non_goal_work_off_the_epic(self):
        self.assertEqual(scope.destination_problems("yes", "epic"), [])
        self.assertTrue(scope.destination_problems("yes", "backlog"))
        for good in ("backlog", "related", "epic:EX-90"):
            self.assertEqual(scope.destination_problems("no", good, "EX-1"), [])
        self.assertTrue(scope.destination_problems("no", "epic:EX-1", "EX-1"))
        self.assertTrue(scope.destination_problems("no", "epic"))
        self.assertTrue(scope.destination_problems("no", "epic:EX-1"), "an unknown source epic cannot be excluded")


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
    def packet(self, **changes):
        value = {"title": "Bound retry", "goal": "Keep failures bounded", "scope": "Worker retry only",
                 "evidence": "Accepted finding", "provenance": "Follow-up-of: EX-2 · finding-hash: abc",
                 "source": "https://example.invalid/pr/7", "decision": "file",
                 "verified_facts": [{"fact": "A transient failure is not retried", "citation": "worker.py:42"}],
                 "requirements": [{"text": "Retry a transient failure once", "facts": [1]}],
                 "premises_to_verify": ["The server returns 503 for transient failures"],
                 "hypothesis": ["Wrap the call in the existing retry helper"],
                 "blocks_goal": {"value": "no", "reason": "hardening outside the epic goal"},
                 "destination": "backlog", "source_epic": "EX-1",
                 "acceptance": ["test_transient_retry passes"], "edge_cases": [], "dependencies": [],
                 "open_questions": []}
        value.update(changes)
        return value

    def test_body_separates_verified_facts_premises_and_hypothesis(self):
        body = recording.followup_body(self.packet())["body"]
        order = [body.index(h) for h in ("## Requirements", "## Verified facts", "## Premises to verify",
                                         "## Hypothesis — verify before implementing", "## Context")]
        self.assertEqual(order, sorted(order))
        self.assertIn("(verified: fact 1)", body)
        self.assertIn("1. A transient failure is not retried — worker.py:42", body)
        requirements = body.split("## Acceptance Criteria")[0]
        self.assertNotIn("retry helper", requirements, "a hypothesis never becomes a requirement")
        self.assertIn("Blocks epic goal: no — hardening outside the epic goal", body)

    def test_uncited_requirement_and_missing_goal_judgment_are_refused(self):
        for changes in ({"requirements": ["Retry once"]}, {"requirements": [{"text": "Retry", "facts": []}]},
                        {"requirements": [{"text": "Retry", "facts": [2]}]},
                        {"verified_facts": [{"fact": "x", "citation": ""}]}, {"verified_facts": []},
                        {"blocks_goal": {"value": "maybe", "reason": "x"}},
                        {"destination": "epic"}, {"destination": "epic:EX-1"},
                        {"blocks_goal": {"value": "yes", "reason": "EX-3"}, "destination": "backlog"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                recording.followup_body(self.packet(**changes))
        recording.followup_body(self.packet(blocks_goal={"value": "yes", "reason": "EX-3 needs it"}, destination="epic"))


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
        conv = {"destinations": [{"match": "severity:(critical|high)", "to": "epic:EX-90"}],
                "metaDestination": "related", "nonGoalDestination": "backlog"}
        self.assertEqual(scope.route_followup("no", ["severity:critical"], conv)[0], "epic:EX-90")
        self.assertEqual(scope.route_followup("yes", ["SEVERITY:HIGH"], conv)[0], "epic:EX-90")
        self.assertEqual(scope.route_followup("yes", ["meta"], conv)[0], "related")
        self.assertEqual(scope.route_followup("yes", ["severity:low"], conv)[0], "epic")
        self.assertEqual(scope.route_followup("no", [], conv)[0], "backlog")
        self.assertEqual(scope.route_followup("no", ["meta"], {})[0], "backlog")
        self.assertTrue(scope.disposition_problems({"action": "drop", "labels": "security"}))

    def test_followup_destination_is_computed_under_config(self):
        packet = FollowupPacketTests.packet(self, labels=["severity:critical"], destination="backlog")
        conv = {"destinations": [{"match": "severity:critical", "to": "epic"}]}
        with self.assertRaisesRegex(ValueError, "destination must be 'epic'"):
            recording.followup_body(packet, conv)
        recording.followup_body({**packet, "destination": "epic"}, conv)  # routed, though blocks_goal is no
        with self.assertRaises(ValueError):
            recording.followup_body({**packet, "destination": "epic"})  # without config the goal judgment rules
        meta = FollowupPacketTests.packet(self, labels=["meta"], destination="epic",
                                          blocks_goal={"value": "yes", "reason": "tooling"})
        with self.assertRaisesRegex(ValueError, "meta.*source epic"):
            recording.followup_body(meta, {})

    def test_declared_folds_round_trip_from_packet_to_scan(self):
        body = recording.followup_body(FollowupPacketTests.packet(
            self, lands_with="EX-7", surface=["src/retry.py", "the retry setting"]))["body"]
        self.assertIn("## Surface\n\n- src/retry.py", body)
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
        with self.assertRaises(ValueError):
            recording.followup_body(FollowupPacketTests.packet(self, lands_with="soon"))

    def test_schema_declares_every_new_key(self):
        schema = json.loads((ROOT / "plugins/notion-dev/schema/notion-dev.config.schema.json").read_text(encoding="utf-8"))
        keys = schema["properties"]["convergence"]["properties"]
        for key in ("failureModeClasses", "failureModeReference", "figureUnits", "generatedPaths",
                    "destinations", "metaDestination", "briefRetrieveShare"):
            self.assertIn(key, keys)
        self.assertFalse(schema["properties"]["convergence"]["additionalProperties"])


if __name__ == "__main__":
    unittest.main()
