"""run-epic's coordinator helper: background sessions, state, outcomes, results and relays.

Every `claude` call goes to scripts/tests/fake_claude.py through $NOTION_DEV_CLAUDE_FAKE, so
nothing here starts a real session. The behaviour the fake emulates was measured live by
scripts/analysis/probe-background-sessions.sh (spec facts 3-13).
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import coordinator
import fake_github
import ticket_model
from result import result_path
from runtime import Invalid


def sample_result(session, **change):
    base = {"schema": 1, "session": session, "command": "next-task", "phase": "all", "lane": "product",
            "ticket": "STO-7", "outcome": "resolved", "pr": 41, "merge_sha": "1a2b3c4", "ci": "green",
            "followups": [], "facts": [], "questions": [], "approvals_needed": [], "blocked": [],
            "closeout": {"found": 0, "resolved": 0, "tracked": 0, "blocked": 0}, "notes": ""}
    base.update(change)
    return base

FAKE = Path(__file__).resolve().parent / "fake_claude.py"
BYPASS = {"-p", "--print", "--dangerously-skip-permissions", "bypassPermissions",
          "--allow-dangerously-skip-permissions"}



# Every launch and resume marks the session as plugin-launched (the new-info guard refuses the card there).
MARK = ["--settings", '{"env": {"NOTION_DEV_LAUNCHED": "1"}, "worktree": {"bgIsolation": "none"}}']
# What `claude agents --json --all` printed in real runs (Claude Code 2.1.317 and 2.1.358).
PROMPT = {"state": "blocked", "status": "waiting", "waitingFor": "permission prompt"}
ENDED_ASKING = {"state": "blocked", "status": "idle"}       # finished; its last message asks for something

class CoordinatorBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-coordinator-")
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name).resolve()   # Windows hands tempfile the 8.3 short name
        self.world_path = self.dir / "world.json"
        self.world({})
        env = patch.dict(os.environ, {"NOTION_DEV_CLAUDE_FAKE": str(FAKE),
                                      "NOTION_DEV_FAKE_WORLD": str(self.world_path),
                                      "NOTION_DEV_SESSION_ID": "a"})
        env.start()
        self.addCleanup(env.stop)
        waits = patch.multiple(coordinator, LIST_WAIT=0.2, APPEAR_WAIT=0.2)
        waits.start()
        self.addCleanup(waits.stop)

    def world(self, value=None):
        if value is not None:
            self.world_path.write_text(json.dumps(value), encoding="utf-8")
        return json.loads(self.world_path.read_text(encoding="utf-8"))

    def calls(self):
        return self.world()["calls"]


class SessionLayerTests(CoordinatorBase):
    def test_launch_returns_short_id_and_full_session(self):
        launched = coordinator.launch(self.dir, "/notion-dev:work STO-1 --non-interactive")
        self.assertRegex(launched["id"], r"^[0-9a-f]{8}$")
        self.assertTrue(launched["session"].startswith(launched["id"]))
        self.assertEqual(self.calls()[0], ["--bg", *MARK, "/notion-dev:work STO-1 --non-interactive"])

    def test_launch_parses_id_after_warning_lines(self):
        self.world({"prefix_lines": [
            "Warning: ANTHROPIC_API_KEY is set and takes precedence over your claude.ai login",
            "\x1b[2m\x1b[33m● starting\x1b[0m"]})
        launched = coordinator.launch(self.dir, "/notion-dev:work STO-1")
        self.assertRegex(launched["id"], r"^[0-9a-f]{8}$")

    def test_resume_keeps_identity_after_stop_and_rm(self):
        launched = coordinator.launch(self.dir, "/notion-dev:work STO-1")
        resumed = coordinator.resume(self.dir, launched["session"], "continue from the runtime")
        self.assertEqual(resumed["session"], launched["session"])
        tail = [c[0] if c[0] != "--bg" else " ".join(c[:2]) for c in self.calls() if c[0] != "agents"][1:]
        self.assertEqual(tail, ["stop", "rm", "--bg --resume"])
        resumed_call = [c for c in self.calls() if c[:2] == ["--bg", "--resume"]][-1]
        self.assertEqual(resumed_call[2:], [launched["session"], *MARK, "continue from the runtime"])

    def test_resume_that_forks_is_refused(self):
        launched = coordinator.launch(self.dir, "/notion-dev:work STO-1")
        world = self.world(); world["fork_resume"] = True; self.world(world)
        with self.assertRaisesRegex(Invalid, "forked"):
            coordinator.resume(self.dir, launched["session"], "continue")
        fork = [c for c in self.calls() if c[:2] == ["--bg", "--resume"]]
        self.assertEqual(len(fork), 1)
        stopped = [c[1] for c in self.calls() if c[0] == "stop"]
        removed = [c[1] for c in self.calls() if c[0] == "rm"]
        forked_id = [s["id"] for s in self.world()["sessions"] if s["id"] != launched["id"]]
        for short in forked_id:
            self.assertIn(short, stopped)
            self.assertIn(short, removed)

    def test_a_session_still_listed_after_rm_is_an_error(self):
        launched = coordinator.launch(self.dir, "/notion-dev:work STO-1")
        world = self.world(); world["rm_noop"] = True; self.world(world)
        with self.assertRaisesRegex(Invalid, "still listed"):
            coordinator.remove(launched["id"])
        with self.assertRaisesRegex(Invalid, "still listed"):
            coordinator.resume(self.dir, launched["session"], "continue")
        self.assertFalse([c for c in self.calls() if c[:2] == ["--bg", "--resume"]])

    def test_stop_waits_for_the_process_to_exit(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.2)"])
        reaper = threading.Thread(target=child.wait)   # a session is never our child: no zombie
        reaper.start()
        self.addCleanup(reaper.join)
        self.world({"sessions": [{"id": "abcdef01", "sessionId": "abcdef01-0000", "kind": "background",
                                  "state": "working", "status": "idle", "pid": child.pid}]})
        coordinator.stop("abcdef01")
        self.assertIsNotNone(child.poll(), "stop returned while the session's process was still alive")

    def test_missing_claude_and_bad_json_are_actionable(self):
        with patch.dict(os.environ, {"PATH": str(self.dir)}):
            os.environ.pop("NOTION_DEV_CLAUDE_FAKE")
            with self.assertRaisesRegex(Invalid, "not on PATH"):
                coordinator.agents()
        self.world({"agents_garbage": True})
        with self.assertRaisesRegex(Invalid, "claude agents --json"):
            coordinator.agents()

    NPM_SHIM = ('@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n:start\r\nSETLOCAL\r\n'
                'CALL :find_dp0\r\n"%dp0%\\node_modules\\@anthropic-ai\\claude-code\\bin\\claude.exe"   %*\r\n')

    def shim(self, body, target=None, name="claude.cmd"):
        npm = self.dir / "npm"
        npm.mkdir(exist_ok=True)
        (npm / name).write_text(body, encoding="utf-8")
        if target:
            exe = npm.joinpath(*target.split("/"))
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b"")
            return str(exe.resolve())
        return None

    def test_an_npm_shim_runs_its_native_claude_exe_without_cmd(self):
        os.environ.pop("NOTION_DEV_CLAUDE_FAKE")
        exe = self.shim(self.NPM_SHIM, "node_modules/@anthropic-ai/claude-code/bin/claude.exe", "claude.CMD")
        with patch.object(coordinator.shutil, "which", return_value=str(self.dir / "npm" / "claude.CMD")):
            self.assertEqual(coordinator.claude_command(), [exe])

    def test_a_node_shim_runs_node_on_its_script(self):
        os.environ.pop("NOTION_DEV_CLAUDE_FAKE")
        script = self.shim(self.NPM_SHIM.replace("bin\\claude.exe", "cli.js").replace('"%dp0%', '"%_prog%"  "%dp0%'),
                           "node_modules/@anthropic-ai/claude-code/cli.js")
        which = lambda name: {"claude": str(self.dir / "npm" / "claude.cmd"), "node": "C:/nodejs/node.exe"}.get(name)
        with patch.object(coordinator.shutil, "which", side_effect=which):
            self.assertEqual(coordinator.claude_command(), ["C:/nodejs/node.exe", script])

    def test_an_unreadable_shim_is_refused(self):
        os.environ.pop("NOTION_DEV_CLAUDE_FAKE")
        self.shim("@ECHO off\r\ncall something-else %*\r\n")
        for shim in (str(self.dir / "npm" / "claude.cmd"), str(self.dir / "npm" / "missing.bat")):
            with patch.object(coordinator.shutil, "which", return_value=shim):
                with self.assertRaisesRegex(Invalid, "cmd.exe"):
                    coordinator.claude_command()

    def test_an_unlisted_launch_is_stopped_and_removed(self):
        self.world({"unlisted": True})
        with self.assertRaisesRegex(Invalid, "not listed"):
            coordinator.launch(self.dir, "/notion-dev:work STO-1")
        short = [c for c in self.calls() if c[0] == "--bg"]
        self.assertTrue(short)
        self.assertTrue([c for c in self.calls() if c[0] == "stop"] and [c for c in self.calls() if c[0] == "rm"])

    def test_a_waiting_status_is_blocked(self):
        found = {"state": "working", "status": "waiting", "waitingFor": "permission prompt"}
        self.assertEqual(coordinator.agent_state(found, coordinator.stamp()), "blocked")
        self.assertEqual(coordinator.agent_state(PROMPT, coordinator.stamp()), "blocked")

    def test_a_session_that_ended_with_a_question_is_idle(self):
        self.assertEqual(coordinator.agent_state(ENDED_ASKING, coordinator.stamp()), "idle")

    def test_agents_tolerates_entries_without_an_id(self):
        self.world({"sessions": [{"kind": "interactive", "sessionId": "58b815db-host", "status": "busy"}]})
        self.assertIsNone(coordinator.entry("deadbeef-0000"))
        self.assertEqual(coordinator.entry("58b815db-host")["kind"], "interactive")

    def test_no_permission_bypass_flags_are_ever_passed(self):
        launched = coordinator.launch(self.dir, "/notion-dev:work STO-1")
        coordinator.resume(self.dir, launched["session"], "continue")
        for call in self.calls():
            self.assertFalse(BYPASS & set(call), call)


GUARD = ROOT / "plugins/notion-dev/hooks/stop-guard.sh"


def bash():
    # Never the bare name: on Windows it resolves to System32's WSL stub, not Git Bash.
    from runtime import bash_exe
    return bash_exe()


class ProjectBase(CoordinatorBase):
    def setUp(self):
        super().setUp()
        self.project = self.dir / "project"
        self.project.mkdir()
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        self.host("a")

    def host(self, *sessions):
        """The coordinator sessions `claude agents` lists as live (this test process's pid)."""
        world = self.world()
        world["sessions"] = [s for s in world.get("sessions", []) if s.get("kind") != "interactive"] + [
            {"kind": "interactive", "sessionId": s, "status": "busy", "pid": os.getpid()} for s in sessions]
        self.world(world)

    def guard(self, session):
        env = {k: v for k, v in os.environ.items() if k not in {"NOTION_DEV_PRIMARY_ROOT", "CLAUDE_PROJECT_DIR"}}
        done = subprocess.run([bash(), str(GUARD)], input=json.dumps({"session_id": session, "cwd": str(self.project)}),
                              capture_output=True, encoding="utf-8", cwd=str(self.project), env=env)
        return done.stdout


class StateTests(ProjectBase):
    def test_start_creates_state_and_guardable_marker(self):
        started = coordinator.start(self.project, "STO-1", "a", True)
        marker = json.loads(Path(started["marker"]).read_text(encoding="utf-8"))
        self.assertEqual(set(marker), {"run", "phase", "state", "non_interactive", "claude_session",
                                       "heartbeat", "state_path"})
        self.assertEqual(Path(started["marker"]).name, "coordinator-STO-1.json")
        self.assertEqual(marker["state"], "running")
        state = json.loads(Path(started["state"]).read_text(encoding="utf-8"))
        self.assertEqual(Path(state["root"]).resolve(), self.project.resolve())
        self.assertIn('"decision":"block"', self.guard("a"))
        coordinator.finish(started["state"], "complete", None)
        started = coordinator.start(self.project, "STO-3", "a", False)
        self.assertNotIn('"decision":"block"', self.guard("a"))

    def test_exclusivity_is_per_epic(self):
        coordinator.start(self.project, "STO-1", "a", False)
        self.host("a", "b")
        with self.assertRaisesRegex(Invalid, "coordinator-STO-1"):
            coordinator.start(self.project, "STO-1", "b", False)
        self.assertFalse(coordinator.start(self.project, "STO-2", "b", False)["resumed"])

    def test_stale_marker_is_adopted(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        self.host("a", "b")
        path = Path(started["marker"])
        marker = json.loads(path.read_text(encoding="utf-8"))
        marker["heartbeat"] = coordinator.stamp(time.time() - 121 * 60)
        path.write_text(json.dumps(marker), encoding="utf-8")
        adopted = coordinator.start(self.project, "STO-1", "b", False)
        self.assertEqual(adopted["adopted_from"], "a")
        self.assertTrue(adopted["resumed"])

    def test_ended_coordinator_session_is_adopted(self):
        coordinator.start(self.project, "STO-1", "a", False)
        self.host("b")                      # "a" is no longer listed: its session ended
        self.assertEqual(coordinator.start(self.project, "STO-1", "b", False)["adopted_from"], "a")

    def test_start_checks_claude_before_writing_anything(self):
        world = self.world(); world["agents_garbage"] = True; self.world(world)
        with self.assertRaisesRegex(Invalid, "claude agents --json"):
            coordinator.start(self.project, "STO-1", "a", True)
        self.assertFalse((self.project / ".claude/notion-dev/runs/coordinator-STO-1.json").exists())

    def test_an_adopted_run_refuses_its_old_owner(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        launched = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", None, None)
        self.host("b")
        with patch.dict(os.environ, {"NOTION_DEV_SESSION_ID": "b"}):
            coordinator.start(self.project, "STO-1", "b", False)
        launches = len([c for c in self.calls() if c[:1] == ["--bg"]])
        for act in (lambda: coordinator.judge(started["state"], launched["session"], "accepted", ""),
                    lambda: coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", None, None),
                    lambda: coordinator.remediate(started["state"], launched["session"], "x"),
                    lambda: coordinator.retire(started["state"], launched["session"]),
                    lambda: coordinator.wait(started["state"], launched["session"], seconds=0, interval=0),
                    lambda: coordinator.finish(started["state"], "complete", None)):
            with self.assertRaisesRegex(Invalid, "no longer owns"):
                act()
        self.assertEqual(len([c for c in self.calls() if c[:1] == ["--bg"]]), launches)
        self.assertFalse([c for c in self.calls() if c[0] in {"stop", "rm"}])
        marker = json.loads((self.project / ".claude/notion-dev/runs/coordinator-STO-1.json").read_text(encoding="utf-8"))
        self.assertEqual((marker["claude_session"], marker["state"]), ("b", "running"))

    def test_unlisted_host_cannot_prove_the_other_ended(self):
        coordinator.start(self.project, "STO-1", "a", False)
        self.host()                         # neither listed: the list proves nothing
        with self.assertRaisesRegex(Invalid, "coordinator-STO-1"):
            coordinator.start(self.project, "STO-1", "b", False)

    def test_start_resumes_unfinished_state(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        launched = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1 --non-interactive", None, None)
        again = coordinator.start(self.project, "STO-1", "a", False)
        self.assertTrue(again["resumed"])
        self.assertEqual(again["state"], started["state"])
        self.assertEqual(again["open"], [launched["session"]])
        self.assertEqual(len([c for c in self.calls() if c[:1] == ["--bg"]]), 1)

    def test_a_run_that_the_owner_cleared_is_no_longer_waited_on(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        named, unnamed = [coordinator.record_launch(started["state"], "phase", "/notion-dev:work STO-1", ticket, None, phase="build",
                                                           role="build-product")["session"] for ticket in ("STO-7", None)]
        runs = Path(started["marker"]).parent
        def cleared(key, minutes, **more):
            (runs / (key + ".json")).write_text(json.dumps(dict(more, run=key, state="dismissed",
                                                dismissed_at=coordinator.stamp(time.time() + 60 * minutes))), encoding="utf-8")
        cleared("STO-7", -5)            # an earlier run of the ticket
        cleared("STO-8", 5, claude_session=unnamed)
        self.assertEqual(coordinator.start(self.project, "STO-1", "a", False)["open"], [named])
        cleared("STO-7", 5)
        self.assertEqual(coordinator.start(self.project, "STO-1", "a", False)["open"], [])
        state = json.loads(Path(started["state"]).read_text(encoding="utf-8"))
        self.assertEqual([l["verdict"] for l in state["launches"]], ["declined", "declined"])
        self.assertEqual(coordinator.live_phases(state), [])        # both places are free again

    def test_a_session_resumed_after_its_run_was_cleared_is_still_waited_on(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        session = coordinator.record_launch(started["state"], "phase", "/notion-dev:work STO-1", "STO-7", None, phase="build",
                                            role="build-product")["session"]
        state = lambda: json.loads(Path(started["state"]).read_text(encoding="utf-8"))
        def cleared():
            time.sleep(0.05)            # Windows' clock ticks slowly: never the same moment as the launch or the resume
            (Path(started["marker"]).parent / "STO-7.json").write_text(json.dumps(
                {"run": "STO-7", "state": "dismissed", "dismissed_at": coordinator.stamp()}), encoding="utf-8")
            time.sleep(0.05)
        cleared()
        coordinator.remediate(started["state"], session, "continue this run from its runtime", relay=True)
        self.assertEqual(coordinator.start(self.project, "STO-1", "a", False)["open"], [session])
        self.assertEqual(coordinator.live_phases(state()), [session])       # it runs, so it holds its place
        cleared()
        self.assertEqual(coordinator.start(self.project, "STO-1", "a", False)["open"], [])
        self.assertEqual(coordinator.live_phases(state()), [])

    def test_remediation_bound_is_two_per_ticket(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        launched = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", "STO-7", None)
        coordinator.remediate(started["state"], launched["session"], "run /notion-dev:work STO-7")
        coordinator.remediate(started["state"], launched["session"], "resolve or record the tail")
        with self.assertRaisesRegex(Invalid, "escalate"):
            coordinator.remediate(started["state"], launched["session"], "third")
        self.assertEqual(len([c for c in self.calls() if c[:2] == ["--bg", "--resume"]]), 2)

    def test_followup_launch_counts_toward_the_parent_ticket(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        launched = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", "STO-7", None)
        coordinator.record_launch(started["state"], "followup", "/notion-dev:work STO-9 --non-interactive", "STO-9", launched["session"])
        coordinator.record_launch(started["state"], "followup", "/notion-dev:work STO-10 --non-interactive", "STO-10", launched["session"])
        with self.assertRaisesRegex(Invalid, "escalate"):
            coordinator.remediate(started["state"], launched["session"], "third")

    def test_finish_removes_retired_sessions_and_terminates_marker(self):
        started = coordinator.start(self.project, "STO-1", "a", True)
        one = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", "STO-7", None)
        two = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", "STO-8", None)
        coordinator.judge(started["state"], one["session"], "accepted", "all six checks pass")
        coordinator.retire(started["state"], one["session"])
        coordinator.retire(started["state"], two["session"])
        coordinator.finish(started["state"], "complete", None)
        removed = [c[1] for c in self.calls() if c[0] == "rm"]
        self.assertEqual(sorted(removed), sorted([one["id"], two["id"]]))
        marker = json.loads(Path(started["marker"]).read_text(encoding="utf-8"))
        self.assertEqual(marker["state"], "complete")
        self.assertNotIn('"decision":"block"', self.guard("a"))
        state = json.loads(Path(started["state"]).read_text(encoding="utf-8"))
        self.assertEqual(state["launches"][0]["verdict"], "accepted")
        self.assertEqual(state["status"], "complete")

    def test_a_fact_decision_leaves_the_ticket_verdict_alone(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        launched = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", "STO-7", None)
        coordinator.judge(started["state"], launched["session"], "accepted", "six checks pass")
        coordinator.judge(started["state"], launched["session"], "declined", "user said no", fact="The list ships next.")
        launch = json.loads(Path(started["state"]).read_text(encoding="utf-8"))["launches"][0]
        self.assertEqual(launch["verdict"], "accepted")
        self.assertEqual(launch["facts"], [{"fact": "The list ships next.", "verdict": "declined", "note": "user said no",
                                            "run": None, "launched": None, "at": launch["facts"][0]["at"]}])

    def test_an_accepted_fact_survives_a_restart_until_its_launch(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        ticket = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", "STO-7", None)
        run = '/notion-dev:new-info "The list ships next." --epic STO-1'
        coordinator.judge(started["state"], ticket["session"], "accepted", "user said yes", fact="The list ships next.", run=run)
        again = coordinator.start(self.project, "STO-1", "a", False)
        self.assertEqual(again["pending_facts"], [{"session": ticket["session"], "fact": "The list ships next.", "run": run}])
        coordinator.record_launch(started["state"], "new-info", run + " --non-interactive", None, ticket["session"],
                                  fact="The list ships next.")
        self.assertEqual(coordinator.start(self.project, "STO-1", "a", False)["pending_facts"], [])

    def test_judge_rejects_unknown_verdicts_and_sessions(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        launched = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", None, None)
        with self.assertRaisesRegex(Invalid, "verdict"):
            coordinator.judge(started["state"], launched["session"], "fine", "")
        with self.assertRaisesRegex(Invalid, "not a launch"):
            coordinator.judge(started["state"], "nope", "accepted", "")


class OutcomeTests(ProjectBase):
    def started(self, **world):
        current = self.world(); current.update(world); self.world(current)
        started = coordinator.start(self.project, "STO-1", "a", False)
        launched = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", None, None)
        return started["state"], launched

    def runs(self):
        return self.project / ".claude/notion-dev/runs"

    def result(self, session, outcome="resolved"):
        """Save the session's JSON result, as `workflow.py result-write` would."""
        path = result_path(self.project, session)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sample_result(session, outcome=outcome)), encoding="utf-8")

    def ticket_marker(self, session, state, name="STO-7.json"):
        coordinator.atomic_json(self.runs() / name, {"run": "STO-7", "phase": "record", "state": state,
                                                     "non_interactive": True, "claude_session": session})

    def test_wait_returns_pending_then_settles(self):
        state, launched = self.started(settle_after=3)
        first = coordinator.wait(state, launched["session"], seconds=0, interval=0)
        self.assertEqual(first["outcome"], "working")
        later = coordinator.wait(state, launched["session"], seconds=5, interval=0)
        self.assertTrue(later["settled"])
        self.assertEqual((later["agent_state"], later["session"]), ("idle", launched["session"]))

    def test_wait_working_is_one_line(self):
        state, launched = self.started(settle_after=1000)
        self.result(launched["session"])
        self.ticket_marker(launched["session"], "running")
        working = coordinator.wait(state, launched["session"], seconds=0, interval=0)
        self.assertEqual(working, {"outcome": "working", "session": launched["session"]})
        self.assertLess(len(json.dumps(working)), 100)

    def test_wait_on_several_returns_the_first_to_settle(self):
        state, first = self.started(settle_after=1000)
        second = coordinator.record_launch(state, "next-task", "/notion-dev:work STO-1", None, None)
        sessions = [first["session"], second["session"]]
        self.assertEqual(coordinator.wait(state, sessions, seconds=0, interval=0),
                         {"outcome": "working", "sessions": sessions})
        world = self.world()
        next(s for s in world["sessions"] if s.get("id") == second["id"]).update(status="idle")
        self.world(world)
        settled = coordinator.wait(state, sessions, seconds=5, interval=0)
        self.assertEqual((settled["session"], settled["outcome"]), (second["session"], "handback"))
        with self.assertRaisesRegex(Invalid, "not a launch"):
            coordinator.wait(state, [first["session"], "nope"], seconds=0, interval=0)

    def test_done_without_result_is_handback(self):
        state, launched = self.started()
        session = launched["session"]
        self.assertEqual(coordinator.wait(state, session, seconds=5, interval=0)["outcome"], "handback")
        self.result(session)
        self.ticket_marker(session, "running")
        self.assertEqual(coordinator.wait(state, session, seconds=5, interval=0)["outcome"], "handback")
        self.ticket_marker(session, "complete")
        settled = coordinator.wait(state, session, seconds=5, interval=0)
        self.assertEqual(settled["outcome"], "done")
        self.assertEqual(settled["run_marker"]["state"], "complete")
        self.assertTrue(settled["result"].endswith(".json"))

    def test_a_busy_session_is_never_judged(self):
        state, launched = self.started(settle_after=1000)
        self.result(launched["session"])
        self.ticket_marker(launched["session"], "complete")
        self.assertEqual(coordinator.wait(state, launched["session"], seconds=0, interval=0)["outcome"], "working")

    def test_blocked_is_reported_not_waited_through(self):
        state, launched = self.started(settle_after=1000)
        world = self.world()
        next(s for s in world["sessions"] if s.get("id") == launched["id"]).update(state="blocked")
        self.world(world)
        began = time.monotonic()
        result = coordinator.wait(state, launched["session"], seconds=30, interval=0)
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(result["outcome"], "blocked")

    def entry(self, launch, **change):
        world = self.world()
        next(s for s in world["sessions"] if s.get("id") == launch["id"]).update(change)
        self.world(world)

    def test_a_session_with_its_result_is_done_whatever_the_list_says(self):
        for listed in (ENDED_ASKING, PROMPT):
            with self.subTest(listed=listed):
                state, launched = self.started(settle_after=1000)
                self.entry(launched, **listed)
                settled = coordinator.wait(state, launched["session"], seconds=0, interval=0)
                self.assertEqual(settled["outcome"], "handback" if listed is ENDED_ASKING else "blocked")
                self.result(launched["session"])
                self.ticket_marker(launched["session"], "running")        # a result of a run that is not over is none
                self.assertNotEqual(coordinator.wait(state, launched["session"], seconds=0, interval=0)["outcome"], "done")
                self.ticket_marker(launched["session"], "complete")
                settled = coordinator.wait(state, launched["session"], seconds=0, interval=0)
                self.assertEqual((settled["outcome"], bool(settled["result"])), ("done", True))
                self.doCleanups(); self.setUp()

    def test_the_next_coordinator_looks_at_a_blocked_session_again(self):
        def ended(listed, finished=False, gone=False):
            state, launched = self.started(settle_after=1000)
            self.entry(launched, **PROMPT)
            self.assertEqual(coordinator.wait(state, launched["session"], seconds=0, interval=0)["outcome"], "blocked")
            coordinator.finish(state, "stopped", "blocked")
            self.entry(launched, **listed)
            if finished:
                self.result(launched["session"]); self.ticket_marker(launched["session"], "complete")
            if gone:
                world = self.world(); world["sessions"] = [s for s in world["sessions"] if s.get("id") != launched["id"]]; self.world(world)
            os.environ["NOTION_DEV_SESSION_ID"] = "b"
            try:
                again = coordinator.start(self.project, "STO-1", "b", True)
                self.assertEqual((again["resumed"], again["open"]), (True, [launched["session"]]))
                return coordinator.wait(again["state"], launched["session"], seconds=0, interval=0)
            finally:
                os.environ["NOTION_DEV_SESSION_ID"] = "a"
                self.doCleanups(); self.setUp()
        still = ended(PROMPT)
        self.assertEqual((still["outcome"], still["again"]), ("blocked", False))
        self.assertEqual(ended(PROMPT, finished=True)["outcome"], "done")
        self.assertEqual(ended(ENDED_ASKING, finished=True)["outcome"], "done")
        self.assertEqual(ended(ENDED_ASKING)["outcome"], "handback")
        self.assertEqual(ended(PROMPT, gone=True)["outcome"], "stopped")

    def test_a_reported_block_never_starves_the_others(self):
        state, first = self.started(settle_after=1000)
        second = coordinator.record_launch(state, "next-task", "/notion-dev:work STO-1", None, None)
        sessions = [first["session"], second["session"]]

        def entry(launch, **change):
            world = self.world()
            next(s for s in world["sessions"] if s.get("id") == launch["id"]).update(change)
            self.world(world)
        entry(first, state="blocked", waitingFor="permission prompt")
        self.assertEqual(coordinator.wait(state, sessions, seconds=0, interval=0)["outcome"], "blocked")
        self.assertEqual(coordinator.wait(state, sessions, seconds=0, interval=0)["outcome"], "working")
        again = coordinator.wait(state, first["session"], seconds=0, interval=0)       # alone, the wait has an end
        self.assertEqual((again["outcome"], again["again"], again["attach"]), ("blocked", True, "claude attach " + first["id"]))
        entry(second, status="idle")
        settled = coordinator.wait(state, sessions, seconds=0, interval=0)
        self.assertEqual((settled["session"], settled["outcome"]), (second["session"], "handback"))
        entry(first, waitingFor="a dialog")                            # a different block is news
        self.assertEqual(coordinator.wait(state, first["session"], seconds=0, interval=0)["outcome"], "blocked")
        entry(first, state="working", status="busy", waitingFor=None)  # unblocked, then the same block again
        coordinator.wait(state, first["session"], seconds=0, interval=0)
        entry(first, state="blocked", waitingFor="a dialog")
        self.assertEqual(coordinator.wait(state, first["session"], seconds=0, interval=0)["outcome"], "blocked")

    def test_an_exited_session_with_its_result_is_done(self):
        state, launched = self.started()
        world = self.world()
        world["sessions"] = [s for s in world["sessions"] if s.get("id") != launched["id"]]
        self.world(world)
        self.assertEqual(coordinator.wait(state, launched["session"], seconds=0, interval=0)["outcome"], "stopped")
        self.result(launched["session"])
        self.ticket_marker(launched["session"], "complete")
        self.assertEqual(coordinator.wait(state, launched["session"], seconds=0, interval=0)["outcome"], "done")

    def test_a_just_resumed_session_is_starting_not_exited(self):
        state, launched = self.started()
        coordinator.wait(state, launched["session"], seconds=5, interval=0)
        world = self.world(); world["resume_starting_polls"] = 3; self.world(world)
        state_doc = json.loads(Path(state).read_text(encoding="utf-8"))
        state_doc["launches"][0]["launched"] = coordinator.stamp(time.time() - 3600)
        Path(state).write_text(json.dumps(state_doc), encoding="utf-8")
        coordinator.remediate(state, launched["session"], "continue this run from its runtime")
        self.assertEqual(coordinator.wait(state, launched["session"], seconds=0, interval=0)["outcome"], "working")

    def test_wait_done_requires_fresh_result(self):
        state, launched = self.started()
        self.result(launched["session"])
        self.ticket_marker(launched["session"], "complete")
        old = time.time() - 600
        os.utime(result_path(self.project, launched["session"]), (old, old))
        self.assertEqual(coordinator.wait(state, launched["session"], seconds=0, interval=0)["outcome"], "handback")
        os.utime(result_path(self.project, launched["session"]), None)
        self.assertEqual(coordinator.wait(state, launched["session"], seconds=5, interval=0)["outcome"], "done")
        coordinator.remediate(state, launched["session"], "resolve or record the tail")
        old = time.time() - 5
        os.utime(result_path(self.project, launched["session"]), (old, old))
        self.assertEqual(coordinator.wait(state, launched["session"], seconds=5, interval=0)["outcome"], "handback")

    def test_recording_outcomes_come_from_the_runtime_record(self):
        state, launched = self.started()
        self.result(launched["session"])
        runtime_dir = self.dir / "runtime" / "inv-1"
        runtime_dir.mkdir(parents=True)
        coordinator.atomic_json(self.runs() / "STO-7.json", {
            "run": "STO-7", "phase": "complete", "state": "complete", "non_interactive": True,
            "claude_session": launched["session"], "runtime_state": str(runtime_dir / "state.json")})
        missing = coordinator.wait(state, launched["session"], seconds=5, interval=0)["recording"]
        self.assertEqual(missing["passed"], None)
        coordinator.atomic_json(runtime_dir / "record-result.json", {
            "passed": True, "unresolved": ["knowledge-delta"], "record": {"EPIC-DOC-RECORD": "failed"}})
        recording = coordinator.wait(state, launched["session"], seconds=5, interval=0)["recording"]
        self.assertEqual((recording["passed"], recording["unresolved"]), (True, ["knowledge-delta"]))

    def test_a_new_info_session_is_done_with_its_result_and_no_run_marker(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        ticket = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", "STO-7", None)
        fact = coordinator.record_launch(started["state"], "new-info", '/notion-dev:new-info "x" --non-interactive', None, ticket["session"])
        self.assertEqual(coordinator.wait(started["state"], fact["session"], seconds=5, interval=0)["outcome"], "handback")
        self.result(fact["session"])
        self.assertEqual(coordinator.wait(started["state"], fact["session"], seconds=5, interval=0)["outcome"], "done")

    def test_a_result_saved_while_launch_was_still_settling_counts(self):
        started = coordinator.start(self.project, "STO-1", "a", False)
        real = coordinator.launch

        def slow_launch(cwd, prompt, *model):   # the session finishes before launch() returns
            launched = real(cwd, prompt, *model)
            self.result(launched["session"])
            time.sleep(2.5)
            return launched
        with patch.object(coordinator, "launch", side_effect=slow_launch):
            launched = coordinator.record_launch(started["state"], "next-task", "/notion-dev:work STO-1", None, None)
        self.assertEqual(coordinator.wait(started["state"], launched["session"], seconds=5, interval=0)["outcome"], "done")

    def test_wait_records_the_ticket_key_and_keeps_the_count(self):
        state, launched = self.started()
        coordinator.remediate(state, launched["session"], "continue")
        self.ticket_marker(launched["session"], "running")
        coordinator.wait(state, launched["session"], seconds=5, interval=0)
        doc = json.loads(Path(state).read_text(encoding="utf-8"))
        self.assertEqual(doc["launches"][0]["ticket"], "STO-7")
        self.assertEqual(doc["remediations"], {"STO-7": 1})

    def test_wait_never_sleeps_past_its_slice(self):
        state, launched = self.started(settle_after=1000)
        began = time.monotonic()
        coordinator.wait(state, launched["session"], seconds=1, interval=30)
        self.assertLess(time.monotonic() - began, 10)

    def test_wait_refreshes_the_coordinator_heartbeat(self):
        state, launched = self.started(settle_after=1000)
        marker = self.runs() / "coordinator-STO-1.json"
        os.utime(marker, (1, 1))
        coordinator.wait(state, launched["session"], seconds=0, interval=0)
        self.assertGreater(marker.stat().st_mtime, 1000)

    def test_run_marker_ignores_preflight_and_coordinator_markers(self):
        self.runs().mkdir(parents=True, exist_ok=True)
        for name in ("preflight-x-1.json", "coordinator-STO-9.json", "STO-7.json"):
            self.ticket_marker("s-1", "running", name)
        found = coordinator.run_marker(self.project, "s-1")
        self.assertEqual(Path(found["path"]).name, "STO-7.json")
        self.assertIsNone(coordinator.run_marker(self.project, "s-2"))

    def test_workspace_flags_leftovers(self):
        git = lambda *a: subprocess.run(["git", "-C", str(self.project), *a], check=True, capture_output=True)
        git("-c", "user.email=t@e", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base")
        git("branch", "-M", "main")
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude/notion-dev.config.json").write_text(json.dumps({"git": {"baseBranch": "main"}}), encoding="utf-8")
        git("branch", "ticket/STO-7-fix-it")
        tree = self.dir / "project-worktrees" / "STO-7"
        git("worktree", "add", "-q", str(tree), "ticket/STO-7-fix-it")
        view = coordinator.workspace(self.project, "STO-7")
        self.assertEqual((view["worktree_gone"], view["branch_gone"]), (False, False))
        self.assertTrue(view["primary_on_base"] and view["primary_clean"])
        git("worktree", "remove", str(tree))
        git("branch", "-D", "ticket/STO-7-fix-it")
        (self.project / "stray.txt").write_text("x", encoding="utf-8")
        view = coordinator.workspace(self.project, "STO-7")
        self.assertTrue(view["worktree_gone"] and view["branch_gone"] and view["primary_on_base"])
        self.assertFalse(view["primary_clean"])
        (self.project / "stray.txt").unlink()
        self.assertTrue(all(coordinator.workspace(self.project, "STO-7").values()))


class RelayTests(ProjectBase):
    PHRASE = "approve STO-7 review allowance: 2 findings, round 4"

    def setUp(self):
        super().setUp()
        self.transcript = self.dir / "coordinator.jsonl"
        self.transcript.write_text("", encoding="utf-8")
        started = coordinator.start(self.project, "STO-1", "a", False)
        self.state = started["state"]
        self.launched = coordinator.record_launch(self.state, "next-task", "/notion-dev:work STO-1", "STO-7", None)
        self.asked = time.time() - 5

    def row(self, text, kind="user", session="a", when=None, **extra):
        stamp = coordinator.stamp(when if when is not None else time.time()).replace("+00:00", "Z")
        value = {"type": kind, "sessionId": session, "uuid": "u-" + str(len(self.transcript.read_text().splitlines())),
                 "timestamp": stamp, "message": {"role": kind, "content": [{"type": "text", "text": text}]}, **extra}
        with self.transcript.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(value) + "\n")
        return value["uuid"]

    def relay(self):
        return coordinator.relay(self.state, self.launched["session"], self.PHRASE,
                                 self.transcript, "a", self.asked)

    def test_relay_requires_a_real_user_turn(self):
        self.row(self.PHRASE, kind="assistant")
        self.row(self.PHRASE, isSidechain=True)
        self.row(self.PHRASE, isMeta=True)
        self.row(self.PHRASE, session="someone-else")
        with self.assertRaisesRegex(Invalid, "no matching user answer"):
            self.relay()
        self.assertFalse([c for c in self.calls() if c[:2] == ["--bg", "--resume"]])
        self.row(self.PHRASE)
        self.assertEqual(self.relay()["session"], self.launched["session"])

    def test_relay_sends_only_the_phrase_the_user_typed(self):
        self.row("yes")                      # a yes is not the phrase: nothing may be sent for it
        with self.assertRaisesRegex(Invalid, "no matching user answer"):
            self.relay()
        self.assertFalse([c for c in self.calls() if c[:2] == ["--bg", "--resume"]])

    def test_relay_ignores_answers_before_the_question(self):
        self.row(self.PHRASE, when=self.asked - 60)
        with self.assertRaisesRegex(Invalid, "no matching user answer"):
            self.relay()

    def test_relay_records_provenance_and_sends_exact_phrase(self):
        uuid = self.row("  " + self.PHRASE + "\n")
        self.relay()
        resumed = [c for c in self.calls() if c[:2] == ["--bg", "--resume"]]
        self.assertEqual(resumed, [["--bg", "--resume", self.launched["session"], *MARK, self.PHRASE]])
        relays = json.loads(Path(self.state).read_text(encoding="utf-8"))["launches"][0]["relays"]
        self.assertEqual(relays[0]["user_message"], uuid)
        self.assertEqual(relays[0]["phrase"], self.PHRASE)
        self.assertEqual(json.loads(Path(self.state).read_text(encoding="utf-8"))["remediations"], {})

    def test_relay_answer_must_be_in_this_coordinators_session(self):
        self.row(self.PHRASE, session="b")
        with self.assertRaisesRegex(Invalid, "coordinator"):
            coordinator.relay(self.state, self.launched["session"], self.PHRASE, self.transcript, "b", self.asked)

    def test_non_interactive_never_relays(self):
        coordinator.finish(self.state, "stopped", "test")
        state = coordinator.start(self.project, "STO-1", "a", True)["state"]
        self.row(self.PHRASE)
        with self.assertRaisesRegex(Invalid, "never relays"):
            coordinator.relay(state, self.launched["session"], self.PHRASE, self.transcript, "a", self.asked)


class PhaseTests(ProjectBase):
    """One fresh session per phase (spec §5.5), its model by role (§5.6), escalation, owner questions."""
    BUILD = "/notion-dev:work STO-7 --non-interactive --phase build"
    BUILD_DONE = dict(command="ticket", phase="build", outcome="phase-done", merge_sha=None, ci="pending")

    def setUp(self):
        super().setUp()
        self.transcript = self.dir / "coordinator.jsonl"
        self.transcript.write_text("", encoding="utf-8")

    def config(self, value):
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude/notion-dev.config.json").write_text(json.dumps(value), encoding="utf-8")

    def begin(self, non_interactive=False):
        self.state = coordinator.start(self.project, "STO-1", "a", non_interactive)["state"]
        return self.state

    def phase(self, phase, role, ticket="STO-7", prompt=None, parent=None):
        return coordinator.record_launch(self.state, "phase", prompt or self.BUILD, ticket, parent,
                                         phase=phase, role=role)

    def result(self, session, **change):
        path = result_path(self.project, session)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sample_result(session, **change)), encoding="utf-8")

    def doc(self):
        return json.loads(Path(self.state).read_text(encoding="utf-8"))

    def resumes(self):
        return [c for c in self.calls() if c[:2] == ["--bg", "--resume"]]

    def fresh_launches(self):
        return [c for c in self.calls() if c[:1] == ["--bg"] and c[1:2] != ["--resume"]]

    def row(self, text, session="a"):
        value = {"type": "user", "sessionId": session, "uuid": "u-" + str(len(self.transcript.read_text().splitlines())),
                 "timestamp": coordinator.stamp().replace("+00:00", "Z"),
                 "message": {"role": "user", "content": [{"type": "text", "text": text}]}}
        with self.transcript.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(value) + "\n")
        return value["uuid"]

    def test_every_session_may_write_in_the_primary_checkout(self):
        """Its run files are there. Claude Code refused a build its `context.md`, and no ticket got past the build."""
        self.config({"parallel": {"maxConcurrent": 3}})
        self.begin()
        launched = [self.phase(*pair) for pair in (("build", "build-product"), ("review", "review-product"), ("record", "record"))]
        launched.append(coordinator.record_launch(self.state, "new-info", '/notion-dev:new-info "x" --non-interactive', None,
                                                  launched[0]["session"]))
        launched.append(coordinator.record_launch(self.state, "followup", "/notion-dev:work STO-9 --non-interactive", "STO-9",
                                                  launched[2]["session"], role="build-product"))
        doc = self.doc(); doc["remediations"] = {}; coordinator.atomic_json(Path(self.state), doc)
        for one in launched:
            coordinator.remediate(self.state, one["session"], "continue this run", relay=True)
            doc = self.doc(); doc["remediations"] = {}; coordinator.atomic_json(Path(self.state), doc)
        calls = self.fresh_launches() + self.resumes()
        self.assertEqual(len(calls), 10)
        for call in calls:
            self.assertEqual([json.loads(call[i + 1]) for i, a in enumerate(call) if a == "--settings"],
                             [{"env": {"NOTION_DEV_LAUNCHED": "1"}, "worktree": {"bgIsolation": "none"}}], call)

    def test_launch_passes_model_and_effort(self):
        self.begin()
        build = self.phase("build", "build-product")
        self.assertEqual(self.fresh_launches()[-1], ["--bg", *MARK, "--model", "opus", "--effort", "high", self.BUILD])
        launch = self.doc()["launches"][0]
        self.assertEqual((launch["kind"], launch["phase"], launch["role"], launch["model"], launch["effort"]),
                         ("phase", "build", "build-product", "opus", "high"))
        listed = next(s for s in self.world()["sessions"] if s.get("id") == build["id"])
        self.assertEqual((listed["model"], listed["effort"]), ("opus", "high"))
        coordinator.remediate(self.state, build["session"], "continue this run from its runtime", relay=True)
        self.assertEqual(self.resumes()[-1], ["--bg", "--resume", build["session"], *MARK, "--model", "opus", "--effort",
                                              "high", "continue this run from its runtime"])
        coordinator.judge(self.state, build["session"], "accepted", "phase-done")   # frees its slot (maxConcurrent)
        self.config({"models": {"record": {"model": "haiku", "effort": "low"}}})
        coordinator.record_launch(self.state, "phase", "/notion-dev:work STO-7 --non-interactive --phase record",
                                  "STO-7", build["session"], phase="record", role="record")
        self.assertEqual(self.fresh_launches()[-1][3:7], ["--model", "haiku", "--effort", "low"])   # after --settings
        self.config({"models": {"scout": {"model": "haiku"}}})
        coordinator.record_launch(self.state, "phase", "/notion-dev:work STO-8 --non-interactive --phase build",
                                  "STO-8", None, phase="build", role="scout")
        self.assertEqual(self.fresh_launches()[-1], ["--bg", *MARK, "--model", "haiku",
                                                     "/notion-dev:work STO-8 --non-interactive --phase build"])
        before = len(self.fresh_launches())
        for phase, role, ticket in (("build", None, "STO-7"), ("build", "no-such-role", "STO-7"), ("deploy", "record", "STO-7"),
                                    ("review", "review-product", None)):
            with self.assertRaises(Invalid):
                coordinator.record_launch(self.state, "phase", self.BUILD, ticket, None, phase=phase, role=role)
        self.assertEqual(len(self.fresh_launches()), before)          # refused before anything starts
        coordinator.record_launch(self.state, "next-task", "/notion-dev:work STO-1", None, None)
        self.assertEqual(self.fresh_launches()[-1], ["--bg", *MARK, "/notion-dev:work STO-1"])

    def test_launch_refuses_over_concurrency(self):
        self.begin()
        first = self.phase("build", "build-product")
        second = self.phase("build", "build-product", ticket="STO-8",
                            prompt="/notion-dev:work STO-8 --non-interactive --phase build")
        before = len(self.fresh_launches())
        with self.assertRaisesRegex(Invalid, "maxConcurrent"):
            self.phase("build", "build-product", ticket="STO-9",
                       prompt="/notion-dev:work STO-9 --non-interactive --phase build")
        self.assertEqual(len(self.fresh_launches()), before)          # refused before anything started
        coordinator.record_launch(self.state, "new-info", '/notion-dev:new-info "x" --non-interactive', None,
                                  first["session"])                   # only phase sessions count
        coordinator.judge(self.state, first["session"], "accepted", "phase-done")
        coordinator.retire(self.state, first["session"])
        third = self.phase("build", "build-product", ticket="STO-9",
                           prompt="/notion-dev:work STO-9 --non-interactive --phase build")
        self.assertEqual(len(self.fresh_launches()), before + 2)
        coordinator.retire(self.state, second["session"])              # retired without a verdict frees it too
        self.phase("review", "review-product", prompt="/notion-dev:work STO-7 --non-interactive --phase review",
                   parent=third["session"])
        self.assertEqual(len(self.fresh_launches()), before + 3)
        self.config({"parallel": {"maxConcurrent": 3}})
        self.phase("build", "build-product", ticket="STO-11", prompt="/notion-dev:work STO-11 --non-interactive --phase build")
        with self.assertRaisesRegex(Invalid, "maxConcurrent is 3 and 3"):
            self.phase("build", "build-product", ticket="STO-12",
                       prompt="/notion-dev:work STO-12 --non-interactive --phase build")
        self.config({"parallel": {"maxConcurrent": 0}})
        with self.assertRaisesRegex(Invalid, "maxConcurrent"):
            self.phase("build", "build-product", ticket="STO-10",
                       prompt="/notion-dev:work STO-10 --non-interactive --phase build")

    def test_next_phase_product_chain(self):
        state = {"root": str(self.project)}
        built = coordinator.next_phase(state, sample_result("s", **self.BUILD_DONE))
        self.assertEqual((built["phase"], built["prompt"], built["role"], built["action"]),
                         ("review", "/notion-dev:work STO-7 --non-interactive --phase review", "review-product", "launch"))
        self.assertFalse(built["escalate"])
        reviewed = coordinator.next_phase(state, sample_result("s", command="finalize", phase="review",
                                                               outcome="phase-done"))
        self.assertEqual((reviewed["phase"], reviewed["prompt"], reviewed["role"]),
                         ("record", "/notion-dev:work STO-7 --non-interactive --phase record", "record"))
        recorded = coordinator.next_phase(state, sample_result("s", command="finalize", phase="record"))
        self.assertEqual((recorded["phase"], recorded["prompt"], recorded["action"]), (None, None, "judge"))
        unmerged = coordinator.next_phase(state, sample_result("s", command="finalize", phase="review",
                                                               outcome="phase-done", merge_sha=None))
        self.assertEqual((unmerged["phase"], unmerged["action"]), (None, "resume"))
        no_pr = coordinator.next_phase(state, sample_result("s", **dict(self.BUILD_DONE, pr=None)))
        self.assertEqual((no_pr["phase"], no_pr["action"]), (None, "resume"))
        no_key = coordinator.next_phase(state, sample_result("s", **dict(self.BUILD_DONE, ticket=None)))
        self.assertEqual((no_key["phase"], no_key["action"]), (None, "resume"))

    def test_next_phase_internal_skips_review(self):
        state = {"root": str(self.project)}
        merged = coordinator.next_phase(state, sample_result("s", command="ticket", phase="review", lane="internal",
                                                             outcome="phase-done"))
        self.assertEqual((merged["phase"], merged["prompt"], merged["role"]),
                         ("record", "/notion-dev:work STO-7 --non-interactive --phase record", "record"))
        early = coordinator.next_phase(state, sample_result("s", **dict(self.BUILD_DONE, lane="internal")))
        self.assertEqual((early["phase"], early["action"]), (None, "resume"))
        upgraded = coordinator.next_phase(state, sample_result("s", **self.BUILD_DONE))   # recheck → product
        self.assertEqual(upgraded["phase"], "review")

    def test_split_review_false_skips_review_phase(self):
        self.config({"phases": {"splitReview": False}})
        state = {"root": str(self.project)}
        merged = coordinator.next_phase(state, sample_result("s", **dict(self.BUILD_DONE, merge_sha="1a2b3c4")))
        self.assertEqual((merged["phase"], merged["role"]), ("record", "record"))
        as_review = coordinator.next_phase(state, sample_result("s", command="ticket", phase="review",
                                                                outcome="phase-done"))
        self.assertEqual(as_review["phase"], "record")
        unmerged = coordinator.next_phase(state, sample_result("s", **self.BUILD_DONE))
        self.assertEqual((unmerged["phase"], unmerged["action"]), (None, "resume"))
        self.config({"phases": {"splitReview": True}})
        self.assertEqual(coordinator.next_phase(state, sample_result("s", **self.BUILD_DONE))["phase"], "review")

    def test_a_remediation_resumes_on_the_next_model_tier(self):
        self.begin()
        build = self.phase("build", "build-internal")
        relayed = coordinator.remediate(self.state, build["session"], "continue after the outage", relay=True)
        self.assertEqual(self.resumes()[-1][5:9], ["--model", "sonnet", "--effort", "high"])   # a relay keeps the tier
        self.assertEqual((relayed["model"], relayed["effort"]), ("sonnet", "high"))
        self.assertTrue(self.doc()["launches"][0]["remediations"][0]["relay"])
        with patch.dict(coordinator.__dict__, {"REMEDIATION_BOUND": 3}):
            self.tier_steps(build)

    def tier_steps(self, build):
        after = coordinator.phase_after(self.state, build["session"])
        self.assertEqual((after["action"], after["session_tier"], after["remediation_tier"]),
                         ("resume", {"model": "sonnet", "effort": "high"}, {"model": "opus", "effort": "high"}))
        done = coordinator.remediate(self.state, build["session"], "continue this run from its runtime")
        self.assertEqual(self.resumes()[-1][:9], ["--bg", "--resume", build["session"], *MARK, "--model", "opus", "--effort", "high"])
        self.assertEqual((done["model"], done["effort"]), ("opus", "high"))
        launch = self.doc()["launches"][0]
        self.assertEqual((launch["model"], launch["effort"]), ("opus", "high"))     # later resumes keep the tier
        self.assertEqual(launch["remediations"][1]["from"], {"model": "sonnet", "effort": "high"})
        after = coordinator.phase_after(self.state, build["session"])
        self.assertEqual((after["session_tier"], after["remediation_tier"]), ({"model": "opus", "effort": "high"}, None))
        resumed = len(self.resumes())
        with self.assertRaisesRegex(Invalid, "no higher tier: escalate to the owner"):
            coordinator.remediate(self.state, build["session"], "retry the failed check")
        self.assertEqual(len(self.resumes()), resumed)                               # refused before resuming
        self.assertEqual(len(self.doc()["launches"][0]["remediations"]), 2)          # and spends nothing
        coordinator.remediate(self.state, build["session"], "the owner chose A", relay=True)
        self.assertEqual(self.resumes()[-1][5:9], ["--model", "opus", "--effort", "high"])
        with self.assertRaisesRegex(Invalid, "remediation bound"):
            coordinator.remediate(self.state, build["session"], "fourth", relay=True)

    def test_stopped_phase_is_resumed_not_advanced(self):
        self.begin()
        build = self.phase("build", "build-product")
        waited = coordinator.wait(self.state, build["session"], seconds=5, interval=0)
        self.assertEqual(waited["outcome"], "handback")              # settled with no result
        after = coordinator.phase_after(self.state, build["session"])
        self.assertEqual((after["phase"], after["action"]), (None, "resume"))
        for outcome in ("stopped", "failed"):
            self.result(build["session"], **dict(self.BUILD_DONE, outcome=outcome))
            after = coordinator.phase_after(self.state, build["session"])
            self.assertEqual((after["phase"], after["action"]), (None, "resume"), outcome)
        self.result(build["session"], **dict(self.BUILD_DONE, closeout={"found": 1, "resolved": 0,
                                                                         "tracked": 0, "blocked": 0}))
        self.assertEqual(coordinator.phase_after(self.state, build["session"])["action"], "resume")  # garbled
        coordinator.remediate(self.state, build["session"], "continue this run from its runtime", relay=True)
        self.result(build["session"], **self.BUILD_DONE)
        old = time.time() - 600                                       # written before the resume
        os.utime(result_path(self.project, build["session"]), (old, old))
        self.assertEqual(coordinator.phase_after(self.state, build["session"])["action"], "resume")
        coordinator.remediate(self.state, build["session"], "continue this run from its runtime", relay=True)
        with self.assertRaisesRegex(Invalid, "remediation bound"):
            coordinator.remediate(self.state, build["session"], "third")
        self.assertEqual(len(self.fresh_launches()), 1)               # never the next phase
        os.utime(result_path(self.project, build["session"]), None)
        self.assertEqual(coordinator.phase_after(self.state, build["session"])["phase"], "review")

    def test_escalation_resumes_build_then_review(self):
        self.begin()
        build = self.phase("build", "build-product")
        self.result(build["session"], **self.BUILD_DONE)
        review = self.phase("review", "review-product", prompt="/notion-dev:work STO-7 --non-interactive --phase review",
                            parent=build["session"])
        question = "Why does the cache key include the tenant? A shared key halves misses."
        self.result(review["session"], command="finalize", phase="review", outcome="stopped", merge_sha=None,
                    questions=[{"to": "build", "text": question}])
        after = coordinator.phase_after(self.state, review["session"])
        self.assertEqual((after["phase"], after["escalate"], after["action"]), (None, True, "escalate"))
        first = coordinator.escalate(self.state, review["session"], build["session"], seconds=0, interval=0)
        self.assertEqual(first["stage"], "build")
        asked = self.resumes()[-1]
        self.assertEqual(asked[:9], ["--bg", "--resume", build["session"], *MARK, "--model", "opus", "--effort", "high"])
        self.assertIn(question, asked[9])
        answer = "Tenants share no rows; a shared key would serve one tenant's data to another."
        self.result(build["session"], **dict(self.BUILD_DONE, notes=answer))
        again = coordinator.escalate(self.state, review["session"], build["session"], seconds=5, interval=0)
        self.assertEqual((again["stage"], again["answer"]), ("review", answer))
        told = self.resumes()[-1]
        self.assertEqual(told[:9], ["--bg", "--resume", review["session"], *MARK, "--model", "opus", "--effort", "high"])
        self.assertIn(answer, told[9])
        self.assertEqual(len(self.resumes()), 2)                      # build once, review once
        calls = self.calls()
        build_stop = max(i for i, c in enumerate(calls) if c[:2] == ["stop", build["id"]])
        self.assertGreater(build_stop, calls.index(asked))            # stopped again after answering
        self.assertFalse([c for c in calls[build_stop:] if c[:2] == ["rm", build["id"]]])   # and still listed
        self.assertTrue(any(s.get("id") == build["id"] for s in self.world()["sessions"]))
        escalation = next(l for l in self.doc()["launches"] if l["session"] == review["session"])["escalations"][0]
        self.assertEqual((escalation["build"], escalation["questions"], escalation["answer"]),
                         (build["session"], [question], answer))
        with self.assertRaisesRegex(Invalid, "no question for the build"):
            coordinator.escalate(self.state, review["session"], build["session"], seconds=0, interval=0)

    def stamp_ns(self, session, ahead_ms):
        """Give a result a distinct mtime: a coarse filesystem clock can repeat one within a test."""
        ns = time.time_ns() + ahead_ms * 1000000
        os.utime(result_path(self.project, session), ns=(ns, ns))

    def escalation_round(self, review, build, number):
        self.result(review["session"], command="finalize", phase="review", outcome="stopped", merge_sha=None,
                    questions=[{"to": "build", "text": "Question " + str(number) + "?"}])
        self.stamp_ns(review["session"], 10 * number)
        asked = coordinator.escalate(self.state, review["session"], build["session"], seconds=0, interval=0)
        self.assertEqual(asked["stage"], "build")
        self.result(build["session"], **dict(self.BUILD_DONE, notes="Answer " + str(number) + "."))
        self.stamp_ns(build["session"], 10 * number + 5)
        return coordinator.escalate(self.state, review["session"], build["session"], seconds=5, interval=0)

    def chain(self):
        self.begin()
        build = self.phase("build", "build-product")
        review = self.phase("review", "review-product", prompt="/notion-dev:work STO-7 --non-interactive --phase review",
                            parent=build["session"])
        return build, review

    def test_escalation_is_bounded_per_ticket(self):
        build, review = self.chain()
        for number in (1, 2):
            self.assertEqual(self.escalation_round(review, build, number)["stage"], "review")
        asked_build = lambda: [c for c in self.resumes() if c[2] == build["session"]]
        self.assertEqual(len(asked_build()), 2)
        self.result(review["session"], command="finalize", phase="review", outcome="stopped", merge_sha=None,
                    questions=[{"to": "build", "text": "Question 3?"}])
        self.stamp_ns(review["session"], 30)
        with self.assertRaisesRegex(Invalid, "escalation bound"):
            coordinator.escalate(self.state, review["session"], build["session"], seconds=0, interval=0)
        self.assertEqual(len(asked_build()), 2)                       # no third question reached the build
        self.assertEqual(self.doc()["escalations"], {"STO-7": 2})

    def test_escalation_refuses_the_wrong_sessions_and_an_empty_answer(self):
        self.config({"parallel": {"maxConcurrent": 3}})
        build, review = self.chain()
        other = self.phase("build", "build-product", ticket="STO-8",
                           prompt="/notion-dev:work STO-8 --non-interactive --phase build")
        self.result(review["session"], command="finalize", phase="review", outcome="stopped", merge_sha=None,
                    questions=[{"to": "build", "text": "Why?"}])
        with self.assertRaisesRegex(Invalid, "same ticket"):
            coordinator.escalate(self.state, review["session"], other["session"], seconds=0, interval=0)
        with self.assertRaisesRegex(Invalid, "not a review-phase session"):
            coordinator.escalate(self.state, build["session"], build["session"], seconds=0, interval=0)
        with self.assertRaisesRegex(Invalid, "not a build-phase session"):
            coordinator.escalate(self.state, review["session"], review["session"], seconds=0, interval=0)
        self.assertEqual(self.resumes(), [])                          # refused before anything was resumed
        coordinator.escalate(self.state, review["session"], build["session"], seconds=0, interval=0)
        self.result(build["session"], **dict(self.BUILD_DONE, notes="   "))
        self.stamp_ns(build["session"], 5)
        with self.assertRaisesRegex(Invalid, "no answer in `notes`"):
            coordinator.escalate(self.state, review["session"], build["session"], seconds=5, interval=0)
        self.assertEqual([c[2] for c in self.resumes()], [build["session"]])   # the review was never told

    def test_build_session_kept_until_record_accepted(self):
        self.begin()
        build = self.phase("build", "build-product")
        review = self.phase("review", "review-product", prompt="/notion-dev:work STO-7 --non-interactive --phase review")
        for launch in (build, review):
            coordinator.judge(self.state, launch["session"], "accepted", "phase-done, no problems")
            coordinator.retire(self.state, launch["session"])
        finished = coordinator.finish(self.state, "stopped", "an escalation the owner did not resolve")
        self.assertEqual(finished["removed"], [review["id"]])
        self.assertIn(build["id"], finished["kept"])
        self.assertEqual(finished["held"], [build["id"]])                # a stopped run names what it keeps
        self.assertNotIn(build["id"], [c[1] for c in self.calls() if c[0] == "rm"])
        self.assertTrue(any(s.get("id") == build["id"] for s in self.world()["sessions"]))
        self.begin()                                                  # the stopped run resumes
        record = self.phase("record", "record", prompt="/notion-dev:work STO-7 --non-interactive --phase record")
        self.assertTrue(coordinator.retire(self.state, record["session"])["retired"])
        self.assertEqual(coordinator.finish(self.state, "stopped", "x")["removed"], [record["id"]])  # not yet accepted
        self.begin()
        coordinator.judge(self.state, record["session"], "accepted", "the §5 standard holds")
        finished = coordinator.finish(self.state, "stopped", "y")      # accepted record releases it, even stopped
        self.assertEqual((finished["removed"], finished["held"]), ([build["id"]], []))
        self.assertFalse(any(s.get("id") == build["id"] for s in self.world()["sessions"]))

    def test_complete_releases_every_hold(self):
        self.begin()
        build = self.phase("build", "build-product")
        coordinator.judge(self.state, build["session"], "accepted", "phase-done")
        coordinator.retire(self.state, build["session"])
        finished = coordinator.finish(self.state, "complete", None)
        self.assertEqual((finished["removed"], finished["held"]), ([build["id"]], []))

    def test_a_ticketless_build_that_selected_nothing_is_not_held(self):
        self.begin()
        build = coordinator.record_launch(self.state, "phase", "/notion-dev:work STO-1 --non-interactive --phase build",
                                          None, None, phase="build", role="build-product")
        self.result(build["session"], command="next-task", phase="none", outcome="none-selected", ticket=None, pr=None,
                    merge_sha=None)
        self.assertEqual(coordinator.phase_after(self.state, build["session"])["action"], "end")
        coordinator.judge(self.state, build["session"], "accepted", "nothing left to select")
        coordinator.retire(self.state, build["session"])
        self.assertEqual(coordinator.finish(self.state, "stopped", "none selected")["removed"], [build["id"]])
        self.begin()
        named = self.phase("build", "build-product")                    # a ticket, but it ended none-selected
        self.result(named["session"], command="next-task", phase="none", outcome="none-selected", pr=None, merge_sha=None)
        coordinator.phase_after(self.state, named["session"])
        coordinator.retire(self.state, named["session"])
        self.assertEqual(coordinator.finish(self.state, "stopped", "none selected")["removed"], [named["id"]])

    def test_owner_question_relayed(self):
        self.begin()
        review = self.phase("review", "review-product", prompt="/notion-dev:work STO-7 --non-interactive --phase review")
        question = "Ship the date as ISO 8601 or as the locale's format?"
        self.result(review["session"], command="finalize", phase="review", outcome="stopped", merge_sha=None,
                    questions=[{"to": "owner", "text": question}],
                    approvals_needed=[{"phrase": "approve STO-7 round 4", "reason": "review cap"}])
        after = coordinator.phase_after(self.state, review["session"])
        self.assertEqual((after["phase"], after["action"]), (None, "ask-owner"))
        self.assertEqual(after["questions"], [question])
        self.assertEqual(after["approvals"], [{"phrase": "approve STO-7 round 4", "reason": "review cap"}])
        self.assertIn(question, after["cause"])
        asked = time.time() - 5
        with self.assertRaisesRegex(Invalid, "no matching user answer"):
            coordinator.relay(self.state, review["session"], None, self.transcript, "a", asked, question=question)
        uuid = self.row("ISO 8601, always.")
        with self.assertRaisesRegex(Invalid, "no such question"):          # only a question the session asked
            coordinator.relay(self.state, review["session"], None, self.transcript, "a", asked, question="Deploy now?")
        with self.assertRaisesRegex(Invalid, "never both"):
            coordinator.relay(self.state, review["session"], "approve STO-7 round 4", self.transcript, "a", asked,
                              question=question)
        self.assertEqual(self.resumes(), [])
        sent = coordinator.relay(self.state, review["session"], None, self.transcript, "a", asked, question=question)
        self.assertEqual(sent["user_message"], uuid)
        self.assertEqual(self.resumes()[-1], ["--bg", "--resume", review["session"], *MARK, "--model", "opus", "--effort", "high",
                                              "ISO 8601, always."])
        relays = next(l for l in self.doc()["launches"] if l["session"] == review["session"])["relays"]
        self.assertEqual((relays[0]["question"], relays[0]["user_message"], relays[0]["user_text"]),
                         (question, uuid, "ISO 8601, always."))
        self.assertEqual(self.doc()["remediations"], {})
        coordinator.finish(self.state, "stopped", "test")
        self.begin(non_interactive=True)
        self.row("ISO 8601, always.")
        with self.assertRaisesRegex(Invalid, "never relays"):
            coordinator.relay(self.state, review["session"], None, self.transcript, "a", asked, question=question)
        coordinator.finish(self.state, "stopped", after["cause"])
        self.assertEqual(self.doc()["cause"], after["cause"])
        self.assertEqual(len(self.resumes()), 1)

    def test_the_owners_answer_is_the_first_typed_message_after_the_question(self):
        self.begin()
        review = self.phase("review", "review-product", prompt="/notion-dev:work STO-7 --non-interactive --phase review")
        question = "Ship the date as ISO 8601 or as the locale's format?"
        self.result(review["session"], command="finalize", phase="review", outcome="stopped", merge_sha=None,
                    questions=[{"to": "owner", "text": question}])
        asked = time.time() - 5
        self.row("<command-name>/context</command-name>\n<command-message>context</command-message>")
        self.row("<local-command-stdout>Context usage: 41%</local-command-stdout>")
        self.row("<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n</task-notification>")
        with self.assertRaisesRegex(Invalid, "no matching user answer"):    # none of those is an answer
            coordinator.relay(self.state, review["session"], None, self.transcript, "a", asked, question=question)
        first = self.row("ISO 8601, always.")
        self.row("Also, what is the ETA?")                                    # a later message is not the answer
        sent = coordinator.relay(self.state, review["session"], None, self.transcript, "a", asked, question=question)
        self.assertEqual((sent["user_message"], sent["relayed"]), (first, "ISO 8601, always."))
        self.assertEqual(self.resumes()[-1][-1], "ISO 8601, always.")

    def test_a_blocked_result_goes_to_the_owner_and_none_selected_ends(self):
        state = {"root": str(self.project)}
        blocked = coordinator.next_phase(state, sample_result("s", outcome="blocked", blocked=[{"cause": "no AWS creds"}],
                                                              closeout={"found": 1, "resolved": 0, "tracked": 0, "blocked": 1}))
        self.assertEqual((blocked["phase"], blocked["action"]), (None, "blocked"))
        self.assertIn("no AWS creds", blocked["cause"])
        for outcome in ("none-selected", "epic-complete"):
            ended = coordinator.next_phase(state, sample_result("s", phase="none", outcome=outcome))
            self.assertEqual((ended["phase"], ended["action"]), (None, "end"))


class CliTests(ProjectBase):
    SCRIPT = ROOT / "plugins/notion-dev/scripts/coordinator.py"

    def cli(self, *args, code=0):
        env = {**os.environ, "NOTION_DEV_SESSION_ID": "a"}
        done = subprocess.run([sys.executable, str(self.SCRIPT), *args], capture_output=True, encoding="utf-8",
                              cwd=str(self.project), env=env)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout or done.stderr)

    def test_cli_drives_one_iteration(self):
        started = self.cli("start", "--project", ".", "--epic", "STO-1", "--non-interactive")
        state = started["state"]
        launched = self.cli("launch", "--state", state, "--kind", "next-task",
                            "--prompt", "/notion-dev:work STO-1 --non-interactive")
        self.cli("wait", "--state", state, "--session", launched["session"], "--seconds", "0", "--interval", "0")
        saved = result_path(self.project, launched["session"])
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_bytes(b"\xef\xbb\xbf" + json.dumps(sample_result(launched["session"])).encode("utf-8") + b"\r\n")
        waited = self.cli("wait", "--state", state, "--session", launched["session"], "--seconds", "5", "--interval", "0")
        self.assertEqual(waited["outcome"], "done")
        view = self.cli("result-view", "--project", ".", "--session", launched["session"])
        self.assertEqual(view["outcome"], "resolved")
        self.assertEqual(view["problems"], [])
        self.cli("judge", "--state", state, "--session", launched["session"], "--verdict", "accepted", "--note", "ok")
        self.cli("retire", "--state", state, "--session", launched["session"])
        self.assertEqual(self.cli("finish", "--state", state, "--status", "complete")["status"], "complete")
        self.assertIn("error", self.cli("judge", "--state", state, "--session", "x", "--verdict", "accepted",
                                        "--note", "", code=2))
        self.assertGreater(self.cli("now")["epoch"], 1.7e9)

    def test_cli_chains_phases_and_escalates(self):
        state = self.cli("start", "--project", ".", "--epic", "STO-1")["state"]
        build = self.cli("launch", "--state", state, "--kind", "phase", "--phase", "build", "--ticket", "STO-7",
                         "--role", "build-product", "--prompt", "/notion-dev:work STO-7 --non-interactive --phase build")
        self.assertEqual((build["phase"], build["model"], build["effort"]), ("build", "opus", "high"))
        saved = result_path(self.project, build["session"])
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps(sample_result(build["session"], command="ticket", phase="build",
                                                  outcome="phase-done", merge_sha=None)), encoding="utf-8")
        nxt = self.cli("next-phase", "--state", state, "--session", build["session"])
        self.assertEqual((nxt["phase"], nxt["role"]), ("review", "review-product"))
        review = self.cli("launch", "--state", state, "--kind", "phase", "--phase", nxt["phase"], "--ticket", "STO-7",
                          "--role", nxt["role"], "--parent", build["session"], "--prompt", nxt["prompt"])
        result_path(self.project, review["session"]).write_text(json.dumps(sample_result(
            review["session"], command="finalize", phase="review", outcome="stopped", merge_sha=None,
            questions=[{"to": "build", "text": "Why a tenant key?"}])), encoding="utf-8")
        self.assertTrue(self.cli("next-phase", "--state", state, "--session", review["session"])["escalate"])
        asked = self.cli("escalate", "--state", state, "--from", review["session"], "--to", build["session"],
                         "--seconds", "0", "--interval", "0")
        self.assertEqual(asked["stage"], "build")
        refused = self.cli("launch", "--state", state, "--kind", "phase", "--phase", "build", "--prompt", "x", code=2)
        self.assertIn("--role", refused["error"])

    def test_cli_compatible_prints_batches(self):
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude/notion-dev.config.json").write_text(json.dumps(
            {"project": {"key": "SHOP"}, "tickets": {"repo": "dana/shop", "owner": "dana", "delivers": True}, "git": {"baseBranch": "main"},
             "parallel": {"maxConcurrent": 2, "hotFiles": ["**/package.json"]}}), encoding="utf-8")
        git = lambda *args: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=str(self.project), check=True)
        git("commit", "-q", "--allow-empty", "-m", "init")
        git("init", "-q", "--bare", str(self.dir / "origin.git"))
        git("remote", "add", "origin", str(self.dir / "origin.git"))
        git("push", "-q", "origin", "HEAD:refs/heads/main")
        world = fake_github.World(self.dir / "github.json")
        epic = world.add_issue("[SHOP-40] Export", labels=["epic"])

        def add(key, surface, accept=True, **more):
            title, body = "[%s] T" % key, "## Surface\n\n- %s" % surface if surface else "Sell."
            number = world.add_issue(title, body, parent=epic, **more)
            if accept:
                world.add_comment(number, ticket_model.marker("accept", ticket_model.fingerprint(title, body)))
            return number
        first = add("SHOP-1", "web/package.json")
        add("SHOP-2", "api/package.json")
        # What it waits for is GitHub's "blocked by", whatever its text says.
        add("SHOP-3", "docs/**\n\n## Blocked by\n\n- SHOP-2", blocked_by=[first])
        add("SHOP-4", "")
        add("SHOP-5", "lib/**", accept=False)
        run = lambda epic: subprocess.run([sys.executable, str(self.SCRIPT), "compatible", "--project", ".", "--epic", epic],
                                          capture_output=True, encoding="utf-8", cwd=str(self.project),
                                          env={**os.environ, **world.env()})
        done = run("shop-40")
        self.assertEqual(done.returncode, 0, done.stderr)
        # `docs/**` can hold a package.json, so SHOP-3 and SHOP-2 both reach the hot file and split.
        self.assertEqual(json.loads(done.stdout), {"batches": [["SHOP-1"], ["SHOP-2"], ["SHOP-3"], ["SHOP-4"]],
                                                   "max_concurrent": 2, "skipped": [{"key": "SHOP-5", "why": "not accepted yet"}],
                                                   "needs_owner": [], "reason": "",
                                                   "goal": {"recommendation": "continue", "rehome": [], "notes": []}})
        refused = run("SHOP-1")
        self.assertEqual((refused.returncode, json.loads(refused.stderr)["error"]), (2, "SHOP-1 is not an epic."))
        with world.edit() as state:
            state["issues"][str(epic)].update(state="closed", reason="completed")
        closed = json.loads(run("SHOP-40").stdout)
        self.assertEqual((closed["batches"], closed["skipped"]), ([], []))
        self.assertTrue(closed["reason"].startswith("SHOP-40 is "))

    def test_cli_wait_exits_one_while_pending(self):
        world = self.world(); world["settle_after"] = 1000; self.world(world)
        state = self.cli("start", "--project", ".", "--epic", "STO-1")["state"]
        launched = self.cli("launch", "--state", state, "--kind", "next-task", "--prompt", "/notion-dev:work STO-1")
        pending = self.cli("wait", "--state", state, "--session", launched["session"], "--seconds", "0", code=1)
        self.assertEqual(pending["outcome"], "working")


if __name__ == "__main__":
    unittest.main()
