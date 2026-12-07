"""notion_config.py: ticket-system's configuration resolution as one call (spec §5.10).

Resolves the primary checkout's `ticketSystem` config against the script's defaults (property
names, statusMap, typeMap, the resolved set), which `ticket-system/references/config.md` no longer
restates, and, given the live schema, each configured property's usability and the signature its
unusable state records.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import notion_config
from runtime import Invalid

SCRIPT = ROOT / "plugins/notion-dev/scripts/notion_config.py"
DB = "1c2b3a4d-5e6f-4a1b-9c8d-7e6f5a4b3c2d"
SCHEMA = {"Name": {"type": "title"}, "ID": {"type": "unique_id"}, "Status": {"type": "status"},
          "Type": {"type": "multi_select"}, "PR": {"type": "url"}, "Assignee": {"type": "people"},
          "Epic": {"type": "select"}, "Phase": {"type": "select"}, "Step": {"type": "number"},
          "Creation Date": {"type": "created_time"}, "Is Epic": {"type": "checkbox"},
          "Parent task": {"type": "relation", "relation": {"data_source_id": "ds-1"}}}


class Repo(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-config-")
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name).resolve() / "p"
        self.project.mkdir()
        subprocess.run(["git", "-C", str(self.project), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.project), "-c", "user.name=t", "-c", "user.email=t@t",
                        "commit", "-q", "--allow-empty", "-m", "base"], check=True)
        self.config({"databaseId": DB, "dataSourceId": "ds-1"})

    def config(self, ticket_system):
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude/notion-dev.config.json").write_text(
            json.dumps({"ticketSystem": ticket_system}), encoding="utf-8")

    def schema(self, value):
        path = Path(self.temp.name) / "schema.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path


class ResolveTests(Repo):
    def test_defaults(self):
        result = notion_config.resolve(self.project)
        self.assertEqual(result["databaseId"], DB)
        self.assertEqual(result["properties"], {
            "idProperty": "ID", "statusProperty": "Status", "typeProperty": "Type", "prProperty": "PR",
            "assigneeProperty": "Assignee", "epicProperty": "Epic", "phaseProperty": "Phase",
            "stepProperty": "Step", "creationDateProperty": "Creation Date",
            "parentTaskProperty": "Parent task", "epicMarkerProperty": "Is Epic"})
        self.assertEqual(result["statusMap"], {"inProgress": "In Progress", "implemented": "Implemented",
                                               "done": "Done", "cancelled": "Cancelled"})
        self.assertEqual(result["typeMap"], {"feature": "Feature", "bug": "Bug", "improvement": "Improvement",
                                             "research": "Research", "internal": "Internal"})
        self.assertEqual(result["resolvedSet"], ["Implemented", "Done", "Cancelled"])
        self.assertEqual((result["staticProperties"], result["defaultAssignee"]), ({}, None))
        self.assertNotIn("schema", result)

    def test_configured_values_override_and_missing_map_keys_fall_back(self):
        self.config({"databaseId": DB, "statusProperty": "State", "statusMap": {"implemented": "Shipped"},
                     "typeMap": {"bug": "Defect", "chore": "Chore"}, "staticProperties": {"Project": "X"},
                     "defaultAssignee": ""})
        result = notion_config.resolve(self.project)
        self.assertEqual(result["properties"]["statusProperty"], "State")
        self.assertEqual(result["statusMap"]["implemented"], "Shipped")
        self.assertEqual(result["statusMap"]["done"], "Done")
        self.assertEqual(result["resolvedSet"], ["Shipped", "Done", "Cancelled"])
        self.assertEqual((result["typeMap"]["bug"], result["typeMap"]["chore"], result["typeMap"]["feature"]),
                         ("Defect", "Chore", "Feature"))
        self.assertEqual((result["staticProperties"], result["defaultAssignee"]), ({"Project": "X"}, ""))

    def test_scope_is_separate_from_static_defaults(self):
        self.config({"databaseId": DB, "staticProperties": {"Priority": "Medium"}, "scopeProperties": {"Project": "X"}})
        result = notion_config.resolve(self.project)
        self.assertEqual((result["staticProperties"], result["scopeProperties"]), ({"Priority": "Medium"}, {"Project": "X"}))
        self.assertEqual(result["warnings"], [])

    def test_static_without_a_scope_decision_warns_once(self):
        self.config({"databaseId": DB, "staticProperties": {"Project": "X"}})
        result = notion_config.resolve(self.project)
        self.assertEqual(result["scopeProperties"], {})
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("scopeProperties", result["warnings"][0])
        for decided in ({"staticProperties": {"Priority": "M"}, "scopeProperties": {}}, {}):
            self.config(dict(decided, databaseId=DB))
            self.assertEqual(notion_config.resolve(self.project)["warnings"], [])

    def test_recording_refuses_on_scope_only(self):
        import recording
        page = {"page": recording.page_id("a" * 32), "properties": {"Status": "Backlog", "Priority": "High"}, "content": "", "url": "u"}
        build = lambda key: recording.build_writes("ticket-status", "a" * 32, {}, {"ticketSystem": {key: {"Priority": "Medium"}}}, page, {})
        build("staticProperties")
        with self.assertRaisesRegex(ValueError, "project scope"):
            build("scopeProperties")

    def test_the_config_schema_declares_every_resolved_key(self):
        schema = json.loads((ROOT / "plugins/notion-dev/schema/notion-dev.config.schema.json").read_text(encoding="utf-8"))
        declared = schema["properties"]["ticketSystem"]["properties"]
        for key in ("databaseId", "staticProperties", "scopeProperties", "defaultAssignee"):
            self.assertIn(key, declared)

    def test_missing_config_tells_the_user_to_run_init(self):
        (self.project / ".claude/notion-dev.config.json").unlink()
        with self.assertRaisesRegex(Invalid, "/notion-dev:init"):
            notion_config.resolve(self.project)
        self.config({"dataSourceId": "x"})
        with self.assertRaisesRegex(Invalid, "databaseId"):
            notion_config.resolve(self.project)

    def test_worktree_reads_the_primary_config(self):
        tree = Path(self.temp.name).resolve() / "wt"
        subprocess.run(["git", "-C", str(self.project), "worktree", "add", "-q", "--detach", str(tree)], check=True)
        self.assertEqual(notion_config.resolve(tree)["databaseId"], DB)

    def test_schema_usability_and_signatures(self):
        live = dict(SCHEMA)
        del live["PR"]
        live["Assignee"] = {"type": "rich_text"}
        live["Is Epic"] = {"type": "select"}
        result = notion_config.resolve(self.project, self.schema({"properties": live}))
        schema = result["schema"]
        self.assertEqual(result["title"], "Name")
        self.assertEqual(schema["idProperty"], {"name": "ID", "state": "present", "type": "unique_id", "usable": True})
        self.assertEqual(schema["prProperty"], {"name": "PR", "state": "absent", "type": None, "usable": False,
                                                "signature": "missing-property:prProperty"})
        self.assertEqual(schema["assigneeProperty"]["signature"], "wrong-type:assigneeProperty")
        self.assertEqual(schema["epicMarkerProperty"]["signature"], "wrong-type:epicMarkerProperty")
        self.assertTrue(schema["creationDateProperty"]["usable"])
        self.assertTrue(schema["parentTaskProperty"]["usable"])
        self.assertTrue(schema["parentTaskProperty"]["self_referential"])

    def test_creation_date_tolerates_two_types_and_absence_is_its_own_signature(self):
        for kind, usable in (("date", True), ("created_time", True), ("rich_text", False)):
            live = dict(SCHEMA, **{"Creation Date": {"type": kind}})
            entry = notion_config.resolve(self.project, self.schema(live))["schema"]["creationDateProperty"]
            self.assertEqual(entry["usable"], usable, kind)
        self.assertEqual(entry["signature"], "wrong-type:creationDateProperty")
        live = dict(SCHEMA)
        del live["Parent task"]
        parent = notion_config.resolve(self.project, self.schema(live))["schema"]["parentTaskProperty"]
        self.assertEqual((parent["state"], parent["usable"], parent["signature"]),
                         ("absent", False, "missing-property:parentTaskProperty"))

    def test_a_relation_to_another_database_is_not_a_parent(self):
        live = dict(SCHEMA, **{"Parent task": {"type": "relation", "relation": {"data_source_id": "elsewhere"}}})
        parent = notion_config.resolve(self.project, self.schema(live))["schema"]["parentTaskProperty"]
        self.assertEqual((parent["usable"], parent["self_referential"], parent["signature"]),
                         (False, False, "wrong-type:parentTaskProperty"))

    def test_a_relation_without_target_is_left_for_the_reader(self):
        live = dict(SCHEMA, **{"Parent task": {"type": "relation"}})
        parent = notion_config.resolve(self.project, self.schema({"schema": live}))["schema"]["parentTaskProperty"]
        self.assertEqual((parent["usable"], parent["self_referential"]), (None, None))
        self.assertNotIn("signature", parent)

    def test_a_target_kind_the_config_lacks_is_unknown_not_wrong_type(self):
        self.config({"databaseId": DB})                     # no dataSourceId
        live = dict(SCHEMA, **{"Parent task": {"type": "relation", "relation": {"data_source_id": "ds-1"}}})
        parent = notion_config.resolve(self.project, self.schema(live))["schema"]["parentTaskProperty"]
        self.assertEqual((parent["state"], parent["usable"], parent["self_referential"]), ("present", None, None))
        self.assertNotIn("signature", parent)

    def test_a_database_target_compares_with_database_id(self):
        self.config({"databaseId": DB})
        live = dict(SCHEMA, **{"Parent task": {"type": "relation", "relation": {"database_id": DB.replace("-", "")}}})
        parent = notion_config.resolve(self.project, self.schema(live))["schema"]["parentTaskProperty"]
        self.assertEqual((parent["usable"], parent["self_referential"]), (True, True))
        live["Parent task"]["relation"]["database_id"] = "0" * 32
        parent = notion_config.resolve(self.project, self.schema(live))["schema"]["parentTaskProperty"]
        self.assertEqual((parent["usable"], parent["signature"]), (False, "wrong-type:parentTaskProperty"))

    def test_flat_type_strings_and_a_missing_title(self):
        with self.assertRaisesRegex(Invalid, "title"):
            notion_config.resolve(self.project, self.schema({"ID": "number", "Status": "select"}))


class CliTests(Repo):
    def test_cli(self):
        done = subprocess.run([sys.executable, str(SCRIPT), "resolve", "--project", str(self.project)],
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["properties"]["idProperty"], "ID")
        (self.project / ".claude/notion-dev.config.json").unlink()
        done = subprocess.run([sys.executable, str(SCRIPT), "resolve", "--project", str(self.project)],
                              capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 2)
        self.assertIn("/notion-dev:init", json.loads(done.stderr)["error"])


if __name__ == "__main__":
    unittest.main()
