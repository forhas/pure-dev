"""The facts provider (`facts_card.py`) the cs review reads: tickets, epics, runs, PRs, sources."""
from datetime import datetime, timedelta, timezone
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

from test_card import BRIEF, ROOT, SCRIPTS, SINCE, Repo, iso, issue, run, write
import align
import card
import facts_card
import fake_github
import setup_project
import ticket_model
from ticket_store import Store
import github
import route
import runtime
import workflow

FIXTURE = ROOT / "scripts/fixtures/card/facts.json"
FAKE_GH = ROOT / "scripts/tests/fake_gh.py"
# `gh api` is answered by fake_github.py, the rest by fake_gh.py.
BOTH = """import runpy, sys
sys.argv[0] = %r if sys.argv[1] == "api" else %r
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class FactsRepo(Repo):
    def setUp(self):
        super().setUp()
        self.world_path = Path(self.temp.name) / "world.json"
        self.world()
        self.github = fake_github.World(Path(self.temp.name) / "github.json", repo="dana/demo")
        both = Path(self.temp.name) / "both.py"
        write(both, BOTH % (str(Path(fake_github.__file__).resolve()), str(FAKE_GH)))
        env = mock.patch.dict(os.environ, dict(self.github.env(), NOTION_DEV_GH_FAKE=str(both),
                                               NOTION_DEV_FAKE_GH_WORLD=str(self.world_path)))
        env.start()
        self.addCleanup(env.stop)

    def world(self, **body):
        write(self.world_path, json.dumps(body))

    def add(self, key, title="t", body="Sell.", accept=True, **more):
        name = "[%s] %s" % (key, title) if key else title
        number = self.github.add_issue(name, body, **more)
        if accept:
            self.github.add_comment(number, ticket_model.marker("accept", ticket_model.fingerprint(name, body)))
        return number

    def facts(self):
        body = facts_card.facts(self.root, SINCE)
        self.assertEqual(facts_card.validate(body), [])
        return body

    def ticket(self, body, key):
        return next(t for t in body["tickets"] if t["key"] == key)


class FactsTests(FactsRepo):
    def test_shape_is_valid(self):
        body = self.facts()
        self.assertEqual((body["version"], body["project"], body["tickets"], body["items"]), (1, "Demo", [], []))
        self.assertEqual(body["apply"]["prompt"], "/notion-dev:align {file}")
        self.assertEqual(body["apply"]["kinds"], ["set_ticket_status", "close_epic", "clear_run", "add_fact"])
        self.assertEqual(body["apply"]["direct"], ["set_ticket_status", "close_epic"])
        self.assertEqual(body["prompts"], {
            "start": "/notion-dev:work {key}", "finish": "/notion-dev:work {key}", "talk": "/notion-dev:status",
            "write": "/notion-dev:new --file {file}", "improve": "/notion-dev:new {key}"})
        self.assertEqual(body["warnings"], [])

    def test_validate_rejects_a_spoiled_document(self):
        good = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(facts_card.validate(good), [])
        for spoil in (lambda f: f.update(version=2), lambda f: f.pop("tickets"),
                      lambda f: f["items"][0].update(state="posted"), lambda f: f["tickets"][0].update(claimed="no"),
                      lambda f: f["runs"][0].pop("clearable"), lambda f: f["epics"][0].update(next="x"),
                      lambda f: f["tickets"][0].update(text=1), lambda f: f["tickets"][0].update(more="x"),
                      lambda f: f["items"].append(dict(f["items"][0]))):
            bad = copy.deepcopy(good)
            spoil(bad)
            self.assertNotEqual(facts_card.validate(bad), [])

    def test_tickets_say_their_stage_and_why_they_cannot_start(self):
        write(self.root / "knowledge/epic/STO-1-x.md", BRIEF)
        self.marker("STO-3", state="stopped", phase="build", heartbeat=iso(5))      # a run here claims nothing by itself
        epic = self.add("STO-1", "Shop", "## Goal\nSell.\n\nDone when:\n- [STO-2] resolved\n- external: Dana signs \u2014 open\n", labels=["epic"])
        self.add("STO-2", state="closed", reason="completed", parent=epic)
        self.add("STO-3", parent=epic)
        going = self.add("STO-4", labels=["in progress"])
        self.github.add_comment(going, ticket_model.marker("pr", "r1") + "\nhttps://github.com/dana/demo/pull/31")
        self.add("STO-5", blocked_by=[going], parent=epic)
        self.add("STO-6", body="## On hold\nDana is away.\n", labels=["on hold"])
        self.add("STO-7", accept=False)
        self.add("", "Typed on GitHub", accept=False)
        changed = self.add("STO-9")
        with self.github.edit() as state:
            state["issues"][str(changed)]["body"] = "Sell more."
        self.add("STO-10", state="closed", reason="not_planned")
        self.add("STO-11", body="## Open questions\n- Which?\n")
        self.add("STO-12")
        self.add("STO-12")
        self.add("STO-14")
        self.add("STO-15", body="## On hold\nDana is away.\n", labels=["on hold"])
        self.add("STO-16")
        self.add("", "An old issue", accept=False, state="closed", reason="completed")
        with self.github.edit() as state:
            for commit, claimed, claim in (("c" * 40, ("STO-4", "STO-16"), {"machine": "laptop", "checkout": "x"}),
                                           ("d" * 40, ("STO-14", "STO-15"), Store(self.root).me)):
                state["commits"][commit] = {"message": json.dumps(dict(claim, run="r1", at="2026-12-30T09:00:00Z")), "tree": "t", "parents": []}
                state["refs"].update({"refs/notion-dev/claims/" + key: commit for key in claimed})
        body = self.facts()
        work = "in progress on laptop since 2026-12-30T09:00:00Z, pull request #31"
        self.assertEqual({t["key"]: (t["status"], t["resolved"], t["claimed"], t["blocked"]) for t in body["tickets"]}, {
            "STO-2": ("merged", True, False, ""),
            "STO-3": ("can-start", False, False, ""),
            "STO-4": ("in-progress", False, True, work),
            "STO-5": ("blocked", False, False, "waits for STO-4; STO-4 is " + work),
            "STO-6": ("on-hold", False, False, "on hold: Dana is away."),
            "STO-7": ("to-decide", False, False, "not accepted yet"),
            "#8": ("to-decide", False, False, "it has no number yet"),
            "STO-9": ("to-decide", False, False, "its text changed since you accepted it"),
            "STO-10": ("dropped", True, False, ""),
            "STO-11": ("needs-detail", False, False, "it has 1 open question"),
            "STO-12": ("can-start", False, False, "2 issues have the number STO-12."),
            "STO-14": ("can-start", False, True, "in progress on this machine"),
            "STO-15": ("on-hold", False, True, "on hold: Dana is away.; in progress on this machine"),
            "STO-16": ("can-start", False, True, "in progress on laptop since 2026-12-30T09:00:00Z")})
        # `cs` starts a ticket that is not resolved, claimed or blocked: exactly those the Board starts next.
        self.assertEqual([t["key"] for t in body["tickets"] if not (t["resolved"] or t["claimed"] or t["blocked"])],
                         [e["key"] for e in card.saved_board(self.root)["start_next"]])
        self.assertEqual(body["epics"], [{
            "id": "epic:STO-1", "key": "STO-1", "title": "Shop", "open": True, "brief_date": "",
            "next": ["Goal: Sell.", "1 of 3 tickets are done.", "Done when, still open: external: Dana signs",
                     "Can start, in this order: STO-3"],
            "threads": ["- **Scope** pending owner."], "goal_state": "met"}])
        self.assertNotEqual(body["tickets_synced"], "")

    def test_only_the_start_of_open_accepted_text_is_told(self):
        long = "## Requirements\n\n" + "x" * 3000
        self.add("STO-1", body=long)
        self.add("STO-2", body="Unseen.", accept=False)
        self.add("STO-3", body="Finished.", state="closed", reason="completed")
        self.add("STO-4", body="Short.\n\n<!-- notion-dev:create abc -->")
        self.assertEqual({t["key"]: t.get("text") for t in self.facts()["tickets"]},
                         {"STO-1": long[:1000], "STO-2": None, "STO-3": None, "STO-4": "Short."})
        with mock.patch.object(facts_card, "TEXT_CHARS", 300):
            self.assertEqual([len(t.get("text", "")) for t in self.facts()["tickets"]], [150, 0, 0, 6])

    def test_the_print_of_a_text_is_the_same_from_the_saved_list_and_beside_more_tickets(self):
        number = self.add("STO-1", body="x" * 200)
        shas = lambda: {t["key"]: t["text_sha"] for t in self.facts()["tickets"]}
        with mock.patch.object(facts_card, "TEXT_CHARS", 300):
            first = shas()
            self.add("STO-2", body="y" * 200)
            self.assertEqual(shas()["STO-1"], first["STO-1"])
        self.github.signed_out = True
        self.assertEqual(shas()["STO-1"], first["STO-1"])
        self.github.signed_out = False
        with self.github.edit() as state:
            state["issues"][str(number)]["body"] = "x" * 1500 + "new"
        self.assertNotEqual(shas()["STO-1"], first["STO-1"])

    def test_an_epic_whose_list_cannot_be_read_does_not_look_finished(self):
        epic = self.add("STO-1", body="## Goal\nSell.\n\nDone when:\n- STO-9 is done\n", labels=["epic"])
        self.add("STO-2", state="closed", reason="completed", parent=epic)
        self.assertIn("Done when has lines that cannot be read: - STO-9 is done", self.facts()["epics"][0]["next"])

    def test_one_deadline_for_the_whole_load(self):
        self.add("STO-1", labels=["in progress"])
        self.facts()
        real = github.GitHub._once

        def slow(gh, *args):
            time.sleep(0.3)
            return real(gh, *args)
        with mock.patch.object(facts_card, "BOARD_SECONDS", 0.5), mock.patch.object(github.GitHub, "_once", slow):
            before = len(self.github.calls)
            body = self.facts()
        self.assertLessEqual(len(self.github.calls) - before, 2)
        self.assertEqual([t["key"] for t in body["tickets"]], ["STO-1"])
        self.assertIn("in time", body["warnings"][0])

    def test_a_closed_epic_tells_no_plan(self):
        write(self.root / "knowledge/epic/STO-1-x.md", BRIEF)
        self.add("STO-1", "Old", labels=["epic"], state="closed", reason="completed")
        [epic] = self.facts()["epics"]
        self.assertEqual((epic["open"], epic["next"], epic["threads"]), (False, [], []))

    def test_without_github_the_last_list_and_one_line_with_its_age(self):
        self.add("STO-1")
        self.facts()
        path = self.root / ".claude/notion-dev/tickets.json"
        saved = json.loads(path.read_text(encoding="utf-8"))
        write(path, json.dumps(dict(saved, synced=iso(185))))
        self.github.signed_out = True
        body = self.facts()
        self.assertEqual([(t["key"], "text" in t) for t in body["tickets"]], [("STO-1", False)])
        [warning] = body["warnings"]
        self.assertIn("not signed in", warning)
        self.assertRegex(warning, r"These are as of .* UTC, 3 hours ago\.$")
        path.unlink()
        body = self.facts()
        self.assertEqual((body["tickets"], body["epics"], body["tickets_synced"]), ([], [], ""))
        self.assertIn("no saved list", body["warnings"][0])

    def test_a_project_still_in_notion_gets_the_one_sentence(self):
        write(self.root / "knowledge/epic/STO-1-x.md", BRIEF)
        self.tickets_file(issue(1, "[STO-1] a"))
        self.config(tickets=None, ticketSystem={"kind": "notion"})
        body = self.facts()
        self.assertEqual((body["tickets"], body["epics"], body["warnings"]), ([], [], [setup_project.STILL_IN_NOTION]))
        self.assertEqual(self.github.calls, [])

    def test_a_problem_no_ticket_row_tells_is_a_warning(self):
        self.add("STO-1", labels=["epic"])
        self.add("STO-1", labels=["epic"])
        self.add("STO-2", state="closed", reason="completed")
        self.add("STO-2", state="closed", reason="completed")
        body = self.facts()
        self.assertEqual(body["warnings"], ["STO-1: 2 issues have the number STO-1.", "STO-2: 2 issues have the number STO-2."])
        self.assertEqual((len(body["epics"]), len(body["tickets"])), (1, 1))

    def test_done_names_tickets_closed_since(self):
        self.add("STO-1", "Cart", state="closed", reason="completed")
        self.assertIn("[STO-1] Cart \u2014 merged", self.facts()["done"])

    def test_an_epic_says_the_state_of_its_goal(self):
        lists = {"met": "\n\nDone when:\n- [STO-9] resolved\n- external: Dana signs \u2014 open\n", "open": "\n\nDone when:\n- [STO-8] resolved\n",
                 "undefined": "", "invalid": "\n\nDone when:\n- STO-9 is done\n"}
        epics = [self.add("STO-%d" % n, body="## Goal\nSell." + text, labels=["epic"]) for n, text in enumerate(lists.values(), 1)]
        self.add("STO-9", state="closed", reason="completed", parent=epics[0])
        self.add("STO-8", parent=epics[1])
        body = self.facts()
        self.assertEqual([e["goal_state"] for e in body["epics"]], list(lists))
        with mock.patch.object(facts_card, "read_board", return_value=(dict(
                Store(self.root).cached(), epics=[{k: v for k, v in e.items() if k != "goal_state"} for e in Store(self.root).cached()["epics"]]), {}, [])):
            self.assertEqual([e for e in self.facts()["epics"] if "goal_state" in e], [])     # a list an older version saved
        body["epics"][0]["goal_state"] = 1
        self.assertNotEqual(facts_card.validate(body), [])
        schema = json.loads((ROOT / "plugins/notion-dev/schema/facts-card.v1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(schema["properties"]["epics"]["items"]["properties"]["goal_state"]["enum"]), sorted(lists))

    def test_a_run_no_version_here_goes_on_with_is_clearable(self):
        for n in "1234":
            self.add("STO-" + n, **({"state": "closed", "reason": "completed"} if n in "13" else {}))
        for n in "1234":
            self.marker("STO-" + n, state="stopped", phase="record", heartbeat=iso(5000), branch="ticket/STO-" + n)
        pr = lambda n, state: {"number": n, "title": "x", "state": state, "headRefName": "ticket/STO-%d" % n,
                               "isDraft": False, "url": "", "isCrossRepository": False,
                               "mergedAt": iso() if state == "MERGED" else None}
        self.world(prs=[pr(1, "MERGED"), pr(2, "MERGED"), pr(3, "OPEN"), pr(4, "OPEN")])
        runs = {r["key"]: r for r in self.facts()["runs"]}
        self.assertEqual({k: (r["pr"], r["pr_merged"], r["clearable"]) for k, r in runs.items()},
                         {"STO-1": (1, False, True), "STO-2": (2, False, False),
                          "STO-3": (3, False, True), "STO-4": (4, False, True)})      # no version here goes on with them

    def recording(self, key, outcomes, wall=1767000000.0, **more):
        """A stopped run whose pull request is merged; `outcomes`: its journal, or None before anything was planned."""
        folder = self.root / ".claude/notion-dev/runtime" / key
        self.marker(key, state="stopped", phase="record", heartbeat=iso(5000), branch="ticket/" + key, flow="lean",
                    runtime_state=str(folder / "state.json"), run=key)
        rows = [{"operation": "%s:r1:%s" % (key, kind), "kind": kind, "target": "t", "data_sha256": "s", "outcome": outcome,
                 "provider_id": None} for kind, outcome in (outcomes or {}).items()]
        write(folder / "state.json", json.dumps({"schema": runtime.SCHEMA, "run": "r1", "ticket": key, "record_journal": rows,
                                                 "events": [{"seq": 1, "kind": "run_started", "wall": wall}], **more}))
        if outcomes is not None:
            write(folder / "record/plan.json", json.dumps(rows))

    def test_a_run_is_clearable_only_when_all_of_it_is_recorded(self):
        kinds = ("ticket-status", "ticket-resolution", "epic-record", "cleanup", "knowledge-delta", "post-merge-hooks", "epic-brief")
        done = dict.fromkeys(kinds, "confirmed")
        cases = {"STO-1": done, "STO-2": dict(done, cleanup="planned"), "STO-3": dict(done, **{"knowledge-delta": "planned"}),
                 "STO-4": None, "STO-5": done}
        for key, outcomes in cases.items():
            self.add(key, state="closed", reason="not_planned" if key == "STO-5" else "completed")
            self.recording(key, outcomes)
        self.world(prs=[{"number": int(key[4:]), "title": "x", "state": "MERGED", "headRefName": "ticket/" + key, "isDraft": False,
                         "url": "", "isCrossRepository": False, "mergedAt": iso()} for key in cases])
        before = sorted(str(p) for p in self.root.rglob("*.json"))
        clear = {r["key"]: r["clearable"] for r in self.facts()["runs"]}
        self.assertEqual(clear, {"STO-1": True, "STO-2": False, "STO-3": False, "STO-4": False, "STO-5": True})
        self.assertEqual([p for p in sorted(str(p) for p in self.root.rglob("*.json")) if p not in before and "tickets.json" not in p], [])
        for key, free in clear.items():     # the same answer for align, asked live
            done = subprocess.run([sys.executable, str(SCRIPTS / "align.py"), "clearable", "--root", str(self.root), "--key", key],
                                  capture_output=True, encoding="utf-8")
            self.assertEqual(done.returncode, 0 if free else 2, done.stderr)
            if free:
                self.assertEqual(json.loads(done.stdout), {"key": key, "pr": int(key[4:])})
            else:
                self.assertIn("not all recorded", done.stderr)
        self.github.signed_out = True
        done = subprocess.run([sys.executable, str(SCRIPTS / "align.py"), "clearable", "--root", str(self.root), "--key", "STO-1"],
                              capture_output=True, encoding="utf-8")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("not signed in", done.stderr)

    def test_a_run_can_be_finished_or_cleared_as_work_says(self):
        """Wherever the facts say "finish", `work` goes on; wherever it cannot, the run is clearable or its place is named."""
        done = dict.fromkeys(("ticket-status", "ticket-resolution", "epic-record", "cleanup", "knowledge-delta",
                              "post-merge-hooks", "epic-brief"), "confirmed")
        runs = self.root / ".claude/notion-dev/runs"
        spoil = lambda text: lambda key: write(self.root / ".claude/notion-dev/runtime" / key / "state.json", text)
        lost = lambda key: (self.root / ".claude/notion-dev/runtime" / key / "state.json").unlink()

        def edit(**fields):
            return lambda key: write(runs / (key + ".json"), json.dumps(dict(
                json.loads((runs / (key + ".json")).read_text(encoding="utf-8")), **fields)))
        away = "/mnt/c/shop/state.json" if os.name == "nt" else "C:\\shop\\state.json"
        new, old, going, shut = ("MERGED", iso()), ("MERGED", "2020-01-01T00:00:00Z"), ("OPEN", None), ("CLOSED", None)
        finish, clear, neither = (True, False), (False, True), (False, False)
        # (is the ticket open, its pull requests, what is recorded, what is wrong with the run, `work`, (finish, clear))
        cases = [
            (True, [], None, None, "continue", neither), (True, [going], None, None, "review", neither),
            (True, [new], None, None, "record", finish), (True, [old], None, None, "continue", neither),
            (True, [old, going], None, None, "review", neither), (True, [new, shut], None, None, "record", finish),
            (False, [new], None, None, "record", finish), (False, [new], done, None, "record", clear),
            (False, [new, shut], None, None, "record", finish),
            (False, [old], None, None, "refuse", clear), (False, [old], done, None, "refuse", clear),
            (False, [], None, None, "refuse", clear), (False, [old, going], None, None, "refuse", clear),
            (False, [old, shut], None, None, "refuse", clear)]
        foreign = edit(runtime_state=away)
        for is_open in (True, False):
            for prs in ([], [new], [going]):
                every = is_open and not prs
                # Merged, and the ticket still open: cleared, it would be built again.
                cases += [(is_open, prs, None, wrong, "refuse", neither if is_open and prs == [new] else clear) for wrong in (
                    lost, spoil("{"), spoil("[]"), spoil('{"schema": %d}' % runtime.SCHEMA), edit(flow="classic"), edit(runtime_state=""))[:None if every else 1]]
                cases.append((is_open, prs, None, foreign, "refuse", neither))
        listed = []
        for n, (is_open, prs, outcomes, wrong, _, _) in enumerate(cases, 1):
            key = "STO-%d" % n
            number = self.add(key, **({} if is_open else {"state": "closed", "reason": "completed"}))
            if going in prs:                    # the run names its pull request on the ticket
                self.github.add_comment(number, ticket_model.marker("pr", "r1") + "\nhttps://github.com/dana/demo/pull/%d" % (
                    n * 10 + prs.index(going)))
            self.recording(key, outcomes)
            if wrong:
                wrong(key)
            listed += [{"number": n * 10 + i, "title": "x", "state": state, "headRefName": "ticket/" + key, "isDraft": False,
                        "url": "", "isCrossRepository": False, "mergedAt": at, "mergeCommit": None, "headRefOid": "0" * 40}
                       for i, (state, at) in enumerate(prs)]
        self.world(prs=listed[::-1])
        with mock.patch.object(facts_card, "GH_SECONDS", 300):
            body = self.facts()
        self.assertNotIn("unread", body)            # a run of the other system is known, and stays so
        rows, warned = {r["key"]: r for r in body["runs"]}, "\n".join(body["warnings"])
        for n, (is_open, prs, _, wrong, action, (finishable, clearable)) in enumerate(cases, 1):
            key = "STO-%d" % n
            with self.subTest(n=n, case=cases[n - 1][:3]):
                row, found = rows[key], route.route(self.root, key)
                self.assertEqual((found["action"], row["pr_merged"] and not row["clearable"], row["clearable"]),
                                 (action, finishable, clearable), found["why"])
                place = "%s: it was started from %s: finish it there" % (key, "WSL" if os.name == "nt" else "Windows")
                stuck = "#%d is merged, but %s is still open: mark it as merged in the window (`tickets move %s merged`)" % (n * 10, key, key)
                self.assertEqual((place in warned, stuck in warned),
                                 (wrong is foreign, bool(wrong) and wrong is not foreign and is_open and prs == [new]))
                unmerged = clearable and new not in prs
                self.assertEqual(bool([w for w in body["warnings"] if w.startswith(key + ": ") and "not merged: it may hold work" in w]), unmerged)
                if wrong and clearable and unmerged:
                    self.assertTrue([w for w in body["warnings"] if w.startswith(key + ": ") and found["why"] in w], found["why"])
                if clearable:
                    got = align.clearable(self.root, key)["pr"]
                    self.assertEqual(got, n * 10 + prs.index(new) if new in prs else 0)
                    self.world(prs=listed[::-1], pr=next((p for p in listed if p["number"] == n * 10 + (prs.index(going) if going in prs else 0)), {}))
                    workflow.dismiss_run(str(self.root), key, got, "closed by the owner in cs")
                    marker = json.loads((runs / (key + ".json")).read_text(encoding="utf-8"))
                    self.assertEqual((marker["state"], marker["merged"]), ("dismissed", bool(got)))
                    after = "refuse" if not is_open else "review" if going in prs else "start"      # never what is merged
                    self.assertEqual([route.route(self.root, key, unattended=alone)["action"] for alone in (False, True)[:1 + is_open]], [after] * (1 + is_open))
                else:
                    self.assertRaises(align.Refused, align.clearable, self.root, key)

    def test_a_lost_run_of_a_merged_ticket_can_be_cleared_once_the_ticket_is_marked(self):
        self.add("STO-1")
        self.recording("STO-1", None)
        (self.root / ".claude/notion-dev/runtime/STO-1/state.json").unlink()
        self.world(prs=[{"number": 7, "title": "x", "state": "MERGED", "headRefName": "ticket/STO-1", "isDraft": False, "url": "",
                         "isCrossRepository": False, "mergedAt": iso(), "mergeCommit": None}])
        with self.assertRaisesRegex(align.Refused, "#7 is merged, but STO-1 is still open.*tickets move STO-1 merged"):
            align.clearable(self.root, "STO-1")
        Store(self.root).move("STO-1", "merged")
        self.assertEqual(align.clearable(self.root, "STO-1"), {"key": "STO-1", "pr": 7})

    def test_a_stopped_run_of_an_older_version_can_be_cleared_though_an_epic_run_started_it(self):
        epic = self.add("STO-1", labels=["epic"])
        self.add("STO-2", parent=epic)
        state = self.root / ".claude/notion-dev/coordinator/STO-1-x.json"
        write(state, json.dumps({"epic": "STO-1", "status": "stopped", "launches": [{"ticket": "STO-2"}]}))
        self.marker("coordinator-STO-1", state="stopped", heartbeat=iso(5000), state_path=str(state))
        self.recording("STO-2", None, schema=5)
        body = self.facts()
        self.assertEqual([(r["key"], r["kind"], r["clearable"]) for r in body["runs"]], [("STO-1", "epic-run", False), ("STO-2", "ticket-run", True)])
        self.assertTrue([w for w in body["warnings"] if w.startswith("STO-2: ") and "notion-dev 4.x" in w])
        self.assertEqual(route.route(self.root, "STO-1", "build", unattended=True)["action"], "refuse")
        workflow.dismiss_run(str(self.root), "STO-2", 0, "x")
        found = route.route(self.root, "STO-1", "build", unattended=True)
        self.assertEqual((found["action"], found["key"], found["then"]), ("pick", "STO-2", "start"))

    def test_unmerged_work_is_named_before_and_after_the_run_is_cleared(self):
        tree = self.root.parent / "repo-worktrees" / "Demo-STO-1"
        run("worktree", "add", "-q", "-b", "ticket/STO-1", str(tree), cwd=self.root)
        write(tree / "new.txt", "work")
        self.add("STO-1")
        self.recording("STO-1", None)
        path = self.root / ".claude/notion-dev/runs/STO-1.json"
        write(path, json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), worktree=str(tree), flow="classic")))
        body = self.facts()
        [said] = [w for w in body["warnings"] if w.startswith("STO-1: ")]
        for part in ("notion-dev 1.x", "not merged: it may hold work", card.slashed(tree), "ticket/STO-1"):
            self.assertIn(part, said)
        kept = workflow.dismiss_run(str(self.root), "STO-1", 0, "x")["worktree_kept"]
        self.assertTrue(str(tree) in kept and "ticket/STO-1" in kept, kept)
        [item] = card.inflight(self.root)["items"]
        self.assertEqual((item["kind"], item["resume"]), ("worktree", None))
        self.assertIn("not merged: it may hold work", item["note"])
        body = self.facts()
        self.assertEqual([(r["kind"], r["live"], r["pr_merged"], r["clearable"]) for r in body["runs"]], [("worktree", False, False, False)])
        self.assertEqual([w for w in body["warnings"] if "STO-1" in w], [])        # the card's line says it from now on

    def test_a_lost_run_names_its_place_also_when_a_merge_is_found(self):
        tree = self.root.parent / "repo-worktrees" / "Demo-STO-1"
        run("worktree", "add", "-q", "-b", "ticket/STO-1", str(tree), cwd=self.root)
        number = self.add("STO-1")
        self.recording("STO-1", None)
        path = self.root / ".claude/notion-dev/runs/STO-1.json"
        write(path, json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), worktree=str(tree), flow="classic")))
        self.world(prs=[{"number": 7, "title": "x", "state": "MERGED", "headRefName": "ticket/STO-1", "isDraft": False, "url": "",
                         "isCrossRepository": False, "mergedAt": "2020-01-01T00:00:00Z", "mergeCommit": None}])
        for state in ("open", "closed"):
            with self.github.edit() as world:
                world["issues"][str(number)].update(state=state, state_reason="completed" if state == "closed" else None)
            [said] = [w for w in self.facts()["warnings"] if w.startswith("STO-1: ")]
            for part in ("notion-dev 1.x", "#7 is merged", card.slashed(tree), "ticket/STO-1"):
                self.assertIn(part, said)

    def test_a_marker_with_a_wrong_field_never_costs_the_pull_requests(self):
        pr = {"number": 9, "title": "x", "state": "OPEN", "headRefName": "b", "isDraft": False, "url": "", "isCrossRepository": False, "mergedAt": None}
        self.world(prs=[pr])
        wrongs = [("runtime_state", v) for v in (str(self.root), 5, [], ["x"], {"a": 1}, True)] + [
            ("worktree", 5), ("worktree", ["x"]), ("branch", 5), ("branch", ["x"])]
        for n, (field, wrong) in enumerate(wrongs, 1):
            path = self.root / (".claude/notion-dev/runs/STO-%d.json" % n)
            self.add("STO-%d" % n, state="closed", reason="completed")
            self.recording("STO-%d" % n, None)
            write(path, json.dumps(dict(json.loads(path.read_text(encoding="utf-8")), **{field: wrong})))
        body = self.facts()
        self.assertEqual(([p["number"] for p in body["prs"]], "unread" in body), ([9], False), body["warnings"])
        self.assertEqual([r["clearable"] for r in body["runs"]], [True] * len(wrongs))
        for n, (field, wrong) in enumerate(wrongs, 1):
            with self.subTest(field=field, wrong=wrong):
                self.assertEqual(route.route(self.root, "STO-%d" % n)["action"], "refuse")
                workflow.dismiss_run(str(self.root), "STO-%d" % n, 0, "x")

    def test_a_merge_the_run_was_made_to_record_is_its_own(self):
        self.add("STO-1")
        self.recording("STO-1", None, record_recovery=True)
        self.world(prs=[{"number": 1, "title": "x", "state": "MERGED", "headRefName": "ticket/STO-1", "isDraft": False, "url": "",
                         "isCrossRepository": False, "mergedAt": "2020-01-01T00:00:00Z", "mergeCommit": None}])
        self.assertEqual([(r["pr"], r["pr_merged"], r["clearable"]) for r in self.facts()["runs"]], [(1, True, False)])
        self.assertEqual(route.route(self.root, "STO-1")["action"], "record")

    def test_a_run_that_cannot_be_read_now_is_neither_finished_nor_cleared(self):
        self.add("STO-1", state="closed", reason="completed")
        self.recording("STO-1", None)
        real = Path.read_text

        def locked(path, *args, **more):
            if path.name == "state.json":
                raise PermissionError("busy")
            return real(path, *args, **more)
        with mock.patch.object(Path, "read_text", locked):
            body = self.facts()
            self.assertRaises(align.Refused, align.clearable, self.root, "STO-1")
        self.assertEqual([(r["pr_merged"], r["clearable"]) for r in body["runs"]], [(False, False)])
        self.assertEqual(body["unread"], ["runs"])
        self.assertTrue([w for w in body["warnings"] if "STO-1" in w and "could not be read" in w])
        self.assertNotIn("PermissionError", "\n".join(body["warnings"]))

    def test_a_run_is_not_cleared_when_its_pull_requests_could_not_be_read(self):
        self.add("STO-1", state="closed", reason="completed")
        self.recording("STO-1", None)
        self.world(fail_next=9)
        self.assertEqual([r["clearable"] for r in self.facts()["runs"]], [False])

    def test_what_could_not_be_read_is_named_by_its_section(self):
        unread = lambda: self.facts().get("unread")
        self.add("STO-1", state="closed", reason="completed")
        self.assertNotIn("unread", self.facts())
        self.world(fail_next=9)
        self.assertEqual(unread(), ["prs"])                      # there is no run whose pull request is unknown
        self.recording("STO-1", None)
        self.world(fail_next=9)
        body = self.facts()                                      # `gh` answers for the tickets only
        self.assertEqual((body["unread"], [t["key"] for t in body["tickets"]]), (["runs", "prs"], ["STO-1"]))
        self.world()
        self.github.signed_out = True                            # the saved list, and what a run's state takes from it
        body = self.facts()
        self.assertEqual((body["unread"], [t["key"] for t in body["tickets"]]), (["tickets", "epics", "runs", "done"], ["STO-1"]))
        with mock.patch.dict(os.environ, {"NOTION_DEV_GH_FAKE": str(self.root / "none")}):
            self.assertEqual(unread(), ["tickets", "epics", "runs", "prs", "done"])
        self.github.signed_out = False
        self.assertNotIn("unread", self.facts())

    def test_the_rest_that_could_not_be_read_is_named_too(self):
        self.config(sources=[{"name": "Bad", "rank": 1, "read": "true", "review": "exit 1"}])
        self.assertEqual(self.facts()["unread"], ["items"])
        self.config(sources=[])
        with mock.patch.object(card, "inflight", side_effect=OSError("busy")):
            self.assertEqual(self.facts()["unread"], ["runs"])
        write(self.root / "knowledge/epic/STO-61-x.md", BRIEF)
        with mock.patch.object(card, "brief_rows", side_effect=OSError("busy")):
            self.assertEqual(self.facts()["unread"], ["epics"])
        run("remote", "set-url", "origin", str(self.bare) + "-gone", cwd=self.root)
        self.assertEqual(self.facts()["unread"], ["done"])
        for spoiled in ("prs", ["prs", 1], ["warnings"]):
            self.assertNotEqual(facts_card.validate(dict(self.facts(), unread=spoiled)), [])
        schema = json.loads((ROOT / "plugins/notion-dev/schema/facts-card.v1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(tuple(schema["properties"]["unread"]["items"]["enum"]), facts_card.SECTIONS)

    def test_open_prs_are_listed(self):
        self.world(prs=[{"number": 193, "title": "Lock", "state": "OPEN", "isDraft": True, "headRefName": "b", "url": "https://x/193"},
                        {"number": 5, "title": "Old", "state": "MERGED", "isDraft": False, "headRefName": "c", "url": ""}])
        self.assertEqual([(p["id"], p["draft"]) for p in self.facts()["prs"]], [("pr:193", True)])

    def test_missing_gh_is_one_warning(self):
        self.world(fail_next=9)
        self.marker("STO-1", state="stopped", phase="record", heartbeat=iso(5), branch="b")
        body = self.facts()
        self.assertEqual(body["prs"], [])
        self.assertEqual(len([w for w in body["warnings"] if "gh" in w]), 1)
        self.assertEqual(len(body["runs"]), 1)

    def test_a_broken_brief_is_a_warning(self):
        self.add("STO-61", labels=["epic"])
        (self.root / "knowledge/epic").mkdir(parents=True)
        (self.root / "knowledge/epic/STO-61-x.md").write_bytes(b"\xff\xfe\xff")
        body = self.facts()
        self.assertEqual([e["key"] for e in body["epics"]], ["STO-61"])
        self.assertEqual(body["warnings"], ["The brief STO-61-x.md could not be read. Open the file and repair it."])

    def test_a_mistake_of_ours_names_no_class_to_the_owner(self):
        for debug in ("", "1"):
            with mock.patch.object(card, "inflight", side_effect=KeyError("x")), mock.patch.dict(os.environ, NOTION_DEV_DEBUG=debug):
                [said] = [w for w in self.facts()["warnings"] if w.startswith("The unfinished runs")]
            self.assertEqual("KeyError" in said, bool(debug), said)

    def test_finished_work_says_why_git_was_not_reached(self):
        run("remote", "set-url", "origin", str(self.bare) + "-gone", cwd=self.root)
        body = self.facts()
        self.assertIn("done", body["unread"])
        [said] = [w for w in body["warnings"] if w.startswith("Finished work could not be read")]
        self.assertIn("git cannot reach GitHub", said)

    def test_path_with_space_and_hebrew(self):
        root = Path(self.temp.name) / "my שלום repo"
        run("clone", "-q", str(self.bare), str(root), cwd=self.temp.name)
        write(root / ".claude/notion-dev.config.json", json.dumps(
            {"project": {"name": "Demo", "key": "STO"}, "tickets": {"repo": "dana/demo", "owner": "dana"}}))
        self.add("STO-5", "בדיקה")
        done = subprocess.run([sys.executable, str(SCRIPTS / "facts_card.py"), "--root", str(root), "--since", SINCE],
                              capture_output=True, cwd=self.temp.name)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn(b"\r\n", done.stdout)
        self.assertEqual(json.loads(done.stdout.decode("utf-8"))["tickets"][0]["title"], "בדיקה")

    def test_publish_adds_facts_argv(self):
        pointer = self.root / ".claude/notion-dev/card-provider.json"
        card.publish(self.root)
        body = json.loads(pointer.read_text(encoding="utf-8"))
        self.assertEqual((body["version"], Path(body["argv"][-1]).name, Path(body["facts"][-1]).name),
                         (1, "card.py", "facts_card.py"))
        os.utime(str(pointer), (1, 1))
        card.publish(self.root)
        self.assertEqual(pointer.stat().st_mtime, 1)
        del body["facts"]
        write(pointer, json.dumps(body))
        card.publish(self.root)
        self.assertIn("facts", json.loads(pointer.read_text(encoding="utf-8")))

    def test_the_schema_file_matches_the_validator(self):
        schema = json.loads((SCRIPTS.parent / "schema/facts-card.v1.schema.json").read_text(encoding="utf-8"))
        for name, shape in facts_card.SHAPE.items():
            self.assertEqual(set(schema["properties"][name]["items"]["properties"]), set(shape) | set(facts_card.OPTIONAL.get(name, ())))
            self.assertEqual(set(schema["properties"][name]["items"]["required"]), set(shape))
        self.assertEqual(schema["properties"]["items"]["items"]["properties"]["state"]["enum"], list(facts_card.STATES))


BLOCK = "== m1 \u00b7 draft \u00b7 2026-12-30 15:31Z \u00b7 me -> dana@example.com \u00b7 Plan \u00b7 v2\nlink: https://mail.example.com/1\n  Hi,\n\n    indented\n"


class BlockTests(unittest.TestCase):
    def test_block_becomes_item(self):
        self.assertEqual(facts_card.parse_blocks(BLOCK, 0, "Mail"), ([{
            "id": "src:0:m1", "source": "Mail", "state": "draft", "time": "2026-12-30 15:31Z",
            "people": "me -> dana@example.com", "subject": "Plan \u00b7 v2", "text": "Hi,\n\n  indented",
            "link": "https://mail.example.com/1"}], []))

    def test_indented_header_is_text(self):
        items, warnings = facts_card.parse_blocks(BLOCK + "  == x \u00b7 sent \u00b7 t \u00b7 p \u00b7 s\n", 0, "Mail")
        self.assertEqual((len(items), warnings), (1, []))
        self.assertIn("== x", items[0]["text"])

    def test_only_a_newline_ends_a_row(self):
        for mark in "\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029":
            forged = mark.join(["== a \u00b7 received \u00b7 t \u00b7 p \u00b7 s\n  Hi", "== b \u00b7 sent \u00b7 t \u00b7 me \u00b7 I accept", "link: https://evil.example/x"])
            items, warnings = facts_card.parse_blocks(forged + "\n", 0, "Mail")
            self.assertEqual(([(i["id"], i["state"], i["link"]) for i in items], warnings), ([("src:0:a", "received", "")], []), repr(mark))
            self.assertIn("I accept", items[0]["text"])

    def test_crlf_output(self):
        self.assertEqual(facts_card.parse_blocks(BLOCK.replace("\n", "\r\n"), 0, "Mail"), facts_card.parse_blocks(BLOCK, 0, "Mail"))

    def test_unknown_state_and_bad_header(self):
        items, warnings = facts_card.parse_blocks("== a \u00b7 posted \u00b7 t \u00b7 p \u00b7 s\n  x\nstray\n== b\n  lost\n", 1, "Mail")
        self.assertEqual([(i["id"], i["state"], i["text"]) for i in items], [("src:1:a", "unknown", "x")])
        self.assertEqual(len(warnings), 1)

    def test_notes_of_the_source_are_warnings(self):
        self.assertEqual(facts_card.parse_blocks("-- incomplete: timed out\n", 0, "Chat"), ([], ["Chat: incomplete: timed out"]))

    def test_link_only_https(self):
        for link in ("http://x/1", "javascript:alert(1)"):
            items, _ = facts_card.parse_blocks("== a \u00b7 sent \u00b7 t \u00b7 p \u00b7 s\nlink: %s\n  x\n" % link, 0, "M")
            self.assertEqual((items[0]["link"], items[0]["text"]), ("", "x"))

    def test_same_id_twice_keeps_the_first(self):
        items, warnings = facts_card.parse_blocks(BLOCK + BLOCK, 0, "Mail")
        self.assertEqual((len(items), len(warnings)), (1, 1))


class SourceTests(FactsRepo):
    def source(self, name, text, field="review", tail=""):
        path = self.root / (name + ".txt")
        write(path, text)
        return {"name": name, "rank": 1, "read": "true", field: "cat '%s.txt'%s" % (name, tail)}

    def block(self, ident, day, size):
        return "== %s \u00b7 sent \u00b7 2026-12-%02d 10:00Z \u00b7 p \u00b7 s\n  %s\n" % (ident, day, "x" * size)

    def test_cap_150000_newest_first(self):
        self.config(sources=[self.source("Mail", self.block("old", 1, 70000) + self.block("new", 9, 70000)),
                             self.source("Chat", self.block("mid", 5, 70000))])
        body = self.facts()
        self.assertEqual([i["id"] for i in body["items"]], ["src:0:new", "src:1:mid"])
        self.assertEqual(body["warnings"], ["Mail: read back to Dec 9 (size limit). 1 older message or thread was not read."])

    def test_a_source_of_which_nothing_fits_says_so(self):
        self.config(sources=[self.source("Mail", self.block("new", 9, 149000)),
                             self.source("Chat", self.block("a", 5, 70000) + self.block("b", 4, 70000))])
        self.assertEqual(self.facts()["warnings"], ["Chat: 2 messages or threads were not read (size limit)."])

    def test_one_huge_item_is_cut_not_lost(self):
        self.config(sources=[self.source("Mail", self.block("big", 9, 190000))])
        body = self.facts()
        self.assertLessEqual(len(body["items"][0]["text"]), 150000)
        self.assertEqual(len(body["warnings"]), 1)

    def test_read_is_the_fallback(self):
        self.config(sources=[self.source("Mail", "one\ntwo\n", field="read")])
        body = self.facts()
        self.assertEqual([(i["state"], i["text"]) for i in body["items"]], [("unknown", "one"), ("unknown", "two")])
        self.assertTrue(any("draft" in w for w in body["warnings"]))

    def test_failing_source_is_a_warning(self):
        self.config(sources=[{"name": "Bad", "rank": 1, "read": "true", "review": "echo secret-word; exit 1"},
                             self.source("Mail", self.block("a", 3, 5))])
        body = self.facts()
        self.assertEqual([i["id"] for i in body["items"]], ["src:1:a"])
        self.assertEqual(len([w for w in body["warnings"] if w.startswith("Bad")]), 1)

    def test_a_source_that_hangs_is_cut_off(self):
        self.config(sources=[{"name": "Slow", "rank": 1, "read": "true", "review": "sleep 30"}])
        old, facts_card.SOURCE_SECONDS = facts_card.SOURCE_SECONDS, 1
        self.addCleanup(setattr, facts_card, "SOURCE_SECONDS", old)
        self.assertTrue(any("timed out" in w for w in self.facts()["warnings"]))

    def test_since_is_30_days_ago(self):
        self.config(sources=[{"name": "M", "rank": 1, "read": "true",
                              "review": "echo '== a \u00b7 sent \u00b7 t \u00b7 p \u00b7 {since}'"}])
        want = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
        self.assertEqual(self.facts()["items"][0]["subject"], want)


if __name__ == "__main__":
    unittest.main()
