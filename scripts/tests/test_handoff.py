"""Phase workers: the checked handoff, the lane a fresh session reads, and session-to-session adoption.

Offline: temporary git repositories and runtime fixtures only; no provider, network or agent.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_runtime as support
import test_lean_workflow as lean
from test_runtime import ROOT, runtime

sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import handoff  # noqa: E402
import workflow  # noqa: E402

GOOD = ("## Decisions\n- `src/app.py` keeps the parser pure so the caller owns I/O\n\n"
        "## Rejected alternatives\n- a cached parser: stale across reloads\n\n"
        "## Outcome plan\n- tests in tests/test_app.py\n")


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-handoff-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def context(self, text):
        path = self.root / "context.md"
        with path.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        return path

    def test_both_sections_naming_every_changed_file_pass(self):
        result = handoff.check(self.context(GOOD), ["src/app.py"])
        self.assertEqual(result, {"passed": True, "missing": []})

    def test_missing_rejected_alternatives_fails(self):
        text = GOOD.replace("## Rejected alternatives\n- a cached parser: stale across reloads\n\n", "")
        result = handoff.check(self.context(text), ["src/app.py"])
        self.assertFalse(result["passed"])
        self.assertEqual(result["missing"], ["## Rejected alternatives"])

    def test_missing_context_file_fails(self):
        result = handoff.check(self.root / "absent.md", [])
        self.assertFalse(result["passed"])
        self.assertIn("## Decisions", result["missing"])

    def test_empty_section_fails(self):
        for body in ("", "- \n", "prose without a bullet\n", "-\n*   \n", "```\n- a bullet in a code block\n```\n"):
            text = GOOD.replace("- a cached parser: stale across reloads\n", body)
            result = handoff.check(self.context(text), ["src/app.py"])
            self.assertFalse(result["passed"], repr(body))
            self.assertEqual(result["missing"], ["a bullet under ## Rejected alternatives"], repr(body))

    def test_a_bullet_under_a_later_heading_does_not_fill_an_empty_section(self):
        text = "## Decisions\n- `src/app.py` keeps the parser pure\n\n## Rejected alternatives\n\n## Notes\n- not an alternative\n"
        result = handoff.check(self.context(text), ["src/app.py"])
        self.assertEqual(result["missing"], ["a bullet under ## Rejected alternatives"])

    def test_unmentioned_changed_file_fails(self):
        result = handoff.check(self.context(GOOD), ["src/app.py", "src/other.py", "docs\\guide.md"])
        self.assertFalse(result["passed"])
        self.assertEqual(result["missing"], ["src/other.py", "docs/guide.md"])

    def test_a_file_is_named_only_by_its_whole_path(self):
        # GOOD mentions `src/app.py` only: a root `app.py`, a shorter suffix and a longer
        # file sharing the prefix are each a different file, not named by it.
        changed = ["app.py", "src/app.py", "app", "src/app.pyc", "src/app.py.bak"]
        self.assertEqual(handoff.check(self.context(GOOD), changed)["missing"],
                         ["app.py", "app", "src/app.pyc", "src/app.py.bak"])
        # The other direction: a longer path in the text does not name the shorter changed one.
        longer = GOOD.replace("`src/app.py`", "`lib/src/app.py` and `src/app.py.bak`")
        self.assertEqual(handoff.check(self.context(longer), ["src/app.py"])["missing"], ["src/app.py"])
        # One leading `./` still names the file; `../`, `.../` and a longer path do not.
        for mention, expected in (("`./src/app.py`", []), ("./src/app.py", []), ("`../src/app.py`", ["src/app.py"]),
                                  ("`.../src/app.py`", ["src/app.py"]), ("`lib/./src/app.py`", ["src/app.py"])):
            text = GOOD.replace("`src/app.py`", mention)
            self.assertEqual(handoff.check(self.context(text), ["src/app.py"])["missing"], expected, mention)
        # Windows separators in the text match the `/`-normalised changed name, in both directions.
        for mention, expected in (("`src\\app.py`", []), (".\\src\\app.py", []), ("`lib\\src\\app.py`", ["src/app.py"])):
            text = GOOD.replace("`src/app.py`", mention)
            self.assertEqual(handoff.check(self.context(text), ["src/app.py"])["missing"], expected, mention)
        self.assertEqual(handoff.check(self.context(GOOD.replace("`src/app.py`", "`src\\app.py`")), ["src\\app.py"])["missing"], [])
        prose = GOOD + "- see src/app.py. Then (README.md), and \"docs/x.md\": fine\n"
        self.assertEqual(handoff.check(self.context(prose), ["src/app.py", "README.md", "docs/x.md"])["missing"], [])

    def test_generated_paths_exempt(self):
        changed = ["src/app.py", "package-lock.json", "gen/api/client.ts"]
        self.assertEqual(handoff.check(self.context(GOOD), changed, ["package-lock.json", "gen/"]),
                         {"passed": True, "missing": []})
        self.assertEqual(handoff.check(self.context(GOOD), changed, ["gen/"])["missing"], ["package-lock.json"])

    def test_explicit_no_choices_passes(self):
        text = "## Decisions\n- No non-obvious choices: a one-line typo fix\n\n## Rejected alternatives\n- none considered\n"
        self.assertEqual(handoff.check(self.context(text), ["src/app.py", "README.md"]),
                         {"passed": True, "missing": []})
        # The declaration counts only as a Decisions bullet, not anywhere in the file.
        elsewhere = "## Decisions\n- kept it small\n\n## Rejected alternatives\n- no non-obvious choices\n"
        self.assertEqual(handoff.check(self.context(elsewhere), ["src/app.py"])["missing"], ["src/app.py"])

    def test_cli_exits_one_until_the_handoff_names_the_diff(self):
        repo = self.root / "repo"
        repo.mkdir()
        run = lambda *args: subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
        run("init", "-q"); run("symbolic-ref", "HEAD", "refs/heads/main")
        run("config", "user.email", "fixture@example.invalid"); run("config", "user.name", "Fixture")
        (repo / "base.txt").write_text("base\n", encoding="utf-8")
        run("add", "."); run("commit", "-qm", "base")
        run("checkout", "-qb", "ticket/TEST-1-x")
        for name in ("src/app.py", "gen/out.json"):
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text("x\n", encoding="utf-8")
        run("add", "."); run("commit", "-qm", "change")
        (repo / ".claude").mkdir()
        runtime.atomic_json(repo / ".claude/notion-dev.config.json",
                            {"git": {"baseBranch": "main"}, "convergence": {"generatedPaths": ["gen/**"]}})
        state = self.root / "runtime/state.json"
        state.parent.mkdir()
        context = state.parent / "context.md"
        script = ROOT / "plugins/notion-dev/scripts/workflow.py"

        def cli(*extra):
            done = subprocess.run([sys.executable, str(script), "handoff-check", "--state", str(state), "--worktree", str(repo), *extra],
                                  capture_output=True, encoding="utf-8")
            return done.returncode, json.loads(done.stdout) if done.stdout else json.loads(done.stderr)

        # A base that does not resolve is a refusal naming what was tried, not a traceback.
        runtime.atomic_json(repo / ".claude/notion-dev.config.json", {"git": {"baseBranch": "develop"}})
        code, refused = cli()
        self.assertEqual(code, 2)
        self.assertIn("neither origin/develop nor develop resolves", refused["error"])
        self.assertIn("--base", refused["error"])
        code, refused = cli("--base", "no-such-ref")
        self.assertEqual(code, 2)
        self.assertIn("--base no-such-ref does not resolve", refused["error"])
        runtime.atomic_json(repo / ".claude/notion-dev.config.json",
                            {"git": {"baseBranch": "main"}, "convergence": {"generatedPaths": ["gen/**"]}})

        with context.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(GOOD.replace("`src/app.py`", "the parser"))
        self.assertEqual(cli(), (1, {"passed": False, "missing": ["src/app.py"]}))
        with context.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(GOOD)
        self.assertEqual(cli(), (0, {"passed": True, "missing": []}))


class PhaseSessionTests(unittest.TestCase):
    """Each phase is a new host session taking over the same run; ownership still serializes them."""
    run_git = support.RuntimeTests.run_git
    fetch = support.RuntimeTests.fetch
    log = support.RuntimeTests.log
    read_ticket = support.RuntimeTests.read_ticket
    config = lean.LeanTests.config
    origin = lean.LeanTests.origin

    def setUp(self):
        support.RuntimeTests.build(self, "TEST-1")
        self.config(); self.origin()

    def build_phase(self):
        """The build session is the session that read the ticket (the fixture's)."""
        pending = workflow.preflight(self.repo, "fixture-session", True)
        claimed = workflow.claim(self.repo, pending["marker"], "TEST-1", "A generic feature", self.state)
        workflow.marker_update(claimed["marker"], "fixture-session", "build", "stopped", "phase-done: build")
        return claimed

    def adopt(self, session, claimed, merged=False):
        pending = workflow.preflight(self.repo, session, True)
        return workflow.resume_pr(self.repo, pending["marker"], "TEST-1", self.state,
                                  claimed["worktree"], claimed["branch"], merged)

    def test_review_then_record_sessions_adopt_a_build_done_by_another_session(self):
        claimed = self.build_phase()
        review = self.adopt("review-host", claimed)
        marker = runtime.read_json(review["marker"])
        self.assertEqual((marker["claude_session"], marker["phase"], marker["session"]),
                         ("review-host", "review", "invocation-1"))
        # Adoption moves ownership; the ticket is still the build session's until it is read again.
        self.assertIn("ticket source predates this host session; run `ticket` again", self.rt.ready()["reasons"])
        self.read_ticket("review-host")
        self.assertTrue(self.rt.ready()["passed"])
        with self.assertRaisesRegex(ValueError, "another session"):
            self.adopt("record-host", claimed, True)  # the review session is still live
        workflow.marker_update(review["marker"], "review-host", "review", "stopped", "phase-done: review")
        record = self.adopt("record-host", claimed, True)
        marker = runtime.read_json(record["marker"])
        self.assertEqual((marker["claude_session"], marker["phase"]), ("record-host", "record"))
        self.assertEqual(runtime.read_json(self.state)["host_session"], "record-host")
        self.assertEqual(record["runtime"], str(self.state))

    def test_a_replacement_review_session_adopts_after_one_that_never_read_the_ticket(self):
        claimed = self.build_phase()
        first = self.adopt("review-host", claimed)
        workflow.marker_update(first["marker"], "review-host", "review", "stopped", "crashed before reading")
        second = self.adopt("review-host-2", claimed)
        self.assertEqual(runtime.read_json(second["marker"])["claude_session"], "review-host-2")
        self.assertFalse(self.rt.ready()["passed"])  # the new owner still has to read the ticket
        self.read_ticket("review-host-2")
        self.assertTrue(self.rt.ready()["passed"])

    def test_a_replacement_build_session_resumes_after_one_that_never_read_the_ticket(self):
        claimed = self.build_phase()
        first = workflow.claim(self.repo, workflow.preflight(self.repo, "build-host-2", True)["marker"],
                               "TEST-1", "A generic feature", self.state, True)
        workflow.marker_update(first["marker"], "build-host-2", "implementation", "stopped", "crashed before reading")
        again = workflow.claim(self.repo, workflow.preflight(self.repo, "build-host-3", True)["marker"],
                               "TEST-1", "A generic feature", self.state, True)
        self.assertEqual((again["branch"], runtime.read_json(again["marker"])["claude_session"]),
                         (claimed["branch"], "build-host-3"))

    def test_takeover_still_requires_the_retained_readiness(self):
        claimed = self.build_phase()
        with self.rt.transaction() as state:
            state["requirements"]["items"][0]["readiness"] = "unknown"
        with self.assertRaisesRegex(ValueError, "readiness"):
            self.adopt("review-host", claimed)
        with self.assertRaisesRegex(ValueError, "readiness"):
            workflow.claim(self.repo, workflow.preflight(self.repo, "build-host-2", True)["marker"],
                           "TEST-1", "A generic feature", self.state, True)
        with self.rt.transaction() as state:
            state["requirements"]["items"][0]["readiness"] = "ready"
            state["requirements"]["source_sha256"] = "0" * 64  # an earlier owner's ticket, but not another text
        with self.assertRaisesRegex(ValueError, "readiness"):
            self.adopt("review-host", claimed)

    def test_the_lane_lives_in_the_runtime_and_only_moves_toward_product(self):
        config = runtime.read_json(self.repo / ".claude/notion-dev.config.json")
        config["lanes"] = {"highRiskPaths": ["src/payments/**"]}
        runtime.atomic_json(self.repo / ".claude/notion-dev.config.json", config)
        self.assertEqual(workflow.lane(self.repo, "Internal", [], None, self.state)["lane"], "internal")
        self.assertEqual(runtime.read_json(self.state)["lane"], "internal")
        self.assertEqual(workflow.resume_view(self.state)["lane"], "internal")
        self.run_git("checkout", "-qb", "ticket/TEST-1-x")
        self.assertEqual(workflow.lane_recheck(self.repo, "main", "HEAD", None, self.state)["lane"], "internal")
        (self.repo / "src/payments").mkdir(parents=True)
        (self.repo / "src/payments/charge.py").write_text("x\n", encoding="utf-8")
        self.run_git("add", "src"); self.run_git("commit", "-qm", "risky")
        checked = workflow.lane_recheck(self.repo, "main", "HEAD", None, self.state)
        self.assertEqual((checked["lane"], checked["changed"]), ("product", True))
        self.assertEqual(runtime.read_json(self.state)["lane"], "product")
        # A later classification or recheck never downgrades the recorded lane.
        self.assertEqual(workflow.lane(self.repo, "Internal", [], "internal", self.state)["lane"], "product")
        self.assertEqual(workflow.lane_recheck(self.repo, "main", "main", "internal", self.state)["lane"], "product")
        # A hand-given `internal` against a recorded `product` re-checks product: nothing changed.
        again = workflow.lane_recheck(self.repo, "main", "HEAD", "internal", self.state)
        self.assertEqual((again["lane"], again["changed"]), ("product", False))
        self.assertEqual(runtime.read_json(self.state)["lane"], "product")

    def test_recheck_without_a_recorded_or_given_lane_is_refused(self):
        with self.assertRaisesRegex(ValueError, "lane"):
            workflow.lane_recheck(self.repo, "main", "HEAD", None, self.state)


if __name__ == "__main__":
    unittest.main()
