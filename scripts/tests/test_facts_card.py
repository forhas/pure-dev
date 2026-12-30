"""The facts provider (`facts_card.py`) the cs review reads: tickets, epics, runs, PRs, sources."""
from datetime import datetime, timedelta, timezone
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from test_card import BRIEF, ROOT, SCRIPTS, SINCE, Repo, iso, run, write
import card
import facts_card

FIXTURE = ROOT / "scripts/fixtures/card/facts.json"
FAKE_GH = ROOT / "scripts/tests/fake_gh.py"


class FactsRepo(Repo):
    def setUp(self):
        super().setUp()
        self.world_path = Path(self.temp.name) / "world.json"
        self.world()
        for name, value in (("NOTION_DEV_GH_FAKE", str(FAKE_GH)), ("NOTION_DEV_FAKE_GH_WORLD", str(self.world_path))):
            old = os.environ.get(name)
            os.environ[name] = value
            self.addCleanup(lambda n=name, o=old: os.environ.pop(n, None) if o is None else os.environ.__setitem__(n, o))

    def world(self, **body):
        write(self.world_path, json.dumps(body))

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

    def test_validate_rejects_a_spoiled_document(self):
        good = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(facts_card.validate(good), [])
        for spoil in (lambda f: f.update(version=2), lambda f: f.pop("tickets"),
                      lambda f: f["items"][0].update(state="posted"), lambda f: f["tickets"][0].update(claimed="no"),
                      lambda f: f["runs"][0].pop("clearable"), lambda f: f["epics"][0].update(next="x"),
                      lambda f: f["items"].append(dict(f["items"][0]))):
            bad = copy.deepcopy(good)
            spoil(bad)
            self.assertNotEqual(facts_card.validate(bad), [])

    def test_ticket_of_open_brief_marked_blocked_and_in_progress_is_claimed(self):
        write(self.root / "knowledge/epic/STO-60-x.md", BRIEF % "open" + "\n## Open threads\n- **Scope** pending\n  owner.\n")
        self.marker("STO-80", state="stopped", phase="implementation", heartbeat=iso(5))
        ticket = lambda **kw: dict({"title": "t", "status": "Backlog"}, **kw)
        self.tickets_file(STO_22=ticket(epic="STO-60"), STO_72=ticket(epic="STO-60"), STO_70=ticket(epic="STO-60"),
                          STO_80=ticket(), STO_81=ticket(status="Done"), STO_60=ticket(isEpic=True))
        body = self.facts()
        self.assertNotEqual(self.ticket(body, "STO-22")["blocked"], "")
        self.assertTrue(self.ticket(body, "STO-72")["claimed"])
        self.assertTrue(self.ticket(body, "STO-80")["claimed"])
        plain = self.ticket(body, "STO-70")
        self.assertEqual((plain["blocked"], plain["claimed"], plain["resolved"]), ("", False, False))
        self.assertTrue(self.ticket(body, "STO-81")["resolved"])
        self.assertNotIn("STO-60", [t["key"] for t in body["tickets"]])
        epic = body["epics"][0]
        self.assertEqual((epic["key"], epic["title"], epic["open"]), ("STO-60", "Wallet Indexing", True))
        self.assertEqual(epic["threads"], ["- **Scope** pending owner."])

    def test_an_epic_without_a_brief_is_listed_from_the_ticket_list(self):
        self.tickets_file(STO_9={"title": "New epic", "status": "Backlog", "isEpic": True},
                          STO_8={"title": "Old epic", "status": "Done", "isEpic": True})
        self.assertEqual([(e["key"], e["open"]) for e in self.facts()["epics"]], [("STO-8", False), ("STO-9", True)])

    def test_run_is_clearable_only_with_merged_pr_and_resolved_ticket(self):
        self.tickets_file(STO_1={"title": "", "status": "Done"}, STO_2={"title": "", "status": "Backlog"},
                          STO_3={"title": "", "status": "Done"}, STO_4={"title": "", "status": "Backlog"})
        for n in "1234":
            self.marker("STO-" + n, state="stopped", phase="record", heartbeat=iso(5000), branch="ticket/STO-" + n)
        pr = lambda n, state: {"number": n, "title": "x", "state": state, "headRefName": "ticket/STO-%d" % n,
                               "isDraft": False, "url": ""}
        self.world(prs=[pr(1, "MERGED"), pr(2, "MERGED"), pr(3, "OPEN"), pr(4, "OPEN")])
        runs = {r["key"]: r for r in self.facts()["runs"]}
        self.assertEqual({k: (r["pr"], r["pr_merged"], r["clearable"]) for k, r in runs.items()},
                         {"STO-1": (1, True, True), "STO-2": (2, True, False),
                          "STO-3": (3, False, False), "STO-4": (4, False, False)})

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

    def test_broken_brief_and_ticket_list_are_warnings(self):
        write(self.root / "knowledge/epic/STO-60-x.md", BRIEF % "open")
        (self.root / "knowledge/epic/STO-61-x.md").write_bytes(b"\xff\xfe\xff")
        write(self.root / ".claude/notion-dev/tickets.json", "{")
        body = self.facts()
        self.assertEqual([e["key"] for e in body["epics"]], ["STO-60"])
        self.assertEqual(len(body["warnings"]), 2, body["warnings"])

    def test_path_with_space_and_hebrew(self):
        root = Path(self.temp.name) / "my שלום repo"
        run("clone", "-q", str(self.bare), str(root), cwd=self.temp.name)
        write(root / ".claude/notion-dev.config.json", json.dumps({"project": {"name": "Demo", "key": "STO"}}))
        write(root / ".claude/notion-dev/tickets.json", json.dumps(
            {"version": 1, "synced": iso(), "tickets": {"STO-5": {"title": "בדיקה", "status": "Backlog"}}}, ensure_ascii=False))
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


if __name__ == "__main__":
    unittest.main()
