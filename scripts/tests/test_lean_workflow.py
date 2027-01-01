"""Generic offline regressions for the lean path; no client data or provider writes."""
from contextlib import ExitStack, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

import test_runtime as support
from test_runtime import runtime, telemetry, ROOT, account_findings  # noqa: F401 -- re-exported

sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import github
import ticket_store
import workflow


def claim_run(case, *args, **more):
    with case.board.online(): return workflow.claim(*args, **more)


def resume_run(case, repo, marker, ticket, state, worktree, branch, merged=False):
    """`resume_pr` with the pull request of `branch` on GitHub, merged as asked."""
    pull = {"number": 7, "state": "MERGED" if merged else "OPEN", "headRefName": branch, "isCrossRepository": False,
            "mergedAt": "2026-12-31T00:00:00Z" if merged else None, "mergeCommit": {"oid": "a" * 40} if merged else None}
    with case.board.online(), patch.object(workflow, "gh_values", return_value=[[pull]]):
        return workflow.resume_pr(repo, marker, ticket, state, worktree, branch, merged)


class LeanTests(unittest.TestCase):
    run_git = support.RuntimeTests.run_git
    prepare = support.RuntimeTests.prepare
    resolve = support.RuntimeTests.resolve
    log = support.RuntimeTests.log
    fresh = support.RuntimeTests.fresh
    record_result = support.RuntimeTests.record_result
    result = support.RuntimeTests.result
    complete = support.RuntimeTests.complete

    def setUp(self):
        support.RuntimeTests.build(self, "TEST-1")

    def config(self):
        directory = self.repo / ".claude"
        directory.mkdir(exist_ok=True)
        value = {"project": {"key": "TEST", "name": "Example"},
                 "tickets": {"repo": "dana/shop", "owner": "dana", "delivers": True}, "git": {"baseBranch": "main"},
                 "verify": {"steps": [{"name": "check", "cmd": "printf checked"}]}}
        runtime.atomic_json(directory / "notion-dev.config.json", value)
        return value

    def test_new_run_uses_schema_six(self):
        state = self.root / "new/state.json"
        runtime.Runtime(state).init("new", "TEST-1")
        self.assertEqual(runtime.read_json(state)["schema"], 6)

    def test_generated_contract_covers_whole_inventory_and_code_review(self):
        key = self.prepare()
        worker = runtime.read_json(self.state)["workers"][key]
        packet = runtime.read_json(worker["packet"])
        contract = packet["result_contract"]["required"]
        self.assertEqual({v["id"] for v in contract["requirements"]},
                         {v["id"] for v in self.inventory["items"]})
        self.assertIn("code_review", contract)
        self.assertIn("blocking_findings", contract)
        self.assertEqual(packet["result_contract"]["version"], runtime.RESULT_CONTRACT_VERSION)
        for name in runtime.AUDIT_FIELDS:
            self.assertEqual(set(contract[name]), {"status", "evidence", "findings"})

    def test_report_only_result_repairs_in_same_worker_without_redispatch(self):
        key = self.prepare()
        with self.assertRaisesRegex(runtime.Invalid, "requirements_complete"):
            self.rt.publish(key, {"report": "all done"})
        self.assertEqual(self.rt.inspect(key)["status"], "running")
        self.rt.publish(key, self.result())
        self.rt.consume(key)
        self.rt.accept(key)
        self.resolve(key)
        self.fresh(key)
        self.assertTrue(self.rt.merge_gate(key, self.repo)["passed"])
        self.assertEqual(len(runtime.read_json(self.state)["workers"]), 1)

    def test_each_required_field_is_checked_at_publication(self):
        key = self.prepare()
        worker = runtime.read_json(self.state)["workers"][key]
        for field in ("report", "requirements_complete", "requirements", "blocking_findings", "code_review",
                      "claims", "caveats", "triage"):
            with self.subTest(field=field):
                value = self.result(); del value[field]
                with self.assertRaises(runtime.Invalid):
                    runtime.validate_result(worker, value)
                with self.assertRaises(runtime.Invalid):
                    self.rt.publish(key, value)
                self.assertFalse(self.rt.inspect(key)["result_available"])

    def test_malformed_audits_repair_in_same_worker(self):
        key = self.prepare()
        invalid = [None, {}, {"status": "checked", "findings": [], "evidence": ""},
                   {"status": "NONE", "findings": [], "evidence": "scope"},
                   {"status": "checked", "findings": None, "evidence": "scope"},
                   {"status": "checked", "findings": [{}], "evidence": "scope"}]
        finding = {"finding": "unsupported claim", "disposition": "file", "rationale": "issue link",
                   "blocking": False, "obligation": "advisory", "resolved": False}
        for field, value in (("finding", ""), ("disposition", "waive"), ("rationale", None), ("blocking", "false"),
                             ("obligation", "optional"), ("resolved", "no")):
            invalid.append({"status": "checked", "evidence": "scope", "findings": [{**finding, field: value}]})
        for name in runtime.AUDIT_FIELDS:
            for audit in invalid:
                value = self.result(); value[name] = audit
                with self.subTest(audit=name, value=audit), self.assertRaises(runtime.Invalid):
                    self.rt.publish(key, value)
        self.rt.publish(key, self.result())
        self.assertTrue(self.rt.inspect(key)["result_available"])
        self.assertEqual(len(runtime.read_json(self.state)["workers"]), 1)

    def test_unverified_and_blocking_audits_are_honest_nonpassing_results(self):
        # Publication/acceptance can succeed without licensing merge; filing isn't a waiver.
        for name in runtime.AUDIT_FIELDS:
            for disposition in (None, "file", "drop", "absorb", "blocked"):
                case = LeanTests()
                try:
                    case.setUp(); key = case.prepare(); value = case.result()
                    if disposition is None:
                        value[name]["status"] = "unverified"
                    else:
                        value[name]["findings"] = [{"finding": "mandatory claim unresolved",
                            "disposition": disposition, "rationale": "still outstanding", "blocking": True,
                            "obligation": "mandatory", "resolved": False}]
                    value["report"] += name.upper() + ": NONE\n"
                    case.rt.publish(key, value)
                    report = case.rt.consume(key)["result"]["report"]
                    self.assertIn("COMPLETENESS: blocked", report)
                    self.assertNotIn(name.upper() + ": NONE", report)
                    self.assertIn(name.upper() + ": " + value[name]["status"] + "; findings="
                                  + str(len(value[name]["findings"])), report)
                    account_findings(case.rt, key); case.rt.accept(key); case.resolve(key); case.fresh(key)
                    self.assertEqual(case.rt.merge_gate(key, case.repo)["reasons"],
                                     ["claims/caveats/triage audits are unverified or have blocking findings"])
                finally:
                    case.doCleanups()

    def test_nonblocking_audit_is_preserved_and_rendering_is_idempotent(self):
        key = self.prepare(); value = self.result()
        value["caveats"]["findings"] = [{"finding": "release requires deployment",
            "disposition": "drop", "rationale": "release-only, not a merge prerequisite", "blocking": False,
            "obligation": "advisory", "resolved": False}]
        worker = runtime.read_json(self.state)["workers"][key]
        rendered = runtime.render_result(worker, value)
        self.assertEqual(runtime.render_result(worker, rendered), rendered)
        self.rt.publish(key, rendered); self.rt.consume(key)
        account_findings(self.rt, key); self.rt.accept(key); self.resolve(key); self.fresh(key)
        self.assertTrue(self.rt.merge_gate(key, self.repo)["passed"])

    def test_missing_duplicate_and_null_requirement_verdicts_are_rejected(self):
        key = self.prepare()
        for change in (lambda r: r["requirements"].pop(),
                       lambda r: r["requirements"].append(r["requirements"][0]),
                       lambda r: r["requirements"][0].update(citation=None)):
            value = self.result(); change(value)
            with self.assertRaises(runtime.Invalid): self.rt.publish(key, value)

    def test_code_findings_are_valid_but_do_not_merge(self):
        key = self.prepare()
        value = self.result(); value["code_review"]["verdict"] = "findings"
        value["code_review"]["findings"] = [{"finding": "helper skips validation", "rationale": "code.txt",
            "disposition": "absorb", "obligation": "mandatory", "resolved": False, "blocking": True}]
        self.rt.publish(key, value); self.rt.consume(key)
        account_findings(self.rt, key); self.rt.accept(key); self.resolve(key); self.fresh(key)
        self.assertEqual(self.rt.merge_gate(key, self.repo)["reasons"],
                         ["independent code-quality review is not clean"])

    def test_correction_contract_is_generated_and_repaired_before_publication(self):
        self.rt.correction_needed(self.repo, "fix a review finding")
        self.code.write_text("corrected\n", encoding="utf-8")
        self.run_git("add", "code.txt"); self.run_git("commit", "-qm", "correction")
        key = self.prepare(); worker = runtime.read_json(self.state)["workers"][key]
        packet = runtime.read_json(worker["packet"])
        contract = packet["result_contract"]["required"]["correction_review"]
        value = self.result()
        with self.assertRaisesRegex(runtime.Invalid, "correction_review"):
            self.rt.publish(key, value)
        value["correction_review"] = {**contract, "verdict": "clean", "report": "VERDICT: CLEAN", "findings": []}
        self.rt.publish(key, value)
        self.assertTrue(self.rt.inspect(key)["result_available"])

    def test_new_gate_requires_parent_acceptance_and_rejects_source_drift(self):
        key = self.prepare(); self.rt.publish(key, self.result()); self.rt.consume(key)
        self.rt.resolve_citations(key, [{"id": item["id"], "artifact": str(self.code), "quote": "original"}
                                        for item in self.inventory["items"]])
        gate = self.rt.merge_gate(key, self.repo)
        self.assertFalse(gate["passed"])
        self.assertIn("parent has not accepted the independent result", gate.get("reasons", []))
        self.rt.accept(key); self.resolve(key); self.fresh(key)
        self.assertTrue(self.rt.merge_gate(key, self.repo)["passed"])
        self.code.write_text("changed after review\n", encoding="utf-8")
        self.assertFalse(self.rt.merge_gate(key, self.repo)["passed"])

    def test_rendered_counts_follow_verdicts_not_prose(self):
        key = self.prepare(); value = self.result()
        value["requirements"][1]["verdict"] = "unverified"
        self.rt.publish(key, value)
        result = self.rt.consume(key)["result"]
        self.assertIn("CRITERIA-UNVERIFIED: 1", result["report"])
        self.assertIn("COMPLETENESS: blocked", result["report"])
        account_findings(self.rt, key); self.rt.accept(key); self.resolve(key); self.fresh(key)
        self.assertEqual(self.rt.merge_gate(key, self.repo)["reasons"],
                         ["mandatory requirement unmet, unverified, or missing citation",
                          "CRITERIA-UNVERIFIED must be zero", "CRITERIA-MET must match the acceptance inventory (4)"])

    def test_record_result_cannot_hide_six_fields_in_chat(self):
        key = self.prepare("record")
        with self.assertRaisesRegex(runtime.Invalid, "eight"):
            self.rt.publish(key, {"report": "ok; complete report will arrive in chat"})
        fields = {k: "confirmed: durable receipt" for k in runtime.RECORD_FIELDS}
        self.rt.publish(key, {"report": "short summary", "record": fields})
        result = self.rt.consume(key)["result"]
        for field in fields: self.assertIn(field + ": confirmed", result["report"])
        self.rt.accept(key)

    def test_question_visible_without_chat_and_answer_excludes_wait_time(self):
        key = self.prepare("implementation")
        self.clock.seconds = 100
        question = self.rt.question(key, "Can this test setup use the existing fixture?")
        self.clock.seconds = 2000
        self.assertEqual(self.rt.wait(key, 0)["status"], "needs_input")
        with self.assertRaises(runtime.Invalid): self.rt.publish(key, {"report": "finished"})
        self.rt.answer(key, question["id"], "Yes; preserve the behavior requirement.")
        self.assertEqual(self.rt.inspect(key)["status"], "running")
        self.assertEqual(self.rt.inspect(key)["elapsed_seconds"], 100)
        measured = self.rt.summary()["end_to_end"]
        self.assertEqual(measured["worker_waits"], 1)
        self.assertEqual(measured["worker_questions"], 1)
        self.assertEqual(measured["question_wait_seconds"], 1900)
        self.rt.publish(key, {"report": "implemented and tested"})

    def test_wrong_or_changed_answer_is_rejected(self):
        key = self.prepare("plan"); question = self.rt.question(key, "Which contract governs?")
        with self.assertRaises(runtime.Invalid): self.rt.answer(key, "wrong", "answer")
        self.rt.answer(key, question["id"], "source ticket")
        self.rt.answer(key, question["id"], "source ticket")
        with self.assertRaises(runtime.Invalid): self.rt.answer(key, question["id"], "different")

    def test_second_waiter_is_refused(self):
        key = self.prepare("plan")
        lock = self.state.parent / ("worker-" + key + ".wait.lock")
        with runtime.state_lock(lock, 1):
            with self.assertRaisesRegex(runtime.Invalid, "held by another process"):
                self.rt.wait(key, 0)
        self.assertEqual(self.rt.wait(key, 0)["status"], "running")

    def test_full_attempt_budget_is_enforced(self):
        for _ in range(2):
            key = self.prepare(); self.rt.publish(key, self.result()); self.rt.consume(key); self.rt.accept(key)
        with self.assertRaisesRegex(runtime.Invalid, "full completeness attempt budget"):
            self.prepare()

    def test_config_verification_reuses_receipts_and_invalidates_changed_code(self):
        self.config()
        first = workflow.verify_config(self.state, self.repo, self.repo)
        second = workflow.verify_config(self.state, self.repo, self.repo)
        self.assertTrue(first["passed"] and second["passed"])
        self.assertFalse(first["receipts"][0]["reused"])
        self.assertTrue(second["receipts"][0]["reused"])
        self.code.write_text("changed\n", encoding="utf-8")
        self.assertFalse(workflow.verify_config(self.state, self.repo, self.repo)["receipts"][0]["reused"])

    def test_failed_pipeline_is_not_a_passing_receipt(self):
        config = self.config(); config["verify"]["steps"][0]["cmd"] = "false | cat"
        runtime.atomic_json(self.repo / ".claude/notion-dev.config.json", config)
        self.assertFalse(workflow.verify_config(self.state, self.repo, self.repo)["passed"])

    def test_preflight_self_ignores_and_stops_its_marker_on_dirty_checkout(self):
        self.config()
        result = workflow.preflight(self.repo, "host:session", True)
        marker = runtime.read_json(result["marker"])
        self.assertEqual(marker["claude_session"], "host:session")
        self.assertTrue(result["stop_protection"])
        self.assertEqual(self.run_git("status", "--porcelain").stdout.decode(), "?? .claude/\n")
        self.code.write_text("user changes\n", encoding="utf-8")
        with self.assertRaises(ValueError): workflow.preflight(self.repo, "different-host", True)
        markers = [runtime.read_json(p) for p in (self.repo / ".claude/notion-dev/runs").glob("*.json")]
        self.assertTrue(any(m["state"] == "stopped" and m["claude_session"] == "different-host" for m in markers))
        self.assertEqual(self.code.read_text(), "user changes\n")

    def test_what_a_build_left_in_the_primary_checkout_stops_the_next_session(self):
        """Sessions of `--all` may write there, so this is what notices an edit in the wrong place."""
        self.config()
        for left in ("new file.py", self.code.name):
            path = self.code.with_name(left)
            before = path.read_bytes() if path.exists() else None
            path.write_text("left by a build\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "primary checkout is dirty.*" + re.escape(left)):
                workflow.preflight(self.repo, "host", True)
            path.write_bytes(before) if before is not None else path.unlink()
        self.assertIn("marker", workflow.preflight(self.repo, "host", True))

    def test_stop_protection_is_told_only_to_an_unattended_run(self):
        self.config()
        self.assertNotIn("stop_protection", workflow.preflight(self.repo, "host", False))
        self.assertFalse(workflow.preflight(self.repo, "", True)["stop_protection"])

    def test_commits_that_were_never_pushed_are_said_before_the_claim(self):
        """After the merge the base would have diverged, and the recording would stop."""
        self.config(); self.run_git("branch", "-M", "main")
        remote = self.root / "origin.git"
        subprocess.run(["git", "clone", "--bare", str(self.repo), str(remote)], check=True, capture_output=True)
        self.run_git("remote", "add", "origin", str(remote))
        self.assertEqual(workflow.preflight(self.repo, "host", False)["unpushed"], "")     # origin was never fetched
        self.run_git("fetch", "origin")
        self.assertEqual(workflow.preflight(self.repo, "host", False)["unpushed"], "")
        self.run_git("commit", "--allow-empty", "-m", "chore: set up")
        said = workflow.preflight(self.repo, "host", False)["unpushed"]
        self.assertIn("main has 1 commit that was never pushed", said)
        self.assertIn('push origin main`', said)
        pending = workflow.preflight(self.repo, "host", True)
        refused = claim_run(self, self.repo, pending["marker"], "TEST-1", "A generic feature", self.state)
        self.assertEqual((refused["passed"], refused["reason"]), (False, said))
        self.assertFalse((self.repo / ".claude/notion-dev/runs/TEST-1.json").exists())
        self.assertFalse((self.root / (self.repo.name + "-worktrees")).exists())
        self.run_git("push", "origin", "main")
        claimed = claim_run(self, self.repo, pending["marker"], "TEST-1", "A generic feature", self.state)
        self.run_git("commit", "--allow-empty", "-m", "later")
        workflow.marker_update(claimed["marker"], "host", "implementation", "stopped", "handoff")
        again = workflow.preflight(self.repo, "host", True)                                # a begun run is not held up
        self.assertIn("marker", claim_run(self, self.repo, again["marker"], "TEST-1", "x", self.state, True))

    def with_origin(self, *branches, target=None):
        """The repository on main, with an origin that has main and `branches`."""
        config = self.config(); self.run_git("branch", "-M", "main")
        if target:
            config["git"]["prTargetBranch"] = target
            runtime.atomic_json(self.repo / ".claude/notion-dev.config.json", config)
        for name in branches: self.run_git("branch", name)
        remote = self.root / "origin.git"
        subprocess.run(["git", "clone", "--bare", str(self.repo), str(remote)], check=True, capture_output=True)
        self.run_git("remote", "add", "origin", str(remote)); self.run_git("fetch", "origin")

    def test_only_the_branch_that_tickets_merge_into_is_compared(self):
        self.with_origin("develop", target="develop")
        said = lambda: workflow.preflight(self.repo, "host", False)["unpushed"]
        self.run_git("commit", "--allow-empty", "-m", "on main")
        self.assertEqual(said(), "")                             # main is checked out, but no ticket goes there
        self.run_git("push", "origin", "main"); self.run_git("checkout", "develop")
        self.run_git("commit", "--allow-empty", "-m", "on develop"); self.run_git("checkout", "main")
        self.assertIn("develop has 1 commit that was never pushed", said())
        self.assertIn("push origin develop`", said())
        self.assertNotIn("main", said().split("Push first:")[1])

    def test_a_recording_between_its_commit_and_its_push_is_waited_for(self):
        self.with_origin()
        lock = self.repo / ".claude/notion-dev/locks/primary"
        lock.mkdir(parents=True)
        self.run_git("commit", "--allow-empty", "-m", "the other run records")
        pauses = []

        def pause():
            pauses.append(1)
            if len(pauses) == 3:
                self.run_git("push", "origin", "main"); lock.rmdir()
        pending = workflow.preflight(self.repo, "host", True)
        with patch.object(workflow, "push_pause", pause):
            self.assertIn("marker", claim_run(self, self.repo, pending["marker"], "TEST-1", "A feature", self.state))
        self.assertEqual(len(pauses), 3)
        self.run_git("commit", "--allow-empty", "-m", "nobody records")
        pauses.clear()
        with patch.object(workflow, "push_pause", lambda: pauses.append(1)):
            self.assertTrue(workflow.preflight(self.repo, "host", False)["unpushed"])
            self.assertEqual(len(pauses), 1)                     # one more look: the push can have been just before
            lock.mkdir()
            with patch.object(workflow, "PUSH_WAIT_SECONDS", 0):
                self.assertTrue(workflow.preflight(self.repo, "host", False)["unpushed"])

    def test_resume_pr_waits_for_a_claim_as_long_as_claim_does(self):
        self.config(); pending = workflow.preflight(self.repo, "host", True)
        told = []

        def lock(path, seconds):
            told.append(seconds)
            raise TimeoutError()
        with patch.object(workflow, "state_lock", lock):
            for start in (lambda: claim_run(self, self.repo, pending["marker"], "TEST-1", "x", self.state),
                          lambda: resume_run(self, self.repo, pending["marker"], "TEST-1", self.state, self.repo, "b")):
                with self.assertRaises(TimeoutError): start()
        self.assertEqual(told, [60, 60])

    def test_marker_updates_require_ownership(self):
        self.config(); result = workflow.preflight(self.repo, "owner", True)
        with self.assertRaises(ValueError): workflow.marker_update(result["marker"], "other", "complete")
        self.assertEqual(workflow.marker_update(result["marker"], "owner", "done", "complete")["state"], "complete")

    def test_claim_and_stopped_resume_keep_identity_and_do_not_steal_live_runs(self):
        self.config(); self.run_git("branch", "-M", "main")
        remote = self.root / "origin.git"
        subprocess.run(["git", "clone", "--bare", str(self.repo), str(remote)], check=True, capture_output=True)
        self.run_git("remote", "add", "origin", str(remote))
        pending = workflow.preflight(self.repo, "fixture-session", True)
        claimed = claim_run(self, self.repo, pending["marker"], "TEST-1", "A generic feature", self.state)
        self.assertTrue(Path(claimed["worktree"]).is_dir())
        self.assertFalse(Path(pending["marker"]).exists())
        self.assertEqual(runtime.read_json(claimed["marker"])["session"], "invocation-1")
        other = workflow.preflight(self.repo, "second-host", True)
        with self.assertRaisesRegex(ValueError, "owned"):
            claim_run(self, self.repo, other["marker"], "TEST-1", "different title", self.state, True)
        workflow.marker_update(claimed["marker"], "fixture-session", "implementation", "stopped", "explicit handoff")
        resumed = claim_run(self, self.repo, other["marker"], "TEST-1", "different title", self.state, True)
        self.assertEqual(resumed["branch"], claimed["branch"])
        marker = runtime.read_json(resumed["marker"])
        self.assertEqual(marker["session"], "invocation-1")
        self.assertEqual(marker["claude_session"], "second-host")

    def test_merged_resume_after_cleanup_rejects_live_owner_and_outstanding_worker(self):
        self.config(); pending = workflow.preflight(self.repo, "first-host", True)
        missing = self.root / "already-cleaned"
        with self.assertRaisesRegex(ValueError, "own worktree"):
            resume_run(self, self.repo, pending["marker"], "TEST-1", self.state, missing, "ticket/TEST-1")
        bound = resume_run(self, self.repo, pending["marker"], "TEST-1", self.state, missing, "ticket/TEST-1", True)
        other = workflow.preflight(self.repo, "second-host", True)
        with self.assertRaisesRegex(ValueError, "another session"):
            resume_run(self, self.repo, other["marker"], "TEST-1", self.state, missing, "ticket/TEST-1", True)
        workflow.marker_update(bound["marker"], "first-host", "record", "stopped", "handoff")
        key = self.prepare("record")
        with self.assertRaisesRegex(ValueError, "outstanding"):
            resume_run(self, self.repo, other["marker"], "TEST-1", self.state, missing, "ticket/TEST-1", True)
        self.rt.end_worker(key, "host confirmed stop", confirmed=True, user_requested=True)
        resumed = resume_run(self, self.repo, other["marker"], "TEST-1", self.state, missing, "ticket/TEST-1", True)
        self.assertEqual(resumed["runtime"], str(self.state))
        self.assertEqual(runtime.read_json(resumed["marker"])["phase"], "record")

    def test_a_fresh_worktree_branches_from_the_configured_pr_target(self):
        """`prTargetBranch` is what the PR targets, so it is what work is built on."""
        value = self.config()
        value["git"]["prTargetBranch"] = "epic/TEST"
        runtime.atomic_json(self.repo / ".claude/notion-dev.config.json", value)
        self.run_git("branch", "-M", "main")
        # A commit that exists on the PR target and NOT on baseBranch: branching from
        # the wrong one is then visible as a missing file rather than as a subtle diff.
        self.run_git("checkout", "-q", "-b", "epic/TEST")
        (self.repo / "target-only.txt").write_text("only on the PR target\n", encoding="utf-8")
        self.run_git("add", "target-only.txt")
        self.run_git("commit", "-qm", "target-only change")
        self.run_git("checkout", "-q", "main")
        remote = self.root / "target-origin.git"
        subprocess.run(["git", "clone", "--bare", str(self.repo), str(remote)],
                       check=True, capture_output=True)
        self.run_git("remote", "add", "origin", str(remote))
        pending = workflow.preflight(self.repo, "host", True)
        claimed = claim_run(self, self.repo, pending["marker"], "TEST-1", "TEST-1", self.state)
        self.assertTrue((Path(claimed["worktree"]) / "target-only.txt").is_file())

    def origin(self):
        self.run_git("branch", "-M", "main")
        remote = self.root / "placement-origin.git"
        subprocess.run(["git", "clone", "--bare", str(self.repo), str(remote)], check=True, capture_output=True)
        self.run_git("remote", "add", "origin", str(remote))

    def test_preflight_refuses_a_primary_left_off_the_base_branch(self):
        """Every tab shares the primary: a branch left there is every other session's branch."""
        self.config(); self.origin()
        self.run_git("checkout", "-q", "-b", "stray-work")
        with self.assertRaisesRegex(ValueError, "primary checkout is on stray-work, not main"):
            workflow.preflight(self.repo, "host", True)
        self.run_git("checkout", "-q", "main")
        self.assertIn("marker", workflow.preflight(self.repo, "host", True))

    def test_legacy_refusals(self):
        """A build flow or a runtime this release retired stops before any write, and names who can finish it."""
        retired = "removed in notion-dev 2.0.0; finish this run with notion-dev 1.x"
        scripts = ROOT / "plugins/notion-dev/scripts"
        self.config()
        runs = self.repo / ".claude/notion-dev/runs"
        # Subprocesses: the CLI is the contract, and it sees the shipped SCHEMAS, never a fixture's.
        flow = subprocess.run([sys.executable, str(scripts / "workflow.py"), "preflight", "--project", str(self.repo),
                               "--flow", "superpowers"], capture_output=True, encoding="utf-8")
        self.assertEqual(flow.returncode, 2, flow.stderr)
        self.assertIn(retired, flow.stderr)
        self.assertFalse(runs.exists() and any(runs.iterdir()), "a refused --flow wrote a marker")
        old = self.root / "schema-4/state.json"
        runtime.atomic_json(old, {"schema": 4, "run": "old", "ticket": "TEST-1", "events": [], "workers": {}})
        before = old.read_bytes()
        refused = subprocess.run([sys.executable, str(scripts / "runtime.py"), "--state", str(old), "stage", "review"],
                                 capture_output=True, encoding="utf-8")
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertIn(retired, refused.stderr)
        self.assertEqual(old.read_bytes(), before)
        # 5.0.0 retired the runs that read their ticket from Notion.
        notion = self.root / "schema-5/state.json"
        runtime.atomic_json(notion, {"schema": 5, "run": "notion", "ticket": "TEST-6", "events": [], "workers": {}})
        for script, command in (("runtime.py", ["--state", str(notion), "stage", "review"]),
                                ("workflow.py", ["resume-view", "--state", str(notion)])):
            untouched = notion.read_bytes()
            refused = subprocess.run([sys.executable, str(scripts / script), *command], capture_output=True, encoding="utf-8")
            self.assertEqual(refused.returncode, 2, refused.stderr)
            self.assertIn("finish this run with notion-dev 4.x", refused.stderr)
            self.assertEqual(notion.read_bytes(), untouched)
        # A lean marker over a current runtime is not legacy; a flow marker and one with a retired schema are.
        runs.mkdir(parents=True, exist_ok=True)
        current = self.root / "schema-6/state.json"
        runtime.atomic_json(current, {"schema": 6, "run": "new", "ticket": "TEST-3"})
        markers = {"TEST-1": {"flow": "superpowers", "state": "stopped", "runtime_state": str(current)},
                   "TEST-2": {"flow": "lean", "state": "running", "runtime_state": str(old)},
                   "TEST-3": {"flow": "lean", "state": "running", "runtime_state": str(current)},
                   "TEST-4": {"flow": "feature-dev", "state": "complete", "runtime_state": str(current)},
                   "TEST-6": {"flow": "lean", "state": "stopped", "runtime_state": str(notion)},
                   # Not ticket runs, and neither carries `flow`: never listed (run-epic, intake).
                   "coordinator-TEST-10": {"run": "coordinator-TEST-10", "phase": "iterate", "state": "running",
                                           "state_path": str(self.root / "coordinator.json")},
                   "preflight-host-20260101T000000Z-12345678": {"run": "preflight", "state": "running"}}
        for key, body in markers.items():
            runtime.atomic_json(runs / (key + ".json"), body)
        listed = subprocess.run([sys.executable, str(scripts / "workflow.py"), "legacy-runs", "--project", str(self.repo)],
                                capture_output=True, encoding="utf-8")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(sorted(Path(p).name for p in json.loads(listed.stdout)["runs"]), ["TEST-1.json", "TEST-2.json", "TEST-6.json"])
        # Claiming over a legacy flow marker refuses with the same message, before any Git side effect.
        pending = workflow.preflight(self.repo, "host", True)
        with self.assertRaisesRegex(ValueError, retired.replace(".", r"\.")):
            claim_run(self, self.repo, pending["marker"], "TEST-1", "A generic feature", self.state, True)
        self.assertFalse((self.root / (self.repo.name + "-worktrees")).exists())
        fresh = self.root / "schema-4-new/state.json"
        runtime.atomic_json(fresh, {"schema": 4, "run": "fresh", "ticket": "TEST-5", "events": [], "workers": {}})
        with self.assertRaisesRegex(ValueError, retired.replace(".", r"\.")):
            claim_run(self, self.repo, pending["marker"], "TEST-5", "A generic feature", fresh)
        self.assertFalse((self.root / (self.repo.name + "-worktrees")).exists())
        # workflow.py entry points that read a runtime directly refuse it with the same message,
        # before a marker, lock or record payload is written.
        os.remove(runs / "TEST-2.json")
        with self.assertRaisesRegex(ValueError, retired.replace(".", r"\.")):
            workflow.resume_pr(self.repo, pending["marker"], "TEST-2", old, self.root / "merged", "ticket/TEST-2", True)
        self.assertFalse((runs / "TEST-2.json").exists())
        self.assertFalse((runs / "TEST-2.claim.lock").exists())
        with self.assertRaisesRegex(ValueError, retired.replace(".", r"\.")):
            workflow.record_plan(old, self.facts(), "any-worker")
        writes = self.root / "writes.json"
        runtime.atomic_json(writes, [{"name": "one", "target": "ticket", "data": {"host_call": {"name": "Write", "input": {}}}}])
        with self.assertRaisesRegex(ValueError, retired.replace(".", r"\.")):
            workflow.record_children(old, "TEST-1:" + "a" * 40 + ":ticket-status", writes)
        self.assertFalse((old.parent / "record").exists())
        self.assertEqual(old.read_bytes(), before)

    def test_remove_worktree_refuses_from_inside_and_over_unsaved_work(self):
        self.config(); self.origin()
        pending = workflow.preflight(self.repo, "host", True)
        claimed = claim_run(self, self.repo, pending["marker"], "TEST-1", "A generic feature", self.state)
        tree = Path(claimed["worktree"])
        before = Path.cwd()
        try:
            os.chdir(tree / "")
            with self.assertRaisesRegex(ValueError, "ExitWorktree"):
                workflow.remove_worktree(self.repo, tree)
        finally:
            os.chdir(before)
        self.assertTrue(tree.is_dir())
        with self.assertRaisesRegex(ValueError, "primary checkout"):
            workflow.remove_worktree(self.repo, self.repo)
        with self.assertRaisesRegex(ValueError, "not a registered worktree"):
            workflow.remove_worktree(self.repo, self.root)
        (tree / "unsaved.txt").write_text("work in progress\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "uncommitted"):
            workflow.remove_worktree(self.repo, tree)
        (tree / "unsaved.txt").unlink()
        removed = workflow.remove_worktree(self.repo, tree)
        self.assertFalse(tree.exists())
        self.assertTrue(removed["container_removed"])
        self.assertFalse(tree.parent.exists())

    def test_remove_worktree_handles_a_clean_populated_submodule(self):
        """git refuses any worktree with a populated submodule; a clean one must still go."""
        self.config()
        dep = self.root / "dep"
        subprocess.run(["git", "init", "-q", str(dep)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(dep), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-q", "--allow-empty", "-m", "dep"], check=True, capture_output=True)
        allow = ("-c", "protocol.file.allow=always")
        self.run_git(*allow, "submodule", "add", "-q", dep.as_uri(), "lib/dep")
        self.run_git("commit", "-q", "-m", "add submodule")
        self.origin()
        pending = workflow.preflight(self.repo, "host", True)
        tree = Path(claim_run(self, self.repo, pending["marker"], "TEST-1", "A generic feature", self.state)["worktree"])
        subprocess.run(["git", "-C", str(tree), *allow, "submodule", "update", "-q", "--init"],
                       check=True, capture_output=True)
        # A repo may hide submodule changes from status; the removal check must not.
        self.run_git("config", "submodule.lib/dep.ignore", "all")
        (tree / "lib/dep/scratch.txt").write_text("inside the submodule\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "uncommitted"):
            workflow.remove_worktree(self.repo, tree)
        (tree / "lib/dep/scratch.txt").unlink()
        # --force would also delete an ignored file inside the submodule; refuse instead.
        exclude = Path(subprocess.check_output(["git", "-C", str(tree / "lib/dep"), "rev-parse", "--git-path", "info/exclude"],
                                               encoding="utf-8").strip())
        exclude = exclude if exclude.is_absolute() else tree / "lib/dep" / exclude
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(".env\n", encoding="utf-8")
        (tree / "lib/dep/.env").write_text("SECRET=local\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "ignored files"):
            workflow.remove_worktree(self.repo, tree)
        self.assertTrue((tree / "lib/dep/.env").is_file())
        (tree / "lib/dep/.env").unlink()
        workflow.remove_worktree(self.repo, tree)
        self.assertFalse(tree.exists())

    def test_only_a_path_of_the_other_system_is_of_the_other_system(self):
        theirs = {True: ("WSL", ("/home/dana/shop/state.json", "/mnt/c/shop")),
                  False: ("Windows", ("C:\\shop\\state.json", "C:/shop", "\\\\server\\share"))}
        for here, (name, paths) in theirs.items():
            with patch.object(workflow, "on_windows", return_value=here):
                for path in paths:
                    self.assertEqual(workflow.other_system(path), name, path)
                for path in theirs[not here][1] + (None, "", 5, True, [], ["/x"], ["C:\\x"], {"/a": 1}, "state.json", "//server/share"):
                    self.assertEqual(workflow.other_system(path), "", repr(path))

    def test_windows_paths_include_unc_shares(self):
        for path in ("C:\\Users\\x\\repo", "c:/Users/x/repo", "\\\\server\\share\\repo-worktrees\\t", "\\\\?\\C:\\repo"):
            self.assertTrue(workflow.windows_path(path), path)
        for path in ("/mnt/c/Users/x/repo", "/home/x/repo", "relative/C:/x"):
            self.assertFalse(workflow.windows_path(path), path)

    def test_a_run_claimed_on_the_other_platform_is_not_resumed_here(self):
        self.config(); self.origin()
        pending = workflow.preflight(self.repo, "first-host", True)
        claimed = claim_run(self, self.repo, pending["marker"], "TEST-1", "A generic feature", self.state)
        marker = runtime.read_json(claimed["marker"])
        marker["state"] = "stopped"
        marker["worktree"] = "/mnt/c/Users/someone/repo-worktrees/x" if os.name == "nt" else "C:\\Users\\someone\\repo-worktrees\\x"
        runtime.atomic_json(claimed["marker"], marker)
        other = workflow.preflight(self.repo, "second-host", True)
        with self.assertRaisesRegex(ValueError, "resume it from that platform"):
            claim_run(self, self.repo, other["marker"], "TEST-1", "A generic feature", self.state, True)
        with self.assertRaisesRegex(ValueError, "resume it from that platform"):
            workflow.resume_pr(self.repo, other["marker"], "TEST-1", self.state, claimed["worktree"], claimed["branch"])

    def test_preflight_names_the_setup_a_project_without_tickets_needs(self):
        config = self.config(); del config["tickets"]
        runtime.atomic_json(self.repo / ".claude/notion-dev.config.json", config)
        with self.assertRaisesRegex(ValueError, "/notion-dev:setup --from-notion"): workflow.preflight(self.repo, "host", True)

    def test_claim_rejects_wrong_ticket_before_git_side_effects(self):
        self.config(); pending = workflow.preflight(self.repo, "host", True)
        with self.assertRaisesRegex(ValueError, "another ticket"):
            claim_run(self, self.repo, pending["marker"], "TEST-2", "another ticket", self.state)
        self.assertFalse((self.repo.parent / (self.repo.name + "-worktrees")).exists())

    def facts(self):
        """Post-merge facts. Requirements, review and verification come from the runtime, never from here."""
        facts = {"ticket": "TEST-1", "ticket_url": "https://example.invalid/ticket",
                 "pr_url": "https://example.invalid/pr/1", "merge_sha": "a" * 40,
                 "base": "main", "merged_at": "2026-01-01T00:00:00Z", "strategy": "squash"}
        path = self.root / "facts.json"; runtime.atomic_json(path, facts)
        return path

    def plan(self, facts):
        """Plan recording against the final accepted review, as schema 5 requires."""
        if not getattr(self, "review_worker", None):
            self.review_worker = self.complete()
        return workflow.record_plan(self.state, facts, self.review_worker)

    def settle_children(self, plan):
        """Declare and confirm the provider writes of every parent that requires children."""
        for op in plan["operations"]:
            if op["requires_children"]:
                manifest = self.root / "writes.json"
                runtime.atomic_json(manifest, [{"name": "one", "target": "https://example.invalid/ticket",
                    "data": {"host_call": {"name": "ProviderWrite", "input": {"kind": op["kind"]}}}}])
                for child in workflow.record_children(self.state, op["operation"], manifest)["children"]:
                    self.rt.record_op(child["operation"], child["target"], "confirmed", "readback", child["data_sha256"])

    def test_record_plan_skips_confirmed_and_reconciles_unknown_without_side_effects(self):
        facts = self.facts(); first = self.plan(facts)
        op = next(item for item in first["operations"] if item["kind"] == "cleanup")
        self.rt.record_op(op["operation"], op["target"], "attempted", data_sha256=op["data_sha256"])
        self.assertEqual(self.plan(facts)["operations"][first["operations"].index(op)]["action"], "reconcile")
        with self.assertRaisesRegex(runtime.Invalid, "blindly retried"):
            self.rt.record_op(op["operation"], op["target"], "attempted", data_sha256=op["data_sha256"])
        with self.assertRaisesRegex(runtime.Invalid, "reset to planned"):
            self.rt.record_op(op["operation"], op["target"], "planned", data_sha256=op["data_sha256"])
        self.rt.record_op(op["operation"], op["target"], "confirmed", "readback", op["data_sha256"])
        with self.assertRaisesRegex(runtime.Invalid, "terminal"):
            self.rt.record_op(op["operation"], op["target"], "failed", data_sha256=op["data_sha256"])
        self.assertEqual(self.plan(facts)["operations"][first["operations"].index(op)]["action"], "skip")
        self.assertFalse(workflow.record_summary(self.state)["passed"])
        self.settle_children(first)
        for item in first["operations"]:
            if item is op: continue
            self.rt.record_op(item["operation"], item["target"], "confirmed", "readback", item["data_sha256"])
        summary = workflow.record_summary(self.state)
        self.assertTrue(summary["passed"])
        self.assertEqual(set(summary["record"]), set(runtime.RECORD_FIELDS))

    def test_a_best_effort_failure_stays_visible_without_blocking_the_gate(self):
        """`record.md`: only REQUIRED operations gate `OUTCOME: resolved`."""
        facts = self.facts()
        planned = self.plan(facts)
        self.settle_children(planned)
        kinds = {item["kind"]: item for item in planned["operations"]}
        for kind, item in kinds.items():
            outcome = {"knowledge-delta": "failed", "ticket-status": "unknown-outcome"}.get(kind, "confirmed")
            self.rt.record_op(item["operation"], item["target"], outcome,
                              "readback" if outcome == "confirmed" else None, item["data_sha256"])
        summary = workflow.record_summary(self.state)
        # A REQUIRED operation left unconfirmed still blocks, so this is no blanket
        # relaxation: `ticket-status` is journalled `unknown-outcome` above.
        self.assertEqual(summary["blocking_unresolved"], [kinds["ticket-status"]["operation"]])
        self.assertFalse(summary["passed"])
        # Reconcile the required one; only the best-effort failure is left.
        self.rt.record_op(kinds["ticket-status"]["operation"], kinds["ticket-status"]["target"],
                          "confirmed", "readback", kinds["ticket-status"]["data_sha256"])
        summary = workflow.record_summary(self.state)
        # Visible in the structured field AND the human ISSUES line...
        self.assertEqual(summary["best_effort_unresolved"], [kinds["knowledge-delta"]["operation"]])
        self.assertIn(kinds["knowledge-delta"]["operation"], summary["unresolved"])
        self.assertIn(kinds["knowledge-delta"]["operation"], summary["record"]["ISSUES"])
        # ...never hidden, and it does not block the ticket or the next-task loop.
        self.assertEqual(summary["blocking_unresolved"], [])
        self.assertTrue(summary["passed"])

    def test_record_payload_drift_cannot_replay_under_old_identity(self):
        facts = self.facts(); self.plan(facts)
        changed = runtime.read_json(facts); changed["base"] = "other"
        runtime.atomic_json(facts, changed)
        with self.assertRaisesRegex(ValueError, "payload changed"):
            self.plan(facts)

    def test_record_input_returns_the_frozen_payload_until_confirmed(self):
        facts = self.facts()
        plan = self.plan(facts)
        op = next(v for v in plan["operations"] if v["kind"] == "cleanup")
        frozen = runtime.read_json(op["payload"])["data"]
        data = workflow.record_input(self.state, op["operation"], begin=True)
        self.assertEqual(data["data"], frozen)
        self.assertEqual(data["action"], "execute")
        self.assertEqual(workflow.record_input(self.state, op["operation"])["data"], frozen)
        self.assertEqual(workflow.record_input(self.state, op["operation"], begin=True)["action"], "reconcile")
        self.rt.record_op(op["operation"], op["target"], "confirmed", "readback", op["data_sha256"])
        self.assertEqual(workflow.record_input(self.state, op["operation"])["action"], "skip")
        self.assertIsNone(workflow.record_input(self.state, op["operation"])["data"])
        self.assertEqual(workflow.record_input(self.state, op["operation"], field="base")["data"], {"base": frozen["base"]})
        changed = runtime.read_json(facts); changed["base"] = "changed after confirmation"
        runtime.atomic_json(facts, changed)
        with self.assertRaisesRegex(ValueError, "payload changed"):
            self.plan(facts)

    def test_payload_change_after_begin_cannot_change_the_returned_provider_data(self):
        plan = self.plan(self.facts())
        op = next(v for v in plan["operations"] if v["kind"] == "cleanup")
        frozen = runtime.read_json(op["payload"])["data"]
        original = workflow.Runtime.record_op

        def mutate_after_attempt(instance, *args, **kwargs):
            result = original(instance, *args, **kwargs)
            Path(op["payload"]).write_bytes(b"{}")
            return result

        with patch.object(workflow.Runtime, "record_op", mutate_after_attempt):
            data = workflow.record_input(self.state, op["operation"], begin=True)
        self.assertEqual(data["data"], frozen)
        with self.assertRaises(ValueError): workflow.record_input(self.state, op["operation"])

    def test_legacy_or_tampered_payload_fails_closed(self):
        facts = self.facts()
        plan = self.plan(facts); op = plan["operations"][0]
        # Tampering cannot create an attempted entry.
        runtime.atomic_json(op["payload"], {"status": "implemented"})
        with self.assertRaisesRegex(ValueError, "legacy/invalid"):
            workflow.record_input(self.state, op["operation"], begin=True)
        self.assertFalse(any(v["outcome"] == "attempted" for v in runtime.read_json(self.state)["record_journal"]))
        with self.assertRaisesRegex(ValueError, "legacy payload"):
            self.plan(facts)

    def test_record_payload_hash_drift_is_rejected_before_attempt(self):
        plan = self.plan(self.facts()); op = plan["operations"][0]
        value = runtime.read_json(op["payload"]); value["data"]["status"] = "released"
        runtime.atomic_json(op["payload"], value)
        with self.assertRaisesRegex(ValueError, "payload changed"):
            workflow.record_input(self.state, op["operation"], begin=True)
        self.assertFalse(any(v["outcome"] == "attempted" for v in runtime.read_json(self.state)["record_journal"]))

    def test_children_inherit_only_known_parent_policy_and_stay_visible(self):
        plan = self.plan(self.facts())
        self.settle_children(plan)
        payload = self.root / "child.json"; runtime.atomic_json(payload, {"literal": "frozen input"})
        children = []
        for op in plan["operations"]:
            self.rt.record_op(op["operation"], op["target"], "confirmed", "readback", op["data_sha256"])
            child = workflow.record_child(self.state, op["operation"], "hook-01", "actual child target", payload)
            self.assertEqual(child["operation"], op["operation"] + ":child:hook-01")
            self.assertNotIn(":", Path(child["payload"]).name)
            self.rt.record_op(child["operation"], child["target"], "failed", data_sha256=child["data_sha256"])
            children.append(child)
        summary = workflow.record_summary(self.state)
        self.assertEqual(len(summary["best_effort_unresolved"]), 2)
        self.assertEqual(len(summary["blocking_unresolved"]), 5)
        for child in children:
            self.assertIn(child["operation"], summary["record"]["ISSUES"])
            if child["kind"] not in workflow.BEST_EFFORT_RECORD:
                self.rt.record_op(child["operation"], child["target"], "confirmed", "readback", child["data_sha256"])
        self.assertTrue(workflow.record_summary(self.state)["passed"])
        unknown = plan["operations"][-1]["operation"] + ":child:invalid:name"
        self.rt.record_op(unknown, "target", "failed", data_sha256="a" * 64)
        self.assertEqual(workflow.record_summary(self.state)["blocking_unresolved"], [unknown])

    def test_children_reject_ambiguous_identity_and_payload_rebinding(self):
        plan = self.plan(self.facts()); parent = plan["operations"][0]["operation"]
        payload = self.root / "child.json"; runtime.atomic_json(payload, {"literal": "intent"})
        for name in ("", "../escape", "nested:child:one", "a" * 81):
            with self.assertRaises(ValueError): workflow.record_child(self.state, parent, name, "target", payload)
        with self.assertRaises(ValueError): workflow.record_child(self.state, "unknown", "one", "target", payload)
        child = workflow.record_child(self.state, parent, "one", "target", payload)
        self.assertEqual(workflow.record_child(self.state, parent, "one", "target", payload)["operation"], child["operation"])
        self.rt.record_op(child["operation"], "target", "confirmed", "readback", child["data_sha256"])
        self.assertEqual(workflow.record_child(self.state, parent, "one", "target", payload)["action"], "skip")
        with self.assertRaises(ValueError): workflow.record_child(self.state, child["operation"], "nested", "target", payload)
        runtime.atomic_json(payload, {"literal": "new intent"})
        with self.assertRaisesRegex(ValueError, "payload changed"):
            workflow.record_child(self.state, parent, "one", "target", payload)

    def test_aggregate_runner_never_announces_success_after_failure_or_empty_suite(self):
        scripts = self.root / "runner with space" / "scripts"; scripts.mkdir(parents=True)
        runner = scripts / "run-verifications.sh"
        runner.write_bytes((ROOT / "scripts/run-verifications.sh").read_bytes())

        def run():
            return subprocess.run([runtime.bash_exe(), runner.as_posix()], capture_output=True, encoding="utf-8")

        self.assertNotEqual(run().returncode, 0)
        first = scripts / "verify-a.sh"; last = scripts / "verify-z.sh"
        first.write_bytes(b'echo first-ran\nexit 1\n')
        last.write_bytes(b'echo last-ran\nexit 0\n')
        failed = run()
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn("harness(es) passed", failed.stdout)
        self.assertIn("first-ran", failed.stdout); self.assertIn("last-ran", failed.stdout)
        first.write_bytes(b'exit 0\n')
        passed = run()
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertIn("All 2 harness(es) passed", passed.stdout)

    def test_record_cli_freezes_and_consumes_parent_and_child_inputs(self):
        def command(*args):
            completed = subprocess.run([sys.executable, str(ROOT / "plugins/notion-dev/scripts/workflow.py"),
                *args, "--state", str(self.state)], capture_output=True, encoding="utf-8")
            self.assertEqual(completed.returncode, 0, completed.stderr)
            return json.loads(completed.stdout)

        plan = command("record-plan", "--facts", str(self.facts()), "--review-worker", self.complete())
        parent = plan["operations"][0]["operation"]
        payload = self.root / "child.json"; runtime.atomic_json(payload, {"literal": "résolu"})
        child = command("record-child", "--parent", parent, "--name", "one", "--target", "target", "--payload", str(payload))
        value = command("record-input", "--operation", child["operation"], "--begin")
        self.assertEqual(value["data"], {"literal": "résolu"})
        self.assertEqual(value["action"], "execute")
        self.assertEqual(command("record-input", "--operation", child["operation"], "--begin")["action"], "reconcile")

    def test_decorated_agent_names_are_mapped_without_prefix_collisions(self):
        workers = [{"agent_id": name + "@session-a", "worker": name, "role": "completeness"}
                   for name in ("review", "review-p2")]
        logs = ["agent-areview-0123abcd.jsonl", "agent-areview-p2-abcd0123.jsonl"]
        result = telemetry.correlate(workers, logs)
        self.assertEqual(result["summary"]["matched_workers"], 2)
        self.assertEqual(result["attribution"][logs[0]]["worker"], "review")
        workers.append({"agent_id": "review@session-b", "worker": "other", "role": "completeness"})
        self.assertIsNone(telemetry.correlate(workers, logs)["attribution"][logs[0]])

    def test_default_entrypoints_route_to_shared_owners(self):
        # Size is no longer capped per entry file: scripts/verify-load-budget.sh measures the
        # whole load chain each phase session reads, against the per-phase budgets.
        base = ROOT / "plugins/notion-dev"
        files = [base / n for n in ("references/run-ticket.md", "references/pick-ticket.md", "references/finish-run.md")]
        files.append(base / "skills/review-and-merge/SKILL.md")
        ticket, pick, finish, review = [p.read_text(encoding="utf-8") for p in files]
        work = (base / "commands/work.md").read_text(encoding="utf-8")
        self.assertLess(len(work.encode("utf-8")), 4000)
        self.assertNotIn("disable-model-invocation: true", work)
        import route
        for name in ("run-ticket", "finish-run", "pick-ticket", "drive-epic"):
            self.assertIn("`" + name + ".md`", work)
        for action in ("start", "continue", "review", "record", "pick", "drive", "ask", "take-over", "skip", "refuse"):
            self.assertIn("`" + action + "`", work)
            self.assertIn('"' + action + '"', Path(route.__file__).read_text(encoding="utf-8"))
        self.assertIn("references/record.md", ticket); self.assertIn("references/record.md", finish)
        self.assertIn("role `completeness`", review)
        self.assertIn("references/run-ticket.md", pick)
        for p in files:
            self.assertNotIn("run_in_background", p.read_text(encoding="utf-8"))

    def test_default_safety_contracts_fail_when_removed(self):
        # The old harnesses cover opt-in compatibility flows. These guard the actual
        # default, and prove each check rejects its own missing mechanism in a copy.
        contracts = {
            "references/run-ticket.md": ["workflow.py\" verify", "references/record.md", "combined"],
            "references/pick-ticket.md": ["`recommendation` binds", "stop or failure ends this run", "result-write"],
            "references/finish-run.md": ["resume-pr", "--merged", "Missing verdicts remain unknown", "references/record.md"],
            "references/lean-intake.md": ["requirements` and `ready", "knowledge.py lock", "Never reset a resumed branch"],
            "skills/review-and-merge/SKILL.md": ["--match-head-commit", "merge-gate", "code_review", "correction-needed", "pr_gate.py\" check --project", "`passed: false` blocks", "review-findings.md", "reviewer-recovery.md"],
            "references/record.md": ["record-plan", "record-summary", "--outcome attempted", "EACH configured hook", "pull --ff-only", "LOCK_HELD: true"],
            "skills/epic-update/SKILL.md": ["record-build", "`rehome` empty and `errors` empty", "Exit 2 is a failed read", "whose ticket was dropped", "tickets close-epic"],
            "references/review-findings.md": ["workflow.py verify", "correction-needed", "No second sweep", "A label never waives"],
            "references/reviewer-recovery.md": ["pre-call baseline", "15 minutes", "never licenses ignoring late review", "required provider approval"],
            "references/runtime.md": ["question --worker", "answer --worker", "--seconds 60", "accept --worker", "confirm termination", "--depends"]}
        # Match stable mechanisms rather than whole lines of narrative.
        candidate = self.root / "contract.md"
        command = 'fails=0; ok() { :; }; bad() { fails=$((fails + 1)); }; . "$1"; assert_has invariant "$2" "$3"; test "$fails" -eq 0'
        for name, fragments in contracts.items():
            source = (ROOT / "plugins/notion-dev" / name).read_text(encoding="utf-8")
            for fragment in fragments:
                for content, expected in ((source, 0), (source.replace(fragment, "REMOVED"), 1)):
                    candidate.write_text(content, encoding="utf-8")
                    actual = subprocess.run([runtime.bash_exe(), "-c", command, "--",
                        (ROOT / "scripts/lib/assert.sh").as_posix(), candidate.as_posix(), fragment], capture_output=True)
                    self.assertEqual(actual.returncode, expected, (name, fragment, actual.stderr.decode("utf-8")))

    def test_runtime_guards_fail_under_isolated_mutation(self):
        # Mutate in memory, in independent temporary fixtures; never restore source
        # with checkout/reset over someone's working changes.
        original_verify = workflow.Runtime.verify

        def unchecked_record(instance, operation, target, outcome, provider_id=None, data_sha256=None):
            # The journal append alone, without its replay guards.
            entry = {"operation": operation, "target": target, "outcome": outcome,
                     "provider_id": provider_id, "data_sha256": data_sha256, **instance.clock.stamp()}
            with instance.transaction() as state:
                state["record_journal"].append(entry)
            return entry

        def no_reuse(instance, *args, **kwargs):
            kwargs["reuse"] = False
            return original_verify(instance, *args, **kwargs)

        cases = [
            ("test_each_required_field_is_checked_at_publication",
             [patch.object(runtime, "validate_result", return_value=None)]),
            ("test_unverified_and_blocking_audits_are_honest_nonpassing_results",
             [patch.object(runtime, "audits_pass", return_value=True)]),
            ("test_children_inherit_only_known_parent_policy_and_stay_visible",
             [patch.object(workflow, "record_kind", side_effect=lambda operation, kinds: kinds.get(operation))]),
            ("test_report_only_result_repairs_in_same_worker_without_redispatch",
             [patch.object(runtime, "validate_result", return_value=None),
              patch.object(runtime, "render_result", side_effect=lambda worker, result: result)]),
            ("test_second_waiter_is_refused", [patch.object(runtime, "state_lock", side_effect=lambda *args: nullcontext())]),
            ("test_record_plan_skips_confirmed_and_reconciles_unknown_without_side_effects",
             [patch.object(runtime.Runtime, "record_op", unchecked_record)]),
            ("test_config_verification_reuses_receipts_and_invalidates_changed_code",
             [patch.object(workflow.Runtime, "verify", no_reuse)]),
            ("test_new_gate_requires_parent_acceptance_and_rejects_source_drift",
             [patch.object(runtime.Runtime, "merge_gate", return_value={"passed": True})])]
        for name, mutations in cases:
            with self.subTest(mutation=name):
                case = LeanTests(name)
                try:
                    case.setUp()
                    with ExitStack() as stack:
                        for mutation in mutations: stack.enter_context(mutation)
                        with self.assertRaises(AssertionError): getattr(case, name)()
                finally:
                    case.doCleanups()


class ClaimTests(unittest.TestCase):
    """One claim on GitHub for one ticket, made before anything in Git."""
    run_git = LeanTests.run_git
    config = LeanTests.config
    origin = LeanTests.origin

    def setUp(self):
        support.RuntimeTests.build(self, "TEST-1")
        self.config(); self.origin()
        self.pending = workflow.preflight(self.repo, "host", True)["marker"]

    def claim(self, **more):
        return claim_run(self, self.repo, self.pending, "TEST-1", "A feature", self.state, **more)

    def laptop(self, run="r9", **more):
        """Another machine takes the ticket."""
        with self.board.online():
            store = ticket_store.Store(self.repo)
            store.me = {"machine": "laptop", "checkout": "/home/dana/shop"}
            store.claim("TEST-1", run, **more)

    def push(self, branch, name, date="2026-12-30T10:00:00Z", start="main"):
        """A commit that another machine pushed."""
        there = self.root / "elsewhere"
        git = lambda *args: subprocess.run(["git", "-C", str(there), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                                           check=True, capture_output=True, env={**os.environ, "GIT_COMMITTER_DATE": date})
        if not there.exists():
            subprocess.run(["git", "clone", "-q", str(self.root / "placement-origin.git"), str(there)], check=True, capture_output=True)
        git("fetch", "-q", "origin"); git("checkout", "-q", "-B", branch, "origin/" + start)
        (there / name).write_text(name + "\n", encoding="utf-8")
        git("add", "."); git("commit", "-qm", name); git("push", "-q", "origin", branch)
        return runtime.git(there, "rev-parse", "HEAD")

    def git(self, *args): return runtime.git(self.repo, *args)

    def snapshot(self): return self.git("for-each-ref"), self.git("worktree", "list", "--porcelain")

    def held(self):
        """(machine, run) of the claim on GitHub, or None; and whether the ticket is marked as in progress."""
        with self.board.online(): store = ticket_store.Store(self.repo); store.load()
        claim = store.claims.get("TEST-1")
        return claim and (claim["machine"], claim["run"]), "in progress" in self.board.issue()["labels"]

    def here(self, run="invocation-1"): return ticket_store.platform.node() or "this machine", run

    def test_the_claim_names_the_run(self):
        got = self.claim()
        self.assertEqual(self.held(), (self.here(), True))
        self.assertIn("is in progress on", got["claim"])
        self.assertEqual(self.git("-C", got["worktree"], "rev-parse", "HEAD"), self.git("rev-parse", "origin/main"))

    def test_a_ticket_opened_again_starts_where_it_was_finished(self):
        fresh = self.state.read_bytes()
        for ended in ("complete", "dismissed", "stopped"):
            self.state.write_bytes(fresh)
            with self.subTest(ended=ended):
                path = self.repo / ".claude/notion-dev/runs/TEST-1.json"
                former = self.root / (ended + "-state.json")
                runtime.atomic_json(former, dict(runtime.read_json(self.state), run="former"))
                before = former.read_bytes()
                runtime.atomic_json(path, {"run": "TEST-1", "session": "former", "flow": "lean", "state": ended, "claude_session": "old",
                                           "runtime_state": str(former), "worktree": str(self.root / "gone"), "branch": "ticket/TEST-1-old"})
                if ended == "stopped":
                    with self.assertRaisesRegex(ValueError, "existing run"): self.claim()
                    continue
                got = self.claim()
                self.assertFalse(got["resumed"])
                self.assertEqual((runtime.read_json(path)["session"], runtime.read_json(path)["state"]), ("invocation-1", "running"))
                self.assertEqual(former.read_bytes(), before)
                self.assertEqual(workflow.resume_view(former)["run"], "former")
                self.run_git("worktree", "remove", "--force", got["worktree"]); self.run_git("branch", "-D", got["branch"])
                self.pending = workflow.preflight(self.repo, "host", True)["marker"]

    def test_a_worktree_in_the_way_is_named_and_so_is_the_work_in_it(self):
        path = self.repo / ".claude/notion-dev/runs/TEST-1.json"
        fresh = self.state.read_bytes()
        tree = Path(self.claim()["worktree"])
        for more, said in (({"state": "dismissed", "merged": False}, True), ({"state": "dismissed", "merged": True}, False)):
            self.state.write_bytes(fresh)
            runtime.atomic_json(path, dict(runtime.read_json(path), runtime_state=str(self.root / "former.json"), **more))
            self.pending, before = workflow.preflight(self.repo, "host", True)["marker"], self.snapshot()
            with self.assertRaises(workflow.Invalid) as caught: self.claim()
            self.assertIn(str(tree), str(caught.exception))
            self.assertEqual("not merged: it may hold work" in str(caught.exception), said)
            self.assertEqual(self.snapshot(), before)

    def test_a_finished_run_with_a_wrong_runtime_state_gives_way(self):
        path = self.repo / ".claude/notion-dev/runs/TEST-1.json"
        runtime.atomic_json(path, {"run": "TEST-1", "session": "former", "state": "dismissed", "runtime_state": 5})
        self.claim()
        self.assertEqual(runtime.read_json(path)["session"], "invocation-1")

    def test_held_elsewhere_stops_before_git(self):
        self.laptop(); before = self.snapshot()
        got = self.claim()
        self.assertEqual((got["passed"], got["claimed_elsewhere"]), (False, True))
        self.assertRegex(got["reason"], r"TEST-1 is in progress on laptop since 2\d{3}-\d\d-\d\d \d\d:\d\d: go on there, or take it over")
        self.assertEqual((self.snapshot(), self.held()), (before, (("laptop", "r9"), True)))
        self.assertTrue(Path(self.pending).exists())
        self.assertFalse((self.repo / ".claude/notion-dev/runs/TEST-1.json").exists())

    def test_the_second_of_two_sessions_here_takes_another_ticket(self):
        """Both looked while the ticket was free; only one of them may begin a run of it."""
        second = workflow.preflight(self.repo, "other-host", True)["marker"]
        mine, theirs = self.claim(), self.root / "second/state.json"
        fresh = dict(runtime.read_json(self.state), run="invocation-2")
        runtime.atomic_json(theirs, fresh)
        before, marker = self.snapshot(), runtime.read_json(mine["marker"])
        got = claim_run(self, self.repo, second, "TEST-1", "A feature", theirs)
        self.assertEqual((got["passed"], got["claimed_elsewhere"]), (False, True))
        self.assertIn("another session on this machine", got["reason"])
        self.assertEqual((self.snapshot(), runtime.read_json(mine["marker"]), self.held()), (before, marker, (self.here(), True)))
        # The same session again, and a run that has stopped: these are resumed.
        again = workflow.preflight(self.repo, "host", True)["marker"]
        with self.assertRaisesRegex(ValueError, "explicit resume"): claim_run(self, self.repo, again, "TEST-1", "A feature", theirs)
        workflow.marker_update(mine["marker"], "host", "implementation", "stopped", "handoff")
        with self.assertRaisesRegex(ValueError, "explicit resume"): claim_run(self, self.repo, second, "TEST-1", "A feature", theirs)

    def test_the_second_session_waits_while_the_first_one_claims(self):
        """A claim takes longer than the few seconds other writers of the marker wait. Here time runs 50 times faster."""
        path, real = self.repo / ".claude/notion-dev/runs/TEST-1.json", workflow.state_lock
        held, first = threading.Event(), {"run": "TEST-1", "state": "running", "claude_session": "other-host", "flow": "lean"}
        def claiming():
            with real(path.with_suffix(".claim.lock"), 5):
                held.set(); time.sleep(0.4)
                runtime.atomic_json(path, first)
        thread = threading.Thread(target=claiming); thread.start(); held.wait()
        try:
            with patch.object(workflow, "state_lock", lambda path, timeout: real(path, timeout / 50)):
                self.assertTrue(self.claim()["claimed_elsewhere"])
        finally: thread.join()

    def test_exit_codes_of_a_refusal_and_of_no_github(self):
        self.laptop()
        def cli():
            return subprocess.run([sys.executable, workflow.__file__, "claim", "--project", str(self.repo), "--preflight", self.pending,
                                   "--ticket", "TEST-1", "--title", "x", "--state", str(self.state)], capture_output=True,
                                  encoding="utf-8", env={**os.environ, **self.board.world.env()})
        refused = cli()
        self.assertEqual((refused.returncode, json.loads(refused.stdout)["claimed_elsewhere"]), (1, True), refused.stderr)
        self.board.world.signed_out, before = True, self.snapshot()
        away = cli()
        self.assertEqual((away.returncode, away.stdout), (2, ""))
        self.assertIn("gh auth login", json.loads(away.stderr)["error"])
        self.assertEqual(self.snapshot(), before)

    def test_text_the_owner_did_not_accept_stops_before_git(self):
        self.board.change(body="Something else"); before = self.snapshot()
        got = self.claim()
        self.assertEqual((got["passed"], got["claimed_elsewhere"]), (False, False))
        self.assertIn("changed since it was accepted", got["reason"])
        self.assertEqual((self.snapshot(), self.held()), (before, (None, False)))

    def test_a_failed_worktree_gives_back_only_a_claim_of_this_call(self):
        self.run_git("branch", "ticket"); self.run_git("fetch", "-q", "origin"); before = self.snapshot()     # no ticket/... can be made
        with self.assertRaisesRegex(ValueError, "(?s)worktree.*add.*(cannot lock ref|exists)"): self.claim()
        self.assertEqual((self.snapshot(), self.held()), (before, (None, False)))
        with self.board.online(): ticket_store.Store(self.repo).claim("TEST-1", "crashed")
        with self.assertRaises(ValueError): self.claim()
        self.assertEqual((self.snapshot(), self.held()), (before, (self.here("crashed"), True)))
        self.run_git("branch", "-D", "ticket")
        self.assertFalse(self.claim()["resumed"])

    def test_a_claim_that_cannot_be_given_back_is_named(self):
        self.run_git("branch", "ticket")
        with patch.object(ticket_store.Store, "release", side_effect=github.Unavailable("no network")), \
                self.assertRaisesRegex(ValueError, "(?s)exists.*claim of TEST-1 may still be on GitHub.*no network"): self.claim()

    def test_a_branch_that_is_here_stops_before_the_claim(self):
        self.run_git("branch", "ticket/TEST-1-a-feature")
        with self.assertRaisesRegex(ValueError, "ticket/TEST-1-a-feature already exists"): self.claim()
        self.assertEqual(self.held(), (None, False))
        self.laptop(); before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "ticket/TEST-1-a-feature already exists"): self.claim(take_over=True)
        self.assertEqual((self.snapshot(), self.held()), (before, (("laptop", "r9"), True)))
        self.assertTrue(self.claim()["claimed_elsewhere"])

    def test_a_failure_after_a_take_over_says_that_the_other_claim_is_gone(self):
        self.laptop()
        with patch.object(workflow, "init_submodules", side_effect=OSError("disk full")), \
                self.assertRaisesRegex(ValueError, "disk full.*claim of laptop.*is gone"): self.claim(take_over=True)
        self.assertEqual(self.held(), (None, False))

    def test_a_take_over_that_github_breaks_off_names_the_other_claim(self):
        self.laptop()
        for error in (github.Unavailable("no network"), ticket_store.Refused("not today")):
            with patch.object(ticket_store.Store, "_label", side_effect=error):
                try: said = self.claim(take_over=True)["reason"]
                except github.Unavailable as away: said = str(away)
            self.assertRegex(said, "claim of laptop.*gone")
            with self.board.online(): store = ticket_store.Store(self.repo); store.release("TEST-1")
            self.laptop()

    def test_a_claim_left_by_a_broken_take_over_goes_on_from_the_pushed_branch(self):
        head = self.push("ticket/TEST-1-cart", "new"); self.laptop()
        with self.board.online(): ticket_store.Store(self.repo).claim("TEST-1", "crashed", take_over=True)
        got = self.claim()
        self.assertEqual((got["branch"], self.git("-C", got["worktree"], "rev-parse", "HEAD")), ("ticket/TEST-1-cart", head))
        for part in ("ticket/TEST-1-cart", head[:9]): self.assertIn(part, got["start"])

    def test_a_plain_claim_goes_on_from_the_pushed_branch(self):
        head = self.push("ticket/TEST-1-cart", "new"); self.laptop()
        with patch.object(workflow, "init_submodules", side_effect=OSError("disk full")), self.assertRaisesRegex(ValueError, "Claim the ticket again"):
            self.claim(take_over=True)
        self.assertEqual(self.held(), (None, False))
        got = self.claim()
        self.assertEqual((got["branch"], self.git("-C", got["worktree"], "rev-parse", "HEAD")), ("ticket/TEST-1-cart", head))
        for part in ("ticket/TEST-1-cart", head[:9], "not pushed"): self.assertIn(part, got["start"])

    def test_a_first_claim_says_nothing_about_its_start(self):
        self.assertNotIn("start", self.claim())

    def test_local_work_that_was_never_pushed_is_named(self):
        """It begins where it would have, and says where such commits of the ticket are."""
        commit = lambda: self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "mine")
        pushed = self.push("ticket/TEST-1-pushed", "new"); squashed = self.push("ticket/TEST-1-squashed", "old", "2026-12-29T10:00:00Z")
        self.board.world.add_pull("Old", head="ticket/TEST-1-squashed", merged=squashed)
        self.run_git("fetch", "-q", "origin")
        for name, start in (("ticket/TEST-1-mine", "main"), ("ticket/TEST-10-other", "main")):
            self.git("checkout", "-q", "--no-track", "-b", name, start); commit()
        self.git("checkout", "-q", "main")
        for name, start in (("ticket/TEST-1-empty", "main"), ("ticket/TEST-1-same", pushed), ("ticket/TEST-1-squashed", squashed)):
            self.git("branch", "--no-track", name, start)
        self.git("push", "-q", "origin", "--delete", "ticket/TEST-1-squashed")
        got = self.claim()
        self.assertEqual(got["branch"], "ticket/TEST-1-pushed")
        said = got["start"].split("never pushed")
        self.assertEqual(len(said), 2, got["start"])
        self.assertEqual(re.findall(r"ticket/TEST-[\w-]+", said[1]), ["ticket/TEST-1-mine"])

    def test_local_work_is_named_also_when_nothing_was_pushed(self):
        self.git("checkout", "-q", "-b", "ticket/TEST-1-mine")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "mine")
        self.git("checkout", "-q", "main")
        self.assertIn("ticket/TEST-1-mine", self.claim()["start"])

    def test_a_merged_branch_is_not_gone_on_from(self):
        """Its commits are in the base, or (a squash merge) its pull request was merged at that commit."""
        name = "ticket/TEST-1-a-feature"
        def merged(): self.push("main", "merged", start=name)
        def squashed(): self.board.world.add_pull("A feature", head=name, merged=head)
        for how in (merged, squashed):
            with self.subTest(how.__name__):
                head = self.push(name, "one"); how()
                got = self.claim()
                self.assertEqual(self.git("-C", got["worktree"], "rev-parse", "HEAD"), self.git("rev-parse", "origin/main"))
                self.assertEqual(got["branch"], name + "-2")      # a push to the old name would be refused, or mixed up with it
                for part in (name, "already merged", "origin/main"): self.assertIn(part, got["start"])
            self.doCleanups(); self.setUp()

    def test_work_that_is_not_in_the_base_is_gone_on_from(self):
        name = "ticket/TEST-1-cart"
        old = self.push(name, "one")
        self.board.world.add_pull("Closed", head=name, state="closed")
        self.board.world.add_pull("Into another branch", head=name, merged=old, base="next")
        self.board.world.add_pull("Merged before the last push", head=name, merged=old)
        head = self.push(name, "two", start=name)
        merged = self.push("ticket/TEST-1-newer", "three", "2026-12-31T10:00:00Z")
        self.board.world.add_pull("Newer", head="ticket/TEST-1-newer", merged=merged)
        got = self.claim()
        self.assertEqual((got["branch"], self.git("-C", got["worktree"], "rev-parse", "HEAD")), (name, head))

    def test_a_merged_branch_that_is_here_with_more_work_stops_before_the_claim(self):
        name = "ticket/TEST-1-a-feature"
        head = self.push(name, "one"); self.board.world.add_pull("A feature", head=name, merged=head)
        self.run_git("fetch", "-q", "origin"); self.run_git("branch", "--no-track", name, "origin/main")
        self.git("checkout", "-q", name); self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "mine")
        self.git("checkout", "-q", "main"); before = self.snapshot()
        with self.assertRaisesRegex(ValueError, name + " already exists"): self.claim()
        self.assertEqual((self.snapshot(), self.held()), (before, (None, False)))
        self.run_git("branch", "-f", name, "origin/" + name)
        self.assertEqual(self.claim()["branch"], name + "-2")
        self.assertEqual(self.git("rev-parse", name), head)

    def test_the_refusal_comes_before_what_is_here(self):
        self.run_git("branch", "ticket/TEST-1-a-feature")
        issue = self.board.issue()
        for change, part in (({"body": "Something else"}, "changed since it was accepted"), ({"state": "closed"}, "move it to ready first")):
            for more in ({}, {"take_over": True}):
                self.board.change(**change)
                got = self.claim(**more)
                self.assertEqual((got["passed"], got["claimed_elsewhere"]), (False, False))
                self.assertIn(part, got["reason"])
            self.board.change(body=issue["body"], state="open")
        self.assertEqual(self.held(), (None, False))

    def test_a_race_lost_to_a_third_machine_does_not_blame_this_take_over(self):
        self.laptop(); write = ticket_store.Store._write
        def beaten(store, method, path, *more):
            if method == "PATCH" and "git/refs/" in path and store.me["machine"] != "tower":
                tower = ticket_store.Store(self.repo); tower.me = {"machine": "tower", "checkout": "/home/dana/shop"}
                tower.claim("TEST-1", "r7", take_over=True)
            return write(store, method, path, *more)
        with patch.object(ticket_store.Store, "_write", beaten): got = self.claim(take_over=True)
        self.assertEqual((got["passed"], got["claimed_elsewhere"]), (False, True))
        self.assertIn("tower", got["reason"]); self.assertNotIn("laptop", got["reason"])

    def test_a_take_over_with_an_unknown_end_says_may(self):
        self.laptop(); write = ticket_store.Store._write
        def lost(store, method, path, *more):
            if method == "PATCH" and "git/refs/" in path: raise github.Unavailable("no network")
            return write(store, method, path, *more)
        with patch.object(ticket_store.Store, "_write", lost), self.assertRaisesRegex(github.Unavailable, "claim of laptop may be gone"):
            self.claim(take_over=True)
        self.assertEqual(self.held(), (("laptop", "r9"), True))

    def test_a_first_read_that_github_refuses_is_a_refusal(self):
        for status in (404, 403):
            self.board.world.refuse(status, "Not Found", times=9); before = self.snapshot()
            for more in ({}, {"take_over": True}):
                got = self.claim(**more)
                self.assertEqual((got["passed"], got["claimed_elsewhere"], self.snapshot()), (False, False, before))
                self.assertIn("gh auth status", got["reason"])
            with self.board.world.edit() as state: state["refusals"] = []

    def test_take_over_goes_on_from_the_last_pushed_commit(self):
        self.push("ticket/TEST-1-first-try", "old", "2026-12-29T10:00:00Z")
        head = self.push("ticket/TEST-1-cart", "new")
        self.push("ticket/TEST-10-other", "ten", "2026-12-31T10:00:00Z")
        self.laptop()
        got = self.claim(take_over=True)
        self.assertEqual((got["branch"], self.git("-C", got["worktree"], "rev-parse", "HEAD")), ("ticket/TEST-1-cart", head))
        self.assertEqual(runtime.read_json(got["marker"])["branch"], "ticket/TEST-1-cart")
        for part in ("ticket/TEST-1-cart", head[:9], "not pushed"): self.assertIn(part, got["start"])
        self.assertEqual(self.held(), (self.here(), True))

    def test_take_over_without_a_pushed_branch_starts_from_the_base(self):
        self.laptop()
        got = self.claim(take_over=True)
        self.assertEqual(self.git("-C", got["worktree"], "rev-parse", "HEAD"), self.git("rev-parse", "origin/main"))
        for part in ("no pushed branch", "origin/main", "not pushed"): self.assertIn(part, got["start"])

    def test_take_over_keeps_what_is_here(self):
        branch = "ticket/TEST-1-cart"
        self.push(branch, "one"); self.run_git("fetch", "-q", "origin"); self.run_git("branch", "--no-track", branch, "origin/" + branch)
        head = self.push(branch, "two", start=branch); self.laptop()
        # Checked out here, or with commits nobody pushed: it stops while the claim is still the laptop's.
        busy = self.root / "busy"; self.run_git("worktree", "add", "-q", str(busy), branch)
        for part in ("checked out in", "never pushed"):
            before = self.snapshot()
            with self.assertRaisesRegex(ValueError, part): self.claim(take_over=True)
            self.assertEqual((self.snapshot(), self.held()), (before, (("laptop", "r9"), True)))
            if part == "checked out in":
                (busy / "mine").write_text("mine", encoding="utf-8")
                self.git("-C", str(busy), "add", "."); self.git("-C", str(busy), "commit", "-qm", "mine")
                self.run_git("worktree", "remove", "--force", str(busy))
        self.run_git("branch", "-f", branch, branch + "~1")
        got = self.claim(take_over=True)
        self.assertEqual((got["branch"], self.git("rev-parse", branch)), (branch, head))
        self.assertTrue((Path(got["worktree"]) / "two").is_file())

    def test_a_failure_after_the_worktree_leaves_the_branch_that_was_here(self):
        branch = "ticket/TEST-1-cart"
        self.push(branch, "one"); self.run_git("fetch", "-q", "origin")
        for local in (False, True):
            if local: self.run_git("branch", "--no-track", branch, "origin/" + branch)
            before = self.snapshot()
            with patch.object(workflow, "init_submodules", side_effect=OSError("disk full")), self.assertRaisesRegex(OSError, "^disk full$"):
                self.claim(take_over=True)
            self.assertEqual((self.snapshot(), self.held()), (before, (None, False)))

    def test_a_run_whose_ticket_was_taken_over_is_not_resumed(self):
        mine = self.claim(); tree = Path(mine["worktree"])
        self.git("-C", str(tree), "push", "-q", "origin", mine["branch"])
        self.laptop(take_over=True)
        head = self.push(mine["branch"], "more", start=mine["branch"])
        workflow.marker_update(mine["marker"], "host", "implementation", "stopped", "handoff")
        self.pending = workflow.preflight(self.repo, "second", True)["marker"]
        self.assertTrue(self.claim(resume=True)["claimed_elsewhere"])
        self.assertEqual(runtime.read_json(mine["marker"])["state"], "stopped")
        (tree / "more").write_text("mine\n", encoding="utf-8")     # in the way of the pushed commit
        got = self.claim(resume=True, take_over=True)
        self.assertEqual((tree / "more").read_text(encoding="utf-8"), "mine\n")
        self.assertRegex(got["start"], "commits that are not in this worktree")
        (tree / "more").unlink()
        workflow.marker_update(mine["marker"], "second", "implementation", "stopped", "handoff")
        self.pending = workflow.preflight(self.repo, "third", True)["marker"]
        got = self.claim(resume=True, take_over=True)
        self.assertEqual((got["resumed"], self.git("-C", str(tree), "rev-parse", "HEAD")), (True, head))
        self.assertEqual(self.held(), (self.here(), True))

    def test_giving_the_claim_back_never_stops_the_caller(self):
        self.claim()
        self.board.world.fail_next = 99
        with self.board.online(): said = workflow.release_claim(self.repo, "TEST-1")
        self.board.world.fail_next = 0
        for part in ("claim of TEST-1 may still be on GitHub", "Run this command again", "tickets move TEST-1 ready"): self.assertIn(part, said)
        for _ in range(2):
            with self.board.online(): self.assertIn("TEST-1 can start", workflow.release_claim(self.repo, "TEST-1"))
            self.assertEqual(self.held(), (None, False))
        self.laptop()
        with self.board.online(): self.assertIn("nothing was released", workflow.release_claim(self.repo, "TEST-1"))
        self.assertEqual(self.held(), (("laptop", "r9"), True))


if __name__ == "__main__":
    unittest.main()
