"""github.py against fake_github: the transport, and the GitHub behaviour the fake stands for."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
sys.path.insert(0, str(ROOT / "scripts/tests"))
import fake_github  # noqa: E402
import github  # noqa: E402

TEXT = '-n "quoted" `tick` $(rm x) שלום\nsecond line'


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.world = fake_github.World(Path(folder.name) / "world.json")
        env = mock.patch.dict(os.environ, self.world.env())
        env.start()
        self.addCleanup(env.stop)
        sleep = mock.patch.object(github.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        self.gh = github.GitHub("dana/shop", folder.name)

    def post(self, path, body):
        return self.gh.rest("POST", path, body)

    def issue(self, title="[SHOP-1] Cart", **more):
        return self.post("issues", dict(more, title=title))

    def rejected(self, status, method, path, body=None):
        with self.assertRaises(github.Rejected) as caught:
            self.gh.rest(method, path, body)
        self.assertEqual(status, caught.exception.status, caught.exception.message)
        return caught.exception.message


class TransportTest(Base):
    def test_body_goes_through_stdin(self):
        made = self.issue(body=TEXT)
        self.assertEqual(TEXT, self.gh.rest("GET", "issues/%d" % made["number"])["body"])
        for argv in self.world.calls:
            self.assertEqual(["--input", "-"], argv[-2:])
            self.assertFalse([part for part in argv if "שלום" in part or "quoted" in part])

    def test_no_call_starts_after_the_deadline(self):
        self.gh.deadline = github.time.monotonic() - 1
        with self.assertRaisesRegex(github.Unavailable, "in time"):
            self.gh.viewer()
        self.assertEqual([], self.world.calls)

    def test_reads_are_retried(self):
        self.world.fail_next = 2
        self.assertEqual("dana", self.gh.viewer())
        self.assertEqual(3, len(self.world.calls))
        # `subprocess` waits for a slow child with the same `time.sleep`, in thousandths of a second.
        self.assertEqual([1, 3], [call.args[0] for call in self.sleep.call_args_list if call.args[0] >= 1])

    def test_reads_give_up(self):
        self.world.fail_next = 3
        with self.assertRaisesRegex(github.Unavailable, "network"):
            self.gh.graphql("query Viewer { viewer { login } }", {})
        self.assertEqual(3, len(self.world.calls))

    def test_a_server_error_is_retried(self):
        self.world.refuse(502, "Bad Gateway")
        self.assertEqual("private", self.gh.visibility())
        self.assertEqual(2, len(self.world.calls))

    def test_a_change_is_never_repeated_blindly(self):
        self.world.lose_reply = 1
        with self.assertRaises(github.Unavailable):
            self.issue()
        self.assertEqual(1, len(self.world.calls))
        self.assertEqual(["POST"], [write[0] for write in self.world.writes])
        self.assertEqual(1, len(self.gh.rest("GET", "issues")))

    def test_a_refused_change_changes_nothing(self):
        self.world.fail_next = 1
        with self.assertRaises(github.Unavailable):
            self.issue()
        self.assertEqual((1, []), (len(self.world.calls), self.gh.rest("GET", "issues")))

    def test_messages(self):
        with mock.patch.dict(os.environ, {"NOTION_DEV_GH_FAKE": ""}), mock.patch("shutil.which", return_value=None):
            with self.assertRaisesRegex(github.Unavailable, r"https://cli\.github\.com"):
                self.gh.viewer()
        self.world.signed_out = True
        with self.assertRaisesRegex(github.Unavailable, "gh auth login"):
            self.gh.viewer()
        self.world.signed_out = False
        self.world.refuse(401, "Bad credentials")
        with self.assertRaisesRegex(github.Unavailable, "gh auth login"):
            self.gh.viewer()
        reset = 1900000000
        self.world.refuse(403, "API rate limit exceeded for user ID 1.",
                          {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)})
        before = len(self.world.calls)
        with self.assertRaises(github.Unavailable) as caught:
            self.gh.viewer()
        self.assertEqual(datetime.fromtimestamp(reset, timezone.utc), caught.exception.until)
        self.assertIn(caught.exception.until.astimezone().strftime("%Y-%m-%d %H:%M"), str(caught.exception))
        self.assertEqual(before + 1, len(self.world.calls))

    def test_secondary_and_graphql_limits(self):
        self.world.refuse(403, "You have exceeded a secondary rate limit.", {"retry-after": "120"})
        with self.assertRaises(github.Unavailable) as caught:
            self.issue()
        self.assertGreater((caught.exception.until - datetime.now(timezone.utc)).total_seconds(), 100)
        self.world.refuse(200, "API rate limit exceeded",
                          {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1900000000"}, kind="RATE_LIMITED")
        with self.assertRaises(github.Unavailable) as caught:
            self.gh.graphql("query Viewer { viewer { login } }", {})
        self.assertEqual(datetime.fromtimestamp(1900000000, timezone.utc), caught.exception.until)

    def test_a_limit_with_requests_left_waits_a_minute(self):
        self.world.refuse(403, "You have exceeded a secondary rate limit.",
                          {"x-ratelimit-remaining": "4000", "x-ratelimit-reset": "1900000000"})
        with self.assertRaises(github.Unavailable) as caught:
            self.gh.viewer()
        self.assertLess(abs((caught.exception.until - datetime.now(timezone.utc)).total_seconds() - 60), 30)

    def test_a_mutation_and_a_server_error_on_a_change_are_not_repeated(self):
        self.world.fail_next = 3
        with self.assertRaises(github.Unavailable):
            self.gh.graphql("mutation Close { x }", {})
        self.assertEqual(1, len(self.world.calls))
        self.world.fail_next = 0
        self.world.refuse(502, "Bad Gateway")
        with self.assertRaisesRegex(github.Unavailable, "502"):
            self.issue()
        self.assertEqual(2, len(self.world.calls))

    def test_timeout(self):
        late = mock.patch.object(github.subprocess, "run", side_effect=subprocess.TimeoutExpired("gh", 60))
        with late as run:
            with self.assertRaisesRegex(github.Unavailable, "in time"):
                self.gh.viewer()
            self.assertEqual(3, run.call_count)
            with self.assertRaisesRegex(github.Unavailable, "in time"):
                self.issue()
            self.assertEqual(4, run.call_count)

    def test_an_empty_graphql_reply(self):
        empty = subprocess.CompletedProcess([], 0, "HTTP/2.0 200 OK\n\n", "")
        with mock.patch.object(github.subprocess, "run", return_value=empty):
            with self.assertRaises(github.Unavailable):
                self.gh.graphql("query Viewer { viewer { login } }", {})

    def test_a_plain_refusal(self):
        self.assertEqual("Not Found", self.rejected(404, "GET", "issues/9"))
        self.world.refuse(403, "Resource not accessible")
        self.rejected(403, "GET", "issues")

    def test_lists_are_read_to_the_end(self):
        for index in range(205):
            self.world.add_issue("[SHOP-%d] x" % index)
        self.assertEqual(205, len(self.gh.rest("GET", "issues?state=all")))
        self.assertEqual(3, len(self.world.calls))


class FakeTest(Base):
    def test_concurrent_changes_are_all_kept(self):
        with ThreadPoolExecutor(12) as pool:
            made = list(pool.map(lambda i: self.issue("[SHOP-%d] x" % i)["number"], range(12)))
        self.assertEqual(list(range(1, 13)), sorted(made))
        self.assertEqual((12, 12), (len(self.world.calls), len(self.world.writes)))
        self.assertEqual(12, len(self.gh.rest("GET", "issues")))

    def test_a_leftover_lock_is_a_crash_not_the_network(self):
        Path(str(self.world.path) + ".lock").touch()
        with mock.patch.dict(os.environ, {fake_github.LOCK_WAIT: "0.1"}):
            self.assertIn("stayed locked", self.rejected(418, "GET", "labels"))

    def test_states_and_reasons(self):
        self.issue("x" * 257)
        closed = self.gh.rest("PATCH", "issues/1", {"state": "closed", "state_reason": "not_planned"})
        self.assertEqual("not_planned", closed["state_reason"])
        self.assertEqual("completed", self.gh.rest("PATCH", "issues/1", {"state": "closed"})["state_reason"])
        self.assertEqual("Please specify a valid state reason.", self.rejected(
            422, "PATCH", "issues/1", {"title": "y", "state_reason": "nonsense"}))
        self.rejected(422, "PATCH", "issues/1", {"state": "merged"})
        self.assertEqual("x" * 257, self.gh.rest("GET", "issues/1")["title"])

    def test_one_parent_and_one_blocker_each(self):
        one, two, child = [self.issue("[SHOP-%d] x" % index)["id"] for index in range(1, 4)]
        self.post("issues/1/sub_issues", {"sub_issue_id": child})
        for parent in (1, 2):
            self.assertEqual("Sub issue may only have one parent", self.rejected(
                422, "POST", "issues/%d/sub_issues" % parent, {"sub_issue_id": child}))
        self.post("issues/2/sub_issues", {"sub_issue_id": child, "replace_parent": True})
        self.assertEqual(2, self.gh.rest("GET", "issues/3/parent")["number"])
        self.assertEqual([], self.gh.rest("GET", "issues/1/sub_issues"))
        self.post("issues/1/dependencies/blocked_by", {"issue_id": two})
        self.assertEqual("Target issue has already been taken", self.rejected(
            422, "POST", "issues/1/dependencies/blocked_by", {"issue_id": two}))

    def test_milestone_numbers_are_not_reused(self):
        self.issue()
        self.rejected(422, "PATCH", "issues/1", {"milestone": 5})
        first = self.post("milestones", {"title": "1"})["number"]
        second = self.post("milestones", {"title": "2"})["number"]
        self.gh.rest("DELETE", "milestones/%d" % first)
        third = self.post("milestones", {"title": "3"})["number"]
        self.assertEqual((1, 2, 3), (first, second, third))
        self.assertEqual("2", self.gh.rest("GET", "milestones/%d" % second)["title"])

    def test_unsupported_methods(self):
        self.issue()
        self.post("issues/1/comments", {"body": "c"})
        self.post("milestones", {"title": "1"})
        self.post("labels", {"name": "a"})
        commit = self.post("git/commits", {"message": "m", "tree": fake_github.EMPTY_TREE, "parents": []})
        for method, path in (("DELETE", "issues/1"), ("PUT", "issues"), ("DELETE", "issues/1/comments"),
                             ("PUT", "issues/comments/9001"), ("POST", "labels/a"), ("POST", "milestones/1"),
                             ("DELETE", "git/commits/" + commit["sha"]), ("POST", ""), ("PATCH", "issues/1/labels")):
            self.rejected(404, method, path)

    def test_refused_attempts_are_writes(self):
        self.world.fail_next = 1
        with self.assertRaises(github.Unavailable):
            self.issue()
        self.world.refuse(403, "no")
        self.rejected(403, "POST", "issues", {"title": "x"})
        self.rejected(422, "POST", "issues", {})
        self.assertEqual(["POST"] * 3, [write[0] for write in self.world.writes])

    def test_a_missing_field_is_refused_and_a_crash_is_not_the_network(self):
        self.issue()
        comment = self.post("issues/1/comments", {"body": "c"})
        for method, path in (("POST", "labels"), ("POST", "issues/1/labels"), ("POST", "git/commits"),
                             ("PATCH", "issues/comments/%d" % comment["id"])):
            self.rejected(422, method, path, {})
        self.rejected(422, "POST", "import/issues", {"issue": {"title": "t"}, "comments": [{}]})
        with self.world.edit() as state:
            del state["labels"]
        self.assertIn("fake gh crashed", self.rejected(418, "GET", "labels"))

    def test_issues_and_labels(self):
        first = self.issue(labels=["type: feature", "on hold"])
        pull = self.world.add_pull("Cart", head="ticket/SHOP-1-cart")
        second = self.issue("[SHOP-2] Pay")
        self.assertEqual((1, 2, 3), (first["number"], pull, second["number"]))
        self.assertNotEqual(first["id"], first["number"])
        self.assertEqual(["on hold", "type: feature"], sorted(label["name"] for label in self.gh.rest("GET", "labels")))
        self.gh.rest("DELETE", "issues/1/labels/on%20hold")
        self.rejected(404, "DELETE", "issues/1/labels/on%20hold")
        self.post("issues/1/labels", {"labels": ["pinned"]})
        closed = self.gh.rest("PATCH", "issues/1", {"state": "closed"})
        self.assertEqual(("closed", "completed"), (closed["state"], closed["state_reason"]))
        self.assertTrue(closed["closed_at"])
        listed = self.gh.rest("GET", "issues?state=all&direction=asc")
        self.assertEqual([False, True, False], ["pull_request" in issue for issue in listed])
        self.assertEqual([3, 2], [issue["number"] for issue in self.gh.rest("GET", "issues")])
        reopened = self.gh.rest("PATCH", "issues/1", {"state": "open"})
        self.assertEqual(("reopened", None), (reopened["state_reason"], reopened["closed_at"]))
        self.rejected(422, "POST", "issues", {"title": "x", "body": "a" * 65537})
        self.assertEqual("ticket/SHOP-1-cart", self.gh.rest("GET", "pulls?state=all")[0]["head"]["ref"])

    def test_milestones_and_comments(self):
        self.issue()
        made = self.post("milestones", {"title": "1.2.0"})
        self.rejected(422, "POST", "milestones", {"title": "1.2.0"})
        self.gh.rest("PATCH", "issues/1", {"milestone": made["number"]})
        self.assertEqual("1.2.0", self.gh.rest("GET", "issues/1")["milestone"]["title"])
        comment = self.post("issues/1/comments", {"body": TEXT})
        self.world.viewer = "sam"
        self.gh.rest("PATCH", "issues/comments/%d" % comment["id"], {"body": "new"})
        node = self.gh.graphql("query Ticket { x }", {"owner": "dana", "name": "shop", "number": 1})
        seen = node["repository"]["issue"]["comments"]["nodes"][0]
        self.assertEqual(("dana", "sam", "new"), (seen["author"]["login"], seen["editor"]["login"], seen["body"]))
        self.gh.rest("DELETE", "issues/comments/%d" % comment["id"])
        self.assertEqual([], self.gh.rest("GET", "issues/1/comments"))

    def test_sub_issues(self):
        epic = self.issue("[SHOP-9] Epic", labels=["epic"])
        ids = [self.issue("[SHOP-%d] x" % index)["id"] for index in range(1, 4)]
        for one in ids:
            self.post("issues/1/sub_issues", {"sub_issue_id": one})
        self.rejected(422, "POST", "issues/1/sub_issues", {"sub_issue_id": ids[0]})
        self.rejected(422, "POST", "issues/2/sub_issues", {"sub_issue_id": epic["id"]})
        self.rejected(422, "POST", "issues/3/sub_issues", {"sub_issue_id": ids[0]})
        order = lambda: [issue["number"] for issue in self.gh.rest("GET", "issues/1/sub_issues")]
        self.gh.rest("PATCH", "issues/1/sub_issues/priority", {"sub_issue_id": ids[2], "before_id": ids[0]})
        self.assertEqual([4, 2, 3], order())
        self.gh.rest("PATCH", "issues/1/sub_issues/priority", {"sub_issue_id": ids[2], "after_id": ids[1]})
        self.assertEqual([2, 3, 4], order())
        self.assertEqual(1, self.gh.rest("GET", "issues/2/parent")["number"])
        self.gh.rest("DELETE", "issues/1/sub_issue", {"sub_issue_id": ids[0]})
        self.assertEqual([3, 4], order())
        self.rejected(404, "GET", "issues/2/parent")

    def test_an_epic_holds_100(self):
        epic = self.world.add_issue("[SHOP-500] Epic")
        for index in range(100):
            self.world.add_issue("[SHOP-%d] x" % index, parent=epic)
        last = self.issue("[SHOP-101] x")
        self.assertIn("100", self.rejected(422, "POST", "issues/%d/sub_issues" % epic, {"sub_issue_id": last["id"]}))

    def test_blocked_by(self):
        ids = [self.issue("[SHOP-%d] x" % index)["id"] for index in range(1, 4)]
        self.post("issues/1/dependencies/blocked_by", {"issue_id": ids[1]})
        self.post("issues/2/dependencies/blocked_by", {"issue_id": ids[2]})
        self.rejected(422, "POST", "issues/3/dependencies/blocked_by", {"issue_id": ids[0]})
        self.rejected(422, "POST", "issues/1/dependencies/blocked_by", {"issue_id": ids[1]})
        self.assertEqual([2], [issue["number"] for issue in self.gh.rest("GET", "issues/1/dependencies/blocked_by")])
        self.gh.rest("DELETE", "issues/1/dependencies/blocked_by/%d" % ids[1])
        self.assertEqual([], self.gh.rest("GET", "issues/1/dependencies/blocked_by"))

    def test_references_and_commits(self):
        commit = self.post("git/commits", {"message": '{"machine": "a"}', "tree": fake_github.EMPTY_TREE,
                                           "parents": []})
        ref = {"ref": "refs/notion-dev/claims/SHOP-1", "sha": commit["sha"]}
        self.post("git/refs", ref)
        self.assertEqual("Reference already exists", self.rejected(422, "POST", "git/refs", ref))
        found = self.gh.rest("GET", "git/matching-refs/notion-dev/claims/")
        self.assertEqual([ref["ref"]], [one["ref"] for one in found])
        self.assertEqual('{"machine": "a"}',
                         self.gh.rest("GET", "git/commits/" + found[0]["object"]["sha"])["message"])
        self.assertIsNone(self.gh.rest("DELETE", "git/refs/notion-dev/claims/SHOP-1"))
        self.rejected(422, "DELETE", "git/refs/notion-dev/claims/SHOP-1")
        self.rejected(404, "GET", "git/ref/notion-dev/claims/SHOP-1")
        self.assertEqual([], self.gh.rest("GET", "git/matching-refs/notion-dev/claims/"))

    def test_import(self):
        self.world.import_fails = ["bad"]
        issue = {"title": "[SHOP-7] Old", "body": "x", "created_at": "2025-01-02T03:04:05Z",
                 "closed": True, "closed_at": "2025-02-01T00:00:00Z", "labels": ["type: bug"]}
        good = self.post("import/issues", {"issue": issue, "comments": [{"body": "c"}]})
        bad = self.post("import/issues", {"issue": {"title": "bad", "body": ""}})
        self.assertEqual("pending", good["status"])
        self.assertEqual("pending", self.gh.rest("GET", bad["url"])["status"])
        done = self.gh.rest("GET", good["url"])
        self.assertEqual("imported", done["status"])
        made = self.gh.rest("GET", done["issue_url"])
        self.assertEqual((issue["created_at"], "closed", 1), (made["created_at"], made["state"], made["comments"]))
        self.assertEqual("failed", self.gh.rest("GET", "import/issues/%d" % bad["id"])["status"])
        self.world.import_available = False
        self.rejected(404, "POST", "import/issues", {"issue": issue})

    def test_queries_and_pagination(self):
        self.world.page_size = 2
        epic = self.world.add_issue("[SHOP-9] Epic", labels=["epic"])
        child = self.world.add_issue("[SHOP-1] a", parent=epic)
        self.world.add_pull("PR")
        blocked = self.world.add_issue("[SHOP-2] b", blocked_by=[child], state="closed", reason="not_planned")
        for text in "abc":
            self.world.add_comment(epic, text)
        names = {"owner": "dana", "name": "shop"}
        first = self.gh.graphql("query Tickets { x }", names)["repository"]["issues"]
        self.assertEqual([epic, child], [node["number"] for node in first["nodes"]])
        self.assertTrue(first["pageInfo"]["hasNextPage"])
        second = self.gh.graphql("query Tickets { x }",
                                 dict(names, cursor=first["pageInfo"]["endCursor"]))["repository"]["issues"]
        self.assertEqual(([blocked], False), ([n["number"] for n in second["nodes"]], second["pageInfo"]["hasNextPage"]))
        top, last = first["nodes"][0], second["nodes"][0]
        self.assertEqual([{"number": child}], top["subIssues"]["nodes"])
        self.assertEqual({"number": epic}, first["nodes"][1]["parent"])
        self.assertEqual(("CLOSED", "NOT_PLANNED", [child]),
                         (last["state"], last["stateReason"], [n["number"] for n in last["blockedBy"]["nodes"]]))
        rest = self.gh.graphql("query Ticket { x }", dict(names, number=epic,
                                                           cursor=top["comments"]["pageInfo"]["endCursor"]))
        self.assertEqual(["c"], [c["body"] for c in rest["repository"]["issue"]["comments"]["nodes"]])
        with self.assertRaises(github.Rejected) as caught:
            self.gh.graphql("query Ticket { x }", dict(names, number=99))
        self.assertEqual(404, caught.exception.status)
        with self.assertRaises(github.Rejected):
            self.gh.graphql("query Unknown { x }", names)
        self.assertEqual("PRIVATE", self.gh.graphql("query Repository { x }", names)["repository"]["visibility"])
        self.assertEqual("dana", self.gh.graphql("query Viewer { x }", {})["viewer"]["login"])
        self.assertEqual([], self.world.writes)


if __name__ == "__main__":
    unittest.main()
