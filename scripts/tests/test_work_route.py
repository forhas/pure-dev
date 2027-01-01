"""`/notion-dev:work`: where a run goes on (`workflow.py route`), and what `resume-pr` checks before it binds a pull request."""
import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import shlex
import sys
import unittest
from unittest import mock

import test_lean_workflow as lean
from test_card import Repo, iso, run, write
from test_lean_workflow import ROOT, runtime, workflow
from test_runtime import Board
from test_coordinator import sample_result
import coordinator
import fake_github
import result
import route
import ticket_model
from ticket_store import Store

OPEN, MERGED = "OPEN", "MERGED"


class Pulls:
    """`gh pr list --head` and `gh pr view`, answered from `self.prs`."""

    def pr(self, number, key="SHOP-1", state=OPEN, **more):
        row = {"number": number, "state": state, "isDraft": False, "headRefName": "ticket/%s-cart" % key,
               "isCrossRepository": False, "mergedAt": iso() if state == MERGED else None,
               "mergeCommit": {"oid": "a" * 40} if state == MERGED else None, **more}
        self.prs = [pr for pr in self.prs if pr["number"] != number] + [row]
        return row

    def gh(self, project, args, end):
        if self.down:
            raise workflow.Invalid("gh pr failed (exit 1): error connecting to api.github.com")
        if args[:2] == ["pr", "list"]:
            return [[pr for pr in self.prs if pr["headRefName"] == args[args.index("--head") + 1]]]
        found = [pr for pr in self.prs if str(pr["number"]) == args[2]]
        if not found:
            raise workflow.Invalid("gh pr view failed (exit 1): GraphQL: Could not resolve to a PullRequest with the number of " + args[2])
        return found

    def online(self):
        self.prs, self.down = [], False
        for context in (Board.online(self), mock.patch.object(workflow, "gh_values", self.gh)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)


