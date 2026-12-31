"""knowledge.py: an epic's goal read from GitHub (`epic-goal`), and a brief losing its plan (`brief-plan-out`)."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

import test_ticket_store as stores
import knowledge
import ticket_model as model

FIXTURES = stores.ROOT / "scripts/fixtures/knowledge/epic-goal"
CASES = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))      # results of 4.x, which read all from the brief
KNOWLEDGE = stores.ROOT / "plugins/notion-dev/scripts/knowledge.py"
CLOSED = {"state": "closed", "reason": "completed"}
BRIEF = CASES[0]["brief"]


def section(text, name):
    return text.split("## %s\n" % name, 1)[1].split("\n## ", 1)[0]


class Knowledge(stores.Base):
    def command(self, *argv):
        """(exit code, stdout, stderr), in this process so that the fake GitHub is quick."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["knowledge.py", *map(str, argv)]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            try:
                knowledge.main()
                code = 0
            except SystemExit as stop:
                code = stop.code or 0
        return code, out.getvalue(), err.getvalue()

    def brief(self, text, name="brief.md"):
        path = self.folder / name
        path.write_bytes(text.encode("utf-8"))
        return path

    def plan_out(self, path, *more):
        code, out, err = self.command("brief-plan-out", "--brief", path, *more)
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)


