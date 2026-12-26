import json

from cs_tool import store, topics
from tests.base import HomeCase


def rec(**fields):
    r = store.new_record(fields.pop("id", "s1"), fields.pop("kind", "session"))
    r.update(fields)
    return r


class ViewTest(HomeCase):
    def group(self, **f):
        return topics.view(rec(**f), {})["group"]

    def test_groups(self):
        self.assertEqual(self.group(status="none"), "none")
        self.assertEqual(self.group(status="other", person="Talles"), "other")
        self.assertEqual(self.group(status=""), "you")
        self.assertEqual(self.group(kind="note"), "you")

    def test_other_without_person(self):
        self.assertEqual(topics.view(rec(status="other"), {})["person"], "someone")

    def test_manual_values_win(self):
        v = topics.view(rec(status="none", action="auto", manual_next="mine", manual_status="other",
                            manual_person="Dana"), {})
        self.assertEqual((v["group"], v["person"], v["action"]), ("other", "Dana", "mine"))
        self.assertTrue(v["manual_action"] and v["manual_status"])

    def test_manual_action_alone_needs_you(self):
        self.assertEqual(self.group(status="none", manual_next="call Dana"), "you")

    def test_old_record_shows_its_next_step_cut(self):
        v = topics.view(rec(next_step="word " * 100), {})
        self.assertLessEqual(len(v["action"]), 160)
        self.assertTrue(v["action"].endswith("..."))

    def test_project_and_worktree(self):
        v = topics.view(rec(cwd="/w/BTC-Gateway-worktrees/BTC-Gateway-STO-174", repo_root="/w/BTC-Gateway"), {})
        self.assertEqual((v["project"], v["worktree"]), ("BTC-Gateway", "STO-174"))
        v = topics.view(rec(cwd="/w/BTC-Gateway/src", repo_root="/w/BTC-Gateway"), {})
        self.assertEqual((v["project"], v["worktree"]), ("BTC-Gateway", ""))
        self.assertEqual(topics.view(rec(cwd="/w/x"), {})["project"], "x")

    def test_runtime_states(self):
        out = json.dumps([{"sessionId": "a", "pid": 1, "status": "busy", "name": "A"},
                          {"sessionId": "b", "pid": 2, "status": "idle"}, {"pid": 3}])
        rt = topics.runtime(run=lambda: out)
        self.assertEqual((rt["a"]["state"], rt["b"]["state"], len(rt)), ("running", "open", 2))
        self.assertEqual(topics.view(rec(id="a"), rt)["runtime"], "running")
        self.assertEqual(topics.view(rec(id="z"), rt)["runtime"], "stopped")
        self.assertEqual(topics.view(rec(id="z"), None)["runtime"], "unknown")

    def test_runtime_failure_is_unknown(self):
        def boom():
            raise OSError("no claude")

        self.assertIsNone(topics.runtime(run=boom))
        self.assertIsNone(topics.runtime(run=lambda: "oops"))

    def test_snapshot_newest_first_with_warnings(self):
        for sid, t, state in (("a", 1, "open"), ("b", 2, "open"), ("c", 3, "done")):
            store.update(sid, lambda _, sid=sid, t=t, state=state: dict(rec(id=sid), updated=t, state=state))
        (store.home() / "sessions" / "bad.json").write_text("{", encoding="utf-8")
        views, warnings = topics.snapshot({})
        self.assertEqual([v["id"] for v in views], ["b", "a"])
        self.assertIn("bad.json", warnings[0])
        self.assertEqual(len(topics.snapshot({}, closed=True)[0]), 3)