class RouteTests(Repo, Pulls):
    def setUp(self):
        super().setUp()
        write(self.root / ".claude/notion-dev.config.json", json.dumps(
            {"project": {"key": "SHOP"}, "git": {"baseBranch": "main"}, "tickets": {"repo": "dana/shop", "owner": "dana", "delivers": True}}))
        self.world = fake_github.World(Path(self.temp.name) / "github.json")
        self.online()

    def add(self, key, body="## Requirements\n\nSell.\n", accepted=True, **more):
        number = self.world.add_issue("[%s] Cart" % key, body, **more)
        if accepted:
            self.world.add_comment(number, ticket_model.marker("accept", ticket_model.fingerprint("[%s] Cart" % key, body)))
        return number

    def change(self, number, **fields):
        with self.world.edit() as state:
            state["issues"][str(number)].update(fields)

    def run_marker(self, key="SHOP-1", state="stopped", session="old-session", **more):
        path = self.root / ".claude/notion-dev/runtime" / key / "state.json"
        write(path, json.dumps({"schema": runtime.SCHEMA, "run": "r1", "ticket": key, "ticket_source": None,
                                "events": [{"seq": 1, "kind": "run_started", "wall": 1767000000.0}]}))
        self.marker(key, **{"run": key, "session": "r1", "flow": "lean", "state": state, "phase": "implementation",
                            "runtime_state": str(path), "branch": "ticket/%s-cart" % key, "claude_session": session,
                            "heartbeat": iso(), **more})
        return str(path)

    def elsewhere(self, key="SHOP-1"):
        store = Store(self.root)
        store.me = {"machine": "other-machine", "checkout": "/x"}
        store.claim(key, "r9")

    def go(self, target="SHOP-1", **more):
        found = route.route(self.root, target, **more)
        for name in ("action", "key", "why", "pr", "state"):
            self.assertIn(name, found)
        self.assertTrue(found["why"])
        if found["action"] in ("skip", "refuse"):
            self.assertIn(found["outcome"], result.OUTCOMES)
        return found

    def command(self, *args):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["workflow.py", *args]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            code = workflow.main()
        return code, json.loads(out.getvalue())

    def both(self, target="SHOP-1", **more):
        """What the owner gets, then what an unattended run gets."""
        found, alone = self.go(target, **more), self.go(target, unattended=True, **more)
        return found, alone["action"]

    # ---- the table "What may start"

    def test_can_start(self):
        self.add("SHOP-1")
        found, alone = self.both("shop-1")
        self.assertEqual((found["action"], found["key"], found["state"], alone), ("start", "SHOP-1", "", "start"))

    def test_open_questions_are_asked_first(self):
        self.add("SHOP-1", "## Requirements\n\nSell.\n\n## Open questions\n\n- Which currency?\n")
        found, alone = self.both()
        self.assertEqual((found["action"], found["then"], len(found["questions"]), alone), ("ask", "start", 1, "skip"))

    def test_questions_of_a_ticket_that_is_not_accepted_take_one_yes(self):
        """What work.md says: the commands of `on_yes`, then the owner's answers go into the text."""
        self.add("SHOP-1", "## Requirements\n\nSell.\n\n## Open questions\n\n- Which currency?\n", accepted=False)
        found = self.go()
        self.assertEqual((found["action"], found["then"], len(found["questions"])), ("ask", "start", 1))
        for command in found["on_yes"]:
            _, op, key, _, seen = command.split()
            self.assertEqual(op, "accept")
            Store(self.root).accept(key, seen=seen)
        store = Store(self.root)
        store.edit("SHOP-1", body="## Requirements\n\nSell in euro.\n", seen=store.show("SHOP-1")["text"]["seen"])
        self.assertEqual(self.go()["action"], "start")

    def test_blocked(self):
        first = self.add("SHOP-2")
        self.add("SHOP-1", blocked_by=[first])
        found, alone = self.both()
        self.assertEqual((found["action"], found["then"], alone), ("ask", "start", "skip"))
        self.assertIn("waits for SHOP-2", found["why"])

    def test_on_hold_quotes_the_reason_and_a_yes_resumes(self):
        self.add("SHOP-1", "## Requirements\n\nSell.\n\n## On hold\n\nDana is away.\n", labels=["on hold"])
        found, alone = self.both()
        self.assertEqual((found["action"], found["on_yes"], alone), ("ask", ["tickets resume SHOP-1"], "skip"))
        self.assertIn("Dana is away", found["why"])

    def test_not_accepted_shows_the_text_and_a_yes_accepts_it(self):
        self.add("SHOP-1", accepted=False)
        found, alone = self.both()
        self.assertEqual((found["action"], alone), ("ask", "skip"))
        self.assertIn("Sell.", found["text"])
        self.assertEqual(found["on_yes"], ["tickets accept SHOP-1 --seen " + found["seen"]])

    def test_a_changed_ticket_is_asked_about_with_its_seen(self):
        number = self.add("SHOP-1")
        self.change(number, body="## Requirements\n\nSell more.\n")
        found, alone = self.both()
        self.assertEqual((found["action"], alone), ("ask", "skip"))
        self.assertTrue(found["seen"])
        self.assertIn("Sell more.", found.get("text") or found.get("changes"))

    def test_all_reasons_make_one_question(self):
        number = self.add("SHOP-1", labels=["on hold"])
        self.change(number, body="## Requirements\n\nSell more.\n\n## On hold\n\nDana is away.\n")
        found = self.go()
        self.assertEqual([c.split()[1] for c in found["on_yes"]], ["accept", "resume"])

    def test_in_progress_on_this_machine_goes_on(self):
        self.add("SHOP-1", labels=["in progress"])
        state = self.run_marker()
        found, alone = self.both()
        self.assertEqual((found["action"], found["state"], alone), ("continue", state, "continue"))

    def test_in_progress_elsewhere_offers_to_take_it_over(self):
        self.add("SHOP-1")
        self.elsewhere()
        found, alone = self.both()
        self.assertEqual((found["action"], found["then"], alone), ("take-over", "start", "skip"))
        self.assertIn("other-machine since", found["why"])

    def test_in_progress_without_a_machine_is_asked_about(self):
        self.add("SHOP-1", labels=["in progress"])
        found, alone = self.both()
        self.assertEqual((found["action"], alone), ("ask", "skip"))

    def test_closed_is_refused(self):
        self.add("SHOP-1", state="closed", reason="completed")
        found, alone = self.both()
        self.assertEqual((found["action"], alone), ("refuse", "refuse"))

    def test_a_ticket_with_a_problem_is_refused(self):
        self.add("SHOP-1", labels=["delivered"])
        self.assertIn("still open", self.go()["why"])

    # ---- the run in this checkout

    def test_a_live_run_of_another_session_is_asked_about_and_a_yes_stops_it(self):
        self.add("SHOP-1", labels=["in progress"])
        self.run_marker(state="running")
        found, alone = self.both(session="new-session")
        self.assertEqual((found["action"], found["then"], alone), ("ask", "continue", "skip"))
        self.assertIn("--session old-session", found["on_yes"][0])
        self.command(*shlex.split(found["on_yes"][0])[1:])
        self.assertEqual(self.go(session="new-session")["action"], "continue")
        self.run_marker(state="running")
        self.assertEqual(self.go(session="old-session")["action"], "continue")

    def test_an_old_build_flow_is_refused(self):
        self.add("SHOP-1")
        self.run_marker(flow="classic")
        self.assertIn("1.x", self.go()["why"])

    def test_a_damaged_run_is_refused_and_one_of_the_other_system_names_its_place(self):
        self.add("SHOP-1")
        state = Path(self.run_marker())
        for text in ("{", "[]", '{"schema": %d}' % runtime.SCHEMA):
            write(state, text)
            found = self.go()
            self.assertEqual(found["action"], "refuse")
            self.assertIn("damaged", found["why"])
        for wrong in (str(self.root), 5, ["x"]):
            self.run_marker(runtime_state=wrong)
            self.assertIn("damaged", self.go()["why"])
        for text in ("{", "[]", "5"):
            write(self.root / ".claude/notion-dev/runs/SHOP-1.json", text)
            self.assertIn("damaged", self.go()["why"])
        self.run_marker(runtime_state="/mnt/c/shop/state.json" if sys.platform == "win32" else "C:\\shop\\state.json", flow="classic")
        found = self.go()
        self.assertEqual(found["action"], "refuse")
        self.assertIn("finish it there", found["why"])

    def test_a_damaged_run_is_damaged_on_windows_too(self):
        """What is no path there was taken for a path of WSL, and the run could not be cleared."""
        self.add("SHOP-1")
        with mock.patch.object(workflow, "on_windows", return_value=True):
            for wrong in (5, ["x"], {"a": 1}, True):
                self.run_marker(runtime_state=wrong)
                self.assertIn("damaged", self.go()["why"], repr(wrong))
            self.run_marker(runtime_state="/home/dana/state.json")
            self.assertIn("started from WSL: finish it there", self.go()["why"])

    # ---- pull requests

    def test_an_open_pull_request_is_reviewed(self):
        self.add("SHOP-1", labels=["in progress"])
        self.run_marker()
        self.pr(7)
        found, alone = self.both()
        self.assertEqual((found["action"], found["pr"], alone), ("review", 7, "review"))
        self.assertEqual(self.go("7")["action"], "review")
        self.assertEqual(self.go(phase="build")["action"], "continue")
        self.assertEqual(self.go(phase="record")["action"], "refuse")
        self.pr(7, isDraft=True)
        self.assertEqual(self.go()["action"], "refuse")

    def test_a_merged_one_with_an_unfinished_record_is_recorded_in_every_state_of_the_ticket(self):
        number = self.add("SHOP-1", labels=["in progress"])
        state = self.run_marker()
        self.pr(7, state=MERGED)
        for fields in ({}, {"body": "Other."}, {"state": "closed", "state_reason": "completed"}):
            self.change(number, **fields)
            found, alone = self.both()
            self.assertEqual((found["action"], found["pr"], found["state"], alone), ("record", 7, state, "record"))
        self.assertEqual(self.go(phase="review")["action"], "review")

    def test_a_finished_run_is_not_recorded_again(self):
        self.add("SHOP-1", state="closed", reason="completed")
        self.run_marker(state="complete")
        self.pr(7, state=MERGED)
        self.assertEqual((self.go()["action"], self.go("7")["action"]), ("refuse", "refuse"))

    def test_the_code_is_in_another_repository_than_the_tickets(self):
        """A checkout without the run's marker finds the pull request by the comment, or by its branch."""
        code = fake_github.World(Path(self.temp.name) / "code.json", repo="dana/code")
        self.world.others = {"dana/code": str(code.path)}
        run("remote", "set-url", "origin", "https://github.com/dana/code.git", cwd=self.root)
        for key in ("SHOP-1", "SHOP-2"):
            self.add(key)
            self.elsewhere(key)
        Store(self.root).comment("SHOP-1", "pr", "r9", "Pull request: https://github.com/dana/code/pull/41")
        self.pr(41)
        self.pr(code.add_pull("[SHOP-2] Cart", "ticket/SHOP-2-cart"), "SHOP-2")
        for key in ("SHOP-1", "SHOP-2"):
            found, alone = self.both(key)
            self.assertEqual((found["action"], found["then"], found["pr"], alone), ("take-over", "review", self.prs[key == "SHOP-2"]["number"], "skip"))
        self.pr(41, state=MERGED, mergedAt=iso(-1))
        found = self.go()
        self.assertEqual((found["action"], found["then"], found["pr"]), ("take-over", "record", 41))

    def names(self, number, pr):
        """The run's comment on the ticket that names its pull request."""
        self.world.add_comment(number, ticket_model.marker("pr", "x%d" % pr) + "\nPull request: https://github.com/dana/shop/pull/%d" % pr)

    def test_a_merged_pull_request_of_earlier_work_does_not_count(self):
        number = self.add("SHOP-1")
        self.names(number, 7)
        Store(self.root).claim("SHOP-1", "r1")      # the current work began now
        self.pr(7, state=MERGED, mergedAt="2020-01-01T00:00:00Z")
        self.assertEqual(self.go()["action"], "start")
        self.assertEqual(self.go("7")["action"], "refuse")
        self.pr(7, state=MERGED, mergedAt="2099-01-01T00:00:00Z")
        self.assertEqual(self.go()["action"], "record")

    def test_a_second_open_pull_request_is_asked_about(self):
        number = self.add("SHOP-1", labels=["in progress"])
        self.run_marker()
        self.names(number, 9)
        self.pr(9, headRefName="ticket/SHOP-1-other")
        for state, then in ((OPEN, "review"), (MERGED, "record")):
            self.pr(7, state=state)
            for target in ("SHOP-1", "9"):
                with self.subTest(state=state, target=target):
                    found, alone = self.both(target)
                    self.assertEqual((found["action"], found["then"], found["pr"], alone), ("ask", then, 7, "refuse"))
                    self.assertIn("#7", found["why"])
                    self.assertIn("#9", found["why"])

    def test_naming_the_pull_request_of_the_run_settles_which_one_is_meant(self):
        number = self.add("SHOP-1", labels=["in progress"])
        self.run_marker()
        self.names(number, 9)
        self.pr(9, headRefName="ticket/SHOP-1-other")
        for state, then in ((OPEN, "review"), (MERGED, "record")):
            self.pr(7, state=state)
            for alone in (False, True):
                found = self.go("7", unattended=alone)
                self.assertEqual((found["action"], found["pr"]), (then, 7))
                self.assertIn("#9", found["why"])
        self.assertEqual(self.go("9")["action"], "ask")

    def test_a_named_pull_request_that_was_merged_before_this_run_is_not_its_own(self):
        self.add("SHOP-1", labels=["in progress"])
        self.run_marker()
        self.pr(7, state=MERGED, mergedAt="2020-01-01T00:00:00Z")
        self.assertEqual(self.go()["action"], "continue")
        found, alone = self.both("7")
        self.assertEqual((found["action"], found["then"], found["pr"], alone), ("ask", "continue", None, "refuse"))
        self.assertIn("#7 was merged before", found["why"])

    def test_two_open_ones_without_a_run_here(self):
        number = self.add("SHOP-1")
        for pr in (7, 9):
            self.names(number, pr)
            self.pr(pr, headRefName="ticket/SHOP-1-%d" % pr)
        found, alone = self.both()
        self.assertEqual((found["action"], found["pr"], alone), ("ask", 9, "refuse"))
        self.assertEqual((self.go("7")["action"], self.go("7")["pr"]), ("review", 7))
        self.assertIn("#9", self.go("7")["why"])
        Store(self.root).claim("SHOP-1", "r1")
        self.pr(7, state=MERGED, mergedAt="2020-01-01T00:00:00Z")
        self.assertIn("#7 was merged before", self.go("7")["why"])

    def test_a_merged_one_of_a_machine_that_is_gone_can_be_taken_over(self):
        number = self.add("SHOP-1")
        self.elsewhere()
        self.names(number, 7)
        self.pr(7, state=MERGED, mergedAt="2099-01-01T00:00:00Z")
        for fields in ({}, {"state": "closed", "state_reason": "completed"}):
            self.change(number, **fields)
            found, alone = self.both()
            self.assertEqual((found["action"], found["then"], found["pr"], alone), ("take-over", "record", 7, "skip"))
            self.assertIn("other-machine", found["why"])

    def test_a_comment_that_names_no_pull_request_is_passed_over(self):
        self.names(self.add("SHOP-1"), 404)
        self.assertEqual(self.go()["action"], "start")

    def test_a_named_pull_request_of_a_fork_is_refused(self):
        self.add("SHOP-1")
        self.pr(7, isCrossRepository=True)
        self.assertIn("fork", self.go("7")["why"])

    def test_a_run_that_has_to_stop_is_a_question_for_the_owner_and_not_the_end_of_the_epic(self):
        number = self.add("SHOP-1", labels=["in progress"])
        self.run_marker()
        self.change(number, body="## Requirements\n\nSell more.\n")
        found = self.go(unattended=True)
        self.assertEqual((found["action"], found["outcome"]), ("skip", "stopped"))
        written = sample_result("s", command="work", phase="none", ticket="SHOP-1", outcome=found["outcome"], pr=None, merge_sha=None,
                                questions=[{"to": "owner", "text": found["why"]}])
        self.assertEqual(result.validate(written), [])
        self.assertEqual(coordinator.next_phase({"root": str(self.root)}, written)["action"], "ask-owner")
        self.add("SHOP-2", accepted=False)
        self.assertEqual(self.go("SHOP-2", unattended=True)["outcome"], "none-selected")

    def test_a_pull_request_of_a_fork_or_of_another_ticket_does_not_count(self):
        self.add("SHOP-1", labels=["in progress"])
        self.run_marker()
        self.pr(7, isCrossRepository=True)
        self.assertEqual(self.go()["action"], "continue")
        self.pr(8, headRefName="dana/fix")
        self.assertIn("belongs to no ticket", self.go("8")["why"])

    def test_a_number_that_is_no_pull_request_names_the_key(self):
        self.assertIn("SHOP-9", self.go("9")["why"])

    def test_a_config_of_an_older_version_stops_with_its_line(self):
        write(self.root / ".claude/notion-dev.config.json", (ROOT / "scripts/fixtures/migrate/config-3.6.1.json").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "/notion-dev:"):
            route.route(self.root, "SHOP-1")

    def test_github_away_is_an_error_and_not_an_answer(self):
        self.add("SHOP-1")
        self.run_marker()
        self.down = True
        with self.assertRaises(ValueError):
            route.route(self.root, "SHOP-1")

    # ---- epics

    def epic(self):
        parent = self.add("SHOP-5", "## Goal\n\nSell.\n", labels=["epic"])
        self.add("SHOP-1", accepted=False, parent=parent)
        self.add("SHOP-2", parent=parent)
        return parent

    def test_an_epic_picks_its_next_ticket(self):
        self.epic()
        found, alone = self.both("SHOP-5")
        self.assertEqual((found["action"], found["key"], found["epic"], found["then"], alone),
                         ("pick", "SHOP-2", "SHOP-5", "start", "pick"))
        self.assertEqual([s["key"] for s in found["skipped"]], ["SHOP-1"])

    def test_an_epic_passes_over_a_ticket_another_session_works_on(self):
        parent = self.epic()
        self.add("SHOP-3", parent=parent)
        self.run_marker("SHOP-2", state="running")
        found = self.go("SHOP-5", session="new-session")
        self.assertEqual((found["key"], {s["key"] for s in found["skipped"]}), ("SHOP-3", {"SHOP-1", "SHOP-2"}))

    def begun(self, **run):
        """An epic with SHOP-1 begun here, and SHOP-2 that could start."""
        parent = self.add("SHOP-5", "## Goal\n\nSell.\n", labels=["epic"])
        number = self.add("SHOP-1", parent=parent)
        self.add("SHOP-2", parent=parent)
        Store(self.root).claim("SHOP-1", "r1")
        self.run_marker(**run)
        return number

    def held_up(self, then, *said, key="SHOP-1"):
        """The epic gives the answer of the ticket that is begun, never the next one."""
        found, alone = self.go("SHOP-5"), self.go("SHOP-5", unattended=True)
        self.assertEqual((found["action"], found["then"], found["key"], found["epic"]), ("ask", then, key, "SHOP-5"))
        self.assertEqual((alone["key"], alone["outcome"]), (key, "stopped"))
        self.assertIn(alone["action"], ("skip", "refuse"))
        for part in said:
            self.assertIn(part, found["why"])
            self.assertIn(part, alone["why"])
        return found

    def test_an_epic_stops_at_a_second_pull_request_of_a_ticket_that_is_begun(self):
        number = self.begun()
        self.names(number, 9)
        self.pr(7)
        self.pr(9, headRefName="ticket/SHOP-1-other")
        self.held_up("review", "#7", "#9")
        self.change(3, state="closed", reason="completed")      # also when nothing else is left
        self.held_up("review", "#7", "#9")

    def test_an_epic_stops_at_a_changed_text_of_a_ticket_that_is_begun(self):
        self.change(self.begun(), body="## Requirements\n\nSell more.\n")
        self.assertIn("tickets accept SHOP-1", self.held_up("continue", "changed")["on_yes"][0])

    def test_an_epic_stops_at_a_ticket_that_is_begun_and_on_hold(self):
        self.change(self.begun(), body="## Requirements\n\nSell.\n\n## On hold\n\nWait for Dana.\n")
        with self.world.edit() as state:
            fake_github.set_labels(state, state["issues"]["2"], ["in progress", "on hold"])
        self.assertIn("tickets resume SHOP-1", " ".join(self.held_up("continue", "on hold")["on_yes"]))

    def test_an_epic_stops_at_an_open_pull_request_without_a_run_here(self):
        parent = self.add("SHOP-5", "## Goal\n\nSell.\n", labels=["epic"])
        number = self.add("SHOP-1", parent=parent)
        self.add("SHOP-2", parent=parent)
        self.names(number, 7)
        self.pr(7)
        self.change(number, body="## Requirements\n\nSell more.\n")
        self.held_up("review", "changed")

    def test_an_epic_stops_at_a_claim_of_ours_whose_run_is_lost(self):
        self.change(self.begun(), body="## Requirements\n\nSell more.\n")
        (self.root / ".claude/notion-dev/runs/SHOP-1.json").unlink()
        self.held_up("start", "changed")

    def test_an_epic_stops_at_a_run_that_cannot_be_read(self):
        self.begun()
        Store(self.root).release("SHOP-1")      # the run alone says that it was begun
        (self.root / ".claude/notion-dev/runtime/SHOP-1/state.json").unlink()
        for alone in (False, True):
            found = self.go("SHOP-5", unattended=alone)
            self.assertEqual((found["action"], found["key"], found["outcome"]), ("refuse", "SHOP-1", "stopped"))

    def test_an_epic_passes_over_what_a_live_session_or_another_machine_works_on(self):
        number = self.begun(state="running")
        for body in ("## Requirements\n\nSell.\n", "## Requirements\n\nSell more.\n"):
            self.change(number, body=body)
            for alone in (False, True):
                found = self.go("SHOP-5", session="new", unattended=alone)
                self.assertEqual((found["action"], found["key"], [s["key"] for s in found["skipped"]]), ("pick", "SHOP-2", ["SHOP-1"]))
                self.assertIn("another session", found["skipped"][0]["why"])
        self.run_marker()
        store = Store(self.root)
        store.me = {"machine": "other-machine", "checkout": "/x"}
        self.change(number, body="## Requirements\n\nSell.\n")
        store.claim("SHOP-1", "r9", take_over=True)
        found = self.go("SHOP-5")
        self.assertEqual((found["key"], [s["key"] for s in found["skipped"]]), ("SHOP-2", ["SHOP-1"]))
        self.assertIn("other-machine", found["skipped"][0]["why"])
        self.change(3, state="closed", reason="completed")
        found = self.go("SHOP-5")
        self.assertEqual((found["key"], found["outcome"], found["why"]), ("", "none-selected", "no ticket of SHOP-5 can start"))

    def test_a_session_counts_as_live_only_for_a_while(self):
        self.begun()
        old = [(datetime.now(timezone.utc) - timedelta(minutes=age)).isoformat() for age in (1, 119, 121, 525600)]
        for beat, live in ((old[0], True), (old[1], True), (old[2], False), (old[3], False), ("yesterday", False), (None, False)):
            with self.subTest(beat=beat):
                self.run_marker(state="running", heartbeat=beat)
                found, alone = (self.go("SHOP-5", session="new", unattended=alone) for alone in (False, True))
                batches = coordinator.compatible(self.root, "SHOP-5")
                if live:
                    self.assertEqual((found["key"], alone["key"], batches["needs_owner"]), ("SHOP-2", "SHOP-2", []))
                    continue
                self.assertEqual((found["action"], found["key"], found["then"]), ("ask", "SHOP-1", "continue"))
                self.assertIn("--session old-session", found["on_yes"][0])
                self.assertEqual((alone["key"], alone["outcome"]), ("SHOP-1", "stopped"))
                self.assertIn("another session", alone["why"])
                self.assertEqual((batches["batches"], [t["key"] for t in batches["needs_owner"]]), ([], ["SHOP-1"]))

    # ---- `--all --parallel`

    def surfaces(self, **named):
        """An epic whose tickets SHOP-1, SHOP-2, … have these files as their Surface."""
        parent, numbers = self.add("SHOP-5", "## Goal\n\nSell.\n", labels=["epic"]), {}
        for key, files in named.items():
            body = "## Requirements\n\nSell.\n" + ("\n## Surface\n\n- %s\n" % files if files else "")
            numbers[key] = self.add("SHOP-" + key[1:], body, parent=parent)
        return numbers

    def parallel(self):
        found = coordinator.compatible(self.root, "SHOP-5")
        return found["batches"], {row["key"]: row["why"] for row in found["skipped"]}, found["needs_owner"]

    def test_parallel_stops_at_a_ticket_that_is_begun_and_needs_the_owner(self):
        numbers = self.surfaces(t1="web/**", t2="api/**")
        Store(self.root).claim("SHOP-1", "r1")
        self.run_marker()
        self.change(numbers["t1"], body="## Requirements\n\nSell more.\n")
        batches, skipped, asked = self.parallel()
        self.assertEqual((batches, [row["key"] for row in asked]), ([], ["SHOP-1"]))
        self.assertIn("changed", asked[0]["why"])
        self.assertIn("tickets accept SHOP-1", asked[0]["on_yes"][0])
        self.assertNotIn("SHOP-1", skipped)

    def test_parallel_first_goes_on_with_what_is_begun(self):
        numbers = self.surfaces(t1="web/**", t2="web/cart.ts", t3="api/**", t4="docs/**")
        with self.world.edit() as state:
            state["issues"][str(numbers["t4"])]["blocked_by"] = [numbers["t2"]]
            state["issues"][str(numbers["t2"])]["blocked_by"] = [numbers["t3"]]       # it was begun all the same
        Store(self.root).claim("SHOP-2", "r1")
        self.run_marker("SHOP-2")
        batches, skipped, asked = self.parallel()
        self.assertEqual((batches, skipped, asked), ([["SHOP-2", "SHOP-3"], ["SHOP-1", "SHOP-4"]], {}, []))
        self.change(numbers["t2"], state="closed", reason="completed")      # merged, and not recorded yet
        self.pr(7, "SHOP-2", MERGED)
        self.assertEqual(self.parallel()[0][0][0], "SHOP-2")

    def test_parallel_runs_nothing_beside_a_live_ticket_that_may_touch_the_same_files(self):
        numbers = self.surfaces(t1="web/**", t2="web/cart.ts", t3="api/**", t4="", t6="docs/**")
        self.add("SHOP-7", accepted=False, parent=1)
        with self.world.edit() as state:
            state["issues"][str(numbers["t6"])]["blocked_by"] = [numbers["t2"]]
        Store(self.root).claim("SHOP-1", "r1")

        def check():
            batches, skipped, asked = self.parallel()
            self.assertEqual((batches, asked, list(skipped)), ([["SHOP-3"]], [], ["SHOP-1", "SHOP-2", "SHOP-4", "SHOP-6", "SHOP-7"]))
            self.assertEqual(skipped["SHOP-7"], "not accepted yet")
            for key in ("SHOP-2", "SHOP-4", "SHOP-6"):
                self.assertIn({"SHOP-6": "SHOP-2"}.get(key, "SHOP-1"), skipped[key])
            self.assertIn("Surface", skipped["SHOP-4"])
            return skipped["SHOP-1"]
        self.run_marker(state="running")
        self.assertIn("another session", check())
        store = Store(self.root)
        store.me = {"machine": "other-machine", "checkout": "/x"}
        store.claim("SHOP-1", "r9", take_over=True)
        for path in (self.root / ".claude/notion-dev/runs").glob("*.json"):
            path.unlink()
        self.assertIn("other-machine", check())

    def test_an_epic_with_several_tickets_begun_names_where_each_one_is(self):
        """A single ticket read on its way must not lose what was read about the others."""
        for first, second in (("there", "folder"), ("folder", "there"), ("here", "folder"), ("there", "here")):
            with self.subTest(first=first, second=second):
                self.setUp()
                self.surfaces(t1="web/**", t2="api/**", t3="docs/**")
                for key, where in (("SHOP-1", first), ("SHOP-2", second)):
                    store = Store(self.root)
                    if where != "here":
                        store.me = {"machine": "other-machine" if where == "there" else store.me["machine"], "checkout": "/x"}
                    store.claim(key, "r1")
                here = [key for key, where in (("SHOP-1", first), ("SHOP-2", second)) if where == "here"]
                for key in here:
                    self.run_marker(key)
                places = {key: {"there": "other-machine", "folder": "in /x"}[where]
                          for key, where in (("SHOP-1", first), ("SHOP-2", second)) if where != "here"}
                found = self.go("SHOP-5", unattended=True)
                self.assertEqual((found["action"], found["key"]), ("pick", (here + ["SHOP-3"])[0]))
                batches, skipped, asked = self.parallel()
                self.assertEqual((batches, asked, list(skipped)), ([here + ["SHOP-3"]], [], list(places)))
                for key, place in places.items():
                    self.assertIn(place, skipped[key])

    def test_parallel_runs_nothing_beside_a_live_ticket_that_names_no_files(self):
        self.surfaces(t1="", t2="web/cart.ts", t3="api/**")
        Store(self.root).claim("SHOP-1", "r1")
        self.run_marker(state="running")
        batches, skipped, asked = self.parallel()
        self.assertEqual((batches, asked, list(skipped)), ([], [], ["SHOP-1", "SHOP-2", "SHOP-3"]))
        self.assertIn("SHOP-1", skipped["SHOP-3"])

    def goal(self):
        """SHOP-1 is done and the only line of the goal; SHOP-2 and SHOP-3 could start."""
        self.surfaces(t1="web/**", t2="api/**", t3="docs/**")
        self.change(2, state="closed", reason="completed")
        self.change(1, body="## Goal\n\nSell.\n\nDone when:\n- [SHOP-1] resolved\n")

    def test_parallel_begins_nothing_new_once_the_goal_is_met(self):
        self.goal()
        found = coordinator.compatible(self.root, "SHOP-5")
        self.assertEqual((found["batches"], found["needs_owner"]), ([], []))
        self.assertEqual((found["goal"]["recommendation"], found["goal"]["rehome"]), ("close", ["SHOP-2", "SHOP-3"]))
        self.assertIn("tickets close-epic SHOP-5", found["reason"])
        Store(self.root).claim("SHOP-3", "r1")      # what was begun is finished first
        self.run_marker("SHOP-3")
        self.assertEqual(self.parallel()[0], [["SHOP-3"]])

    def test_parallel_reads_the_brief_on_origin(self):
        """A pending re-scope is known there only, not in this checkout."""
        self.goal()
        clone = Path(self.temp.name) / "clone"
        run("clone", "-q", "-b", "main", str(self.bare), str(clone), cwd=self.root)
        write(clone / "knowledge/epic/SHOP-50-other.md", "## Open threads\n\n")
        write(clone / "knowledge/epic/SHOP-5-cart.md", "## Open threads\n\n- **Re-scope pending** \u2014 guests pay too\n")
        run("add", "-A", cwd=clone)
        run("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "brief", cwd=clone)
        run("push", "-q", "origin", "main", cwd=clone)
        found = coordinator.compatible(self.root, "SHOP-5")
        self.assertEqual((found["batches"], found["goal"]["recommendation"]), ([], "rescope"))
        self.assertIn("guests pay too", " ".join(found["goal"]["notes"]))
        self.assertIn("SHOP-5", found["reason"])

    def test_parallel_does_not_take_a_failed_fetch_for_a_missing_brief(self):
        self.goal()
        run("remote", "set-url", "origin", str(Path(self.temp.name) / "gone.git"), cwd=self.root)
        with self.assertRaisesRegex(workflow.Invalid, "could not be read"):
            coordinator.compatible(self.root, "SHOP-5")

    def test_an_epic_first_records_what_is_merged_and_goes_on_past_what_was_dropped(self):
        number = self.begun()
        self.change(number, state="closed", state_reason="not_planned", reason="not_planned")
        self.assertEqual(self.go("SHOP-5")["key"], "SHOP-2")
        self.change(number, state_reason="completed", reason="completed")
        self.pr(7, state=MERGED)
        found = self.go("SHOP-5", phase="build")
        self.assertEqual((found["action"], found["key"], found["then"], found["phase"]), ("pick", "SHOP-1", "record", "record"))

    def test_an_epic_with_nothing_to_start_says_so(self):
        parent = self.add("SHOP-5", "## Goal\n\nSell.\n", labels=["epic"])
        self.add("SHOP-1", accepted=False, parent=parent)
        found = self.go("SHOP-5")
        self.assertEqual((found["key"], found["outcome"], len(found["skipped"])), ("", "none-selected", 1))

    def test_all_drives_the_epic(self):
        self.epic()
        self.assertEqual(self.go("SHOP-5", everything=True)["action"], "drive")
        self.assertEqual(self.go("SHOP-5", everything=True, parallel=True)["action"], "drive")

    def test_what_does_not_go_together_is_refused(self):
        self.epic()
        for target, more in (("SHOP-5", {"parallel": True}), ("SHOP-2", {"parallel": True}),
                             ("SHOP-2", {"everything": True}), ("SHOP-2", {"everything": True, "parallel": True}),
                             ("SHOP-5", {"everything": True, "phase": "build"}), ("SHOP-5", {"phase": "review"}),
                             ("", {}), ("SHOP-99", {}), ("nonsense", {})):
            with self.subTest(target=target, **more):
                self.assertEqual(self.go(target, **more)["action"], "refuse")

    def test_a_closed_epic_is_complete(self):
        self.add("SHOP-5", "## Goal\n\nSell.\n", labels=["epic"], state="closed", reason="completed")
        self.assertEqual(self.go("SHOP-5", everything=True)["outcome"], "epic-complete")

    # ---- the command line

    def test_the_command_line(self):
        self.epic()
        where = ("route", "--project", str(self.root))
        for more, action in ((["--target", "SHOP-5", "--all", "--parallel"], "drive"), (["--target", "SHOP-1"], "ask"),
                             (["--target", "SHOP-1", "--unattended"], "skip"), (["--target", "SHOP-5", "--phase", "record"], "refuse")):
            code, found = self.command(*where, *more)
            self.assertEqual((code, found["action"]), (0, action))
        run("checkout", "-q", "-b", "ticket/SHOP-2-cart", cwd=self.root)
        self.assertEqual(self.command(*where)[1]["key"], "SHOP-2")
        self.world.signed_out = True
        with self.assertRaises(ValueError):       # the script turns it into exit 2
            self.command(*where, "--target", "SHOP-1")

    def test_lane_reads_the_type_of_the_ticket(self):
        self.add("SHOP-1", labels=["type: internal"])
        with mock.patch.object(workflow, "lane", return_value={}) as lane:
            self.command("lane", "--project", str(self.root), "--ticket", "SHOP-1")
        self.assertEqual(lane.call_args.args[1], "internal")

    # ---- it only looks

    def test_it_changes_nothing_on_github(self):
        self.epic()
        before = {k: v for k, v in self.world.load().items() if k != "calls"}
        for target in ("SHOP-1", "SHOP-2", "SHOP-5"):
            self.go(target)
        self.assertEqual({k: v for k, v in self.world.load().items() if k != "calls"}, before)

    def test_an_old_command_name_in_a_result_or_a_run_still_reads(self):
        for name in ("ticket", "finalize", "next-task", "run-epic", "work"):
            self.assertIn(name, result.COMMANDS)
        self.assertIn("next-task", coordinator.KINDS)
        self.add("SHOP-1", labels=["in progress"])
        self.run_marker(command="ticket")
        self.assertEqual(self.go()["action"], "continue")


class ResumeTests(unittest.TestCase, Pulls):
    """The run's repository is also the ticket's checkout here: `resume-pr` reads the claim itself."""
    config = lean.LeanTests.config
    run_git = lean.LeanTests.run_git

    def setUp(self):
        lean.LeanTests.setUp(self)
        self.config()
        self.world = self.board.world
        self.online()
        self.branch = "ticket/TEST-1"
        self.tree = self.root / "tree"

    def resume(self, merged=False, take_over=False, host="host-2"):
        pending = workflow.preflight(self.repo, host, True)
        return workflow.resume_pr(self.repo, pending["marker"], "TEST-1", self.state, self.tree, self.branch, merged, take_over)

    def ready(self):
        self.run_git("worktree", "add", "-q", "-b", self.branch, str(self.tree))

    def test_the_title_of_the_claim_is_the_one_the_run_read(self):
        with mock.patch.object(workflow, "claim", return_value={}) as claim, \
                mock.patch.object(sys, "argv", ["workflow.py", "claim", "--project", str(self.repo), "--preflight", "x",
                                                "--ticket", "TEST-1", "--state", str(self.state)]), \
                contextlib.redirect_stdout(io.StringIO()):
            workflow.main()
        self.assertEqual(claim.call_args.args[3], "Generic requirement")

    def claims(self):
        return [ref for ref in self.world.load()["refs"] if "/claims/" in ref]

    def test_merged_is_looked_up(self):
        before = self.state.read_bytes()
        self.assertFalse(self.resume(True)["passed"])
        self.pr(3, "TEST-1", headRefName=self.branch)
        self.assertIn("#3 is still open", self.resume(True)["reason"])
        self.pr(3, "TEST-2", MERGED)
        self.assertFalse(self.resume(True)["passed"])
        self.assertEqual(self.state.read_bytes(), before)
        self.pr(3, "TEST-1", MERGED, headRefName=self.branch)
        self.assertEqual((self.resume(True)["pr"], runtime.read_json(self.state)["record_recovery"]), (3, True))

    def bound(self, **more):
        path = self.repo / ".claude/notion-dev/runs/TEST-1.json"
        runtime.atomic_json(path, {"run": "TEST-1", "session": "invocation-1", "flow": "lean", "state": "stopped", "phase": "review",
                                   "runtime_state": str(self.state), "worktree": str(self.tree), "branch": self.branch, **more})

    def test_only_the_pull_request_of_this_run_is_bound(self):
        self.bound()
        self.pr(3, "TEST-1", MERGED, headRefName=self.branch, mergedAt="2020-01-01T00:00:00Z")
        self.assertFalse(self.resume(True)["passed"])
        mine, self.branch = self.branch, "ticket/TEST-1-other"
        self.pr(9, "TEST-1", MERGED, headRefName=self.branch)
        for merged in (True, False):
            found = self.resume(merged)
            self.assertFalse(found["passed"])
            self.assertIn(mine, found["reason"])
            self.assertIn(self.branch, found["reason"])

    def test_a_recording_run_can_be_resumed_again(self):
        """Its runtime may have begun after the merge: it was made only to record."""
        self.pr(3, "TEST-1", MERGED, headRefName=self.branch, mergedAt="2020-01-01T00:00:00Z")
        self.assertEqual(self.resume(True)["pr"], 3)
        self.assertEqual(self.resume(True)["pr"], 3)

    def recorded_elsewhere(self, **fields):
        other = Store(self.repo)
        other.me = {"machine": "other-machine", "checkout": "/x"}
        other.now = lambda: datetime(2026, 12, 1, tzinfo=timezone.utc)
        other.claim("TEST-1", "r9")
        self.board.change(**fields)
        claim = lambda: Store(self.repo).show("TEST-1")["ticket"]["claim"]
        at, before = claim()["at"], self.board.issue()
        self.pr(3, "TEST-1", MERGED, headRefName=self.branch, mergedAt="2099-01-01T00:00:00Z")
        found = self.resume(True)
        self.assertEqual((found["passed"], found["claimed_elsewhere"]), (False, True))
        self.assertFalse(claim()["mine"])
        self.assertEqual(self.resume(True, take_over=True)["pr"], 3)
        self.assertEqual((claim()["mine"], claim()["at"]), (True, at))      # so `route` still finds the merge after it
        self.assertEqual(self.board.issue(), before)                        # not opened again, no label

    def test_a_merged_one_held_elsewhere_is_taken_over_only_on_a_yes(self):
        self.recorded_elsewhere()

    def test_so_is_one_whose_ticket_is_closed(self):
        self.recorded_elsewhere(state="closed", reason="completed", labels=[])

    def test_github_away_stops_a_merged_resume(self):
        self.down, before = True, self.state.read_bytes()
        with self.assertRaises(ValueError):
            self.resume(True)
        self.assertEqual(self.state.read_bytes(), before)

    def test_an_open_one_takes_the_claim_nobody_has(self):
        self.ready()
        self.assertTrue(self.resume()["marker"])
        self.assertEqual(len(self.claims()), 1)

    def test_an_open_one_held_elsewhere_is_refused_until_it_is_taken_over(self):
        self.ready()
        other = Store(self.repo)
        other.me = {"machine": "other-machine", "checkout": "/x"}
        other.claim("TEST-1", "r9")
        owner = runtime.read_json(self.state)["host_session"]
        found = self.resume()
        self.assertEqual((found["passed"], found["claimed_elsewhere"]), (False, True))
        self.assertIn("/notion-dev:work TEST-1", found["reason"])
        self.assertEqual(runtime.read_json(self.state)["host_session"], owner)
        self.assertFalse((self.repo / ".claude/notion-dev/runs/TEST-1.json").exists())
        self.assertTrue(self.resume(take_over=True)["marker"])


if __name__ == "__main__":
    unittest.main()