class EpicGoalTests(Knowledge):
    def epic(self, goal, children, key="SHOP-1", log="", **state):
        """The epic as issues. `children`: {"key", "title", "status_class"}, in order."""
        number = self.world.add_issue("[%s] Epic" % key, "## Goal\n\n" + goal, labels=["epic"], **state)
        for entry in filter(None, ("### " + part for part in log.split("### ")[1:])):
            self.world.add_comment(number, model.marker("epic-log", "e%d" % len(self.world.issue(number)["comments"]))
                                   + "\n" + entry)
        for child in children:
            more = CLOSED if child["status_class"] == "resolved" else {}
            labels = ["in progress"] if child["status_class"] == "in_progress" else []
            self.world.add_issue("[%s] %s" % (child["key"], child["title"]), "", parent=number, labels=labels, **more)
        return number

    def goal(self, *more, key="SHOP-1"):
        code, out, err = self.command("epic-goal", "--project", self.root, "--epic", key, *more)
        self.assertEqual((code, err), (0, ""), out)
        return json.loads(out)

    def moved(self, text):
        """The goal text of the epic's issue, as the move makes it from a brief."""
        plan = self.plan_out(self.brief(text), "--write")
        return plan["goal"] + ("\n\nDone when:\n" + "\n".join(plan["done_when"]) if plan["done_when"] else "")

    def test_equals_what_the_brief_gave(self):
        self.assertGreater(len(CASES), 10)
        for case in CASES:
            with self.subTest(case["name"]):
                self.fresh()
                closed = CLOSED if case["epic"]["status_class"] == "resolved" else {}
                self.epic(self.moved(case["brief"]), case["children"], case["epic"]["key"], case["log"], **closed)
                got = self.goal("--brief", self.folder / "brief.md", key=case["epic"]["key"])
                size = got.pop("brief")
                self.assertEqual(got, case["result"])
                self.assertEqual(size["bytes"], len((self.folder / "brief.md").read_bytes()))

    def test_goal_and_children_never_come_from_the_brief(self):
        self.epic("Sell more.\n\nDone when:\n- [SHOP-2] resolved", [{"key": "SHOP-2", "title": "Cart", "status_class": "open"}])
        path = self.brief(BRIEF)        # its own goal is met
        self.assertEqual([self.goal("--brief", path)[name] for name in ("goal", "recommendation")], ["open", "continue"])
        self.assertEqual(self.goal()["release"], {"present": False, "obligations": [], "commitments": [], "errors": [], "warnings": []})
        self.assertEqual(self.goal()["brief"]["lines"], 0)

    def test_a_dropped_ticket_never_meets_a_line_and_is_not_moved_elsewhere(self):
        number = self.epic("Sell.\n\nDone when:\n- [SHOP-2] resolved\n- [SHOP-3] verdict recorded",
                           [{"key": "SHOP-%d" % n, "title": "T", "status_class": "resolved"} for n in (2, 3, 4)])
        self.assertEqual(self.goal()["goal"], "met")
        for child, met in ((number + 1, "resolved"), (number + 2, "verdict recorded")):
            self.change(child, reason="not_planned")
            got = self.goal()
            self.assertEqual((got["goal"], got["recommendation"]), ("open", "continue"))
            self.assertEqual([(i["required"], i["status"], i["satisfied"]) for i in got["done_when"] if not i["satisfied"]],
                             [(met, "dropped", False)])
            self.change(child, reason="completed")
        self.change(number + 3, reason="not_planned")
        self.assertEqual((self.goal()["goal"], self.goal()["rehome"]), ("met", []))

    def test_two_issues_with_one_number_never_close_the_epic(self):
        for states in (("open", "resolved"), ("resolved", "open"), ("resolved", "resolved")):
            self.fresh()
            self.epic("Sell.\n\nDone when:\n- [SHOP-2] resolved",
                      [{"key": "SHOP-2", "title": "T%d" % n, "status_class": s} for n, s in enumerate(states)])
            got = self.goal()
            self.assertEqual((got["goal"], got["recommendation"], got["errors"]),
                             ("open", "continue", ["2 issues have the number SHOP-2."]), states)
            self.assertFalse(self.store().load()["epics"][0]["done_when"][0]["met"])

    def test_a_second_issue_outside_the_epic_with_a_listed_number(self):
        for key, state, want in (("SHOP-2", "open", "open"), ("SHOP-2", "closed", "open"), ("SHOP-3", "open", "met")):
            self.fresh()
            self.epic("Sell.\n\nDone when:\n- [SHOP-2] resolved",
                      [{"key": "SHOP-2", "title": "T", "status_class": "resolved"}, {"key": "SHOP-3", "title": "U", "status_class": "resolved"}])
            self.world.add_issue("[%s] Another one" % key, state=state)
            got, board = self.goal(), self.store().load()
            self.assertEqual((got["goal"], got["recommendation"] == "close"), (want, want == "met"), (key, state))
            self.assertIn("2 issues have the number %s." % key, got["errors"])
            self.assertEqual(board["epics"][0]["done_when"][0]["met"], want == "met")
            self.assertEqual(any(n["kind"] == "epic-complete" for n in board["nudges"]), want == "met", board["nudges"])

    def test_every_finished_stage_meets_a_line(self):
        number = self.epic("Sell.\n\nDone when:\n- [SHOP-2] resolved", [{"key": "SHOP-2", "title": "T", "status_class": "resolved"}])
        self.assertEqual(self.goal()["goal"], "met")                    # merged, not delivered
        with self.world.edit() as state:
            stores.fake_github.set_labels(state, state["issues"][str(number + 1)], ["delivered"])
        self.assertEqual(self.goal()["goal"], "met")
        self.configure(delivers=False)
        self.assertEqual(self.goal()["goal"], "met")

    def test_windows_and_thresholds(self):
        log = "".join("### [SHOP-%d] resolved\n**Follow-ups filed** — [SHOP-%d] t\n\n" % (n, n + 5) for n in (2, 3))
        self.epic("Sell.", [], log=log + "### [SHOP-2] resolved\n**Follow-ups filed** — [SHOP-7] t, [SHOP-9] t\n\n### [SHOP-4] resolved\n")
        self.assertEqual(self.goal("--threshold", "0.99")["followups"]["rate"], 1.0)        # SHOP-2's second entry adds one
        self.assertTrue(self.goal("--threshold", "0.99")["followups"]["rescope"])
        self.assertFalse(self.goal("--threshold", "1")["followups"]["rescope"])
        self.assertEqual(self.goal("--window", "1")["followups"]["resolutions"], 1)

    def test_the_exact_rate_counts_not_its_rounding(self):
        self.epic("Sell.", [], log="".join("### [SHOP-%d] resolved\n%s\n" % (n, more) for n, more in (
            (2, "**Follow-ups filed** — [SHOP-7] t"), (3, "**Follow-ups filed** — [SHOP-8] t"), (4, ""))))
        got = self.goal("--threshold", "0.6668")["followups"]
        self.assertEqual((got["rate"], got["rescope"]), (0.667, False))

    def test_the_brief_is_measured_against_its_share_of_a_retrieve(self):
        self.epic("Sell.", [])
        path = self.brief(BRIEF.replace("## Why\n", "## Why\n" + "x" * 6000 + "\n"))
        for more, want in (((), (False, 4000)), (("--retrieve-budget", "2000"), (True, 1000)),
                           (("--retrieve-budget", "2000", "--retrieve-share", "0.9"), (False, 1800))):
            size = self.goal("--brief", path, *more)["brief"]
            self.assertEqual((size["over_budget"], size.get("token_budget")), want, more)

    def test_only_epic_log_comments_count(self):
        number = self.epic("Sell.", [])
        self.world.add_comment(number, "### [SHOP-2] resolved\n**Follow-ups filed** — [SHOP-7] t\n")
        self.assertEqual(self.goal()["followups"]["resolutions"], 0)

    def test_sign_offs_budget_and_commits_come_from_the_brief(self):
        self.epic("Sell.", [{"key": "SHOP-2", "title": "T", "status_class": "resolved"}], log="### [SHOP-2] resolved\n")
        git = lambda *a: self.real_run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                                       check=True, capture_output=True)
        path = self.root / "knowledge/epic/SHOP-1-sell.md"
        path.parent.mkdir(parents=True)
        for n in range(2):
            path.write_text(BRIEF + "\n" * n, encoding="utf-8")
            git("add", "knowledge"); git("commit", "-qm", "docs(epic): SHOP-1 %d" % n)
        got = self.goal("--brief", path, "--budget", "20", "--repo", self.root)
        self.assertEqual((got["release"]["unreleased"], got["release"]["signoff_pending"], len(got["release"]["warnings"])), (2, 2, 1))
        self.assertTrue(got["brief"]["over_budget"])
        self.assertFalse(self.goal("--brief", path)["brief"]["over_budget"])
        self.assertTrue(self.goal("--brief", path, "--retrieve-budget", "100")["brief"]["over_budget"])
        self.assertEqual(got["bookkeeping"], {"brief_commits": 2, "resolutions": 1, "per_resolution": 2.0})

    def test_stops(self):
        self.epic("Sell.", [{"key": "SHOP-2", "title": "T", "status_class": "open"}])
        for argv, part in ((("--epic", "SHOP-2"), "SHOP-2 is not an epic"), (("--epic", "SHOP-9"), "There is no ticket SHOP-9"),
                           (("--epic", "SHOP-1", "--brief", self.folder / "none.md"), "none.md"),
                           (("--epic", "SHOP-1", "--repo", self.root), "--brief")):
            code, out, err = self.command("epic-goal", "--project", self.root, *argv)
            self.assertEqual((code, out), (2, ""), argv)
            self.assertIn(part, err)
        self.world.fail_next = 9
        code, out, err = self.command("epic-goal", "--project", self.root, "--epic", "SHOP-1")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("GitHub", err)


class PlanOutTests(Knowledge):
    def kept(self, text):
        path = self.brief(text)
        plan = self.plan_out(path, "--write")
        return plan, path.read_bytes().decode("utf-8")

    def test_the_plan_goes_and_the_rest_stays_as_it_is(self):
        text = next(c["brief"] for c in CASES if c["name"] == "wallet, basic")
        plan, left = self.kept(text)
        self.assertEqual(plan, {"goal": "Index every wallet once.", "done_when": []})
        want = [line for line in text.split("\n") if not line.startswith("Epic: ")]
        goal, after = want.index("## Goal"), want.index("## Where we stand")
        self.assertEqual(left, "\n".join(want[:goal] + want[after:want.index("## Next")]).rstrip("\n") + "\n")
        for gone in ("## Goal", "## Next", "Status:", "In progress:", "Blocked:"):
            self.assertIn(gone, text)
            self.assertNotIn(gone, left)
        for name in ("Why", "Where we stand", "Open threads"):
            self.assertEqual(section(left, name), section(text, name))
        self.assertEqual(section(self.kept(BRIEF)[1], "Release obligations").strip(), section(BRIEF, "Release obligations").strip())

    def test_the_list_comes_out_as_it_was_written(self):
        text = next(c["brief"] for c in CASES if c["name"].startswith("a wrapped line"))
        self.assertEqual(self.kept(text)[0], {
            "goal": "Close the reported failure and record a build-or-drop verdict.",
            "done_when": ["- [SHOP-2] resolved", "- [SHOP-3] resolved", "- [SHOP-4] verdict recorded — build", "  or drop", "",
                          "Nothing else is needed."]})

    def test_a_second_run_changes_nothing(self):
        for text in (BRIEF, BRIEF.replace("\n", "\r\n"), "\ufeff" + BRIEF, BRIEF.rstrip("\n"), "", "# Notes\n\n\n"):
            _, left = self.kept(text)
            path = self.brief(left)
            before = path.stat().st_mtime_ns
            self.assertEqual(self.plan_out(path, "--write"), {"goal": "", "done_when": []})
            self.assertEqual((path.read_bytes().decode("utf-8"), path.stat().st_mtime_ns), (left, before))
        self.assertEqual(left, "# Notes\n\n\n")      # without a plan not a byte changes

    def test_only_with_write(self):
        path = self.brief(BRIEF)
        self.assertEqual(self.plan_out(path)["done_when"][0], "- [SHOP-2] resolved")
        self.assertEqual(path.read_bytes().decode("utf-8"), BRIEF)

    def test_line_ends_stay(self):
        plan, left = self.kept(BRIEF.replace("\n", "\r\n"))
        self.assertEqual((plan, left.replace("\r\n", "\n")), self.kept(BRIEF))
        self.assertEqual(left.count("\n"), left.count("\r\n"))

    def test_a_heading_in_a_code_block_is_text(self):
        block = "```\n## Next\nEpic: x · Status: open\n## Goal\n```\n"
        _, left = self.kept(BRIEF.replace("## Decisions & constraints\n", "## Decisions & constraints\n" + block))
        self.assertIn("## Decisions & constraints\n" + block, left)
        self.assertEqual(left.count("## Next"), 1)

    def test_a_status_line_further_down_is_text(self):
        line = "Epic: the old one · Status: closed\n"
        _, left = self.kept(BRIEF.replace("## Why\n", "## Why\n" + line))
        self.assertIn("## Why\n" + line, left)

    def test_run_as_a_command(self):
        path = self.brief(BRIEF.replace("the reported", "the \u05e9\u05dc\u05d5\u05dd"))
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        done = self.real_run([sys.executable, str(KNOWLEDGE), "brief-plan-out", "--brief", str(path)], capture_output=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("\u05e9\u05dc\u05d5\u05dd", json.loads(done.stdout.decode("utf-8"))["goal"])
        missing = self.command("brief-plan-out", "--brief", self.folder / "none.md")
        self.assertEqual(missing[:2], (2, ""))


if __name__ == "__main__":
    unittest.main()
