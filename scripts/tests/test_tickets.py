"""The on-disk ticket list (`tickets.py`), written from Notion MCP tool calls by the PostToolUse hook.

Fixtures are SYNTHETIC: the structure of real notion-fetch / query-data-sources / create-pages /
update-page calls (content blocks or a plain string, relations as URL lists or JSON strings, the
`data` wrapper, SQL aliases), with invented ids, titles and urls.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "plugins/notion-dev/scripts"
HOOK = ROOT / "plugins/notion-dev/hooks/tickets-hook.sh"
sys.path.insert(0, str(SCRIPTS))
import card
import tickets
import workflow

DB = "11111111-aaaa-4bbb-8ccc-000000000001"
DS = "22222222-aaaa-4bbb-8ccc-000000000002"
OTHER = "33333333-aaaa-4bbb-8ccc-000000000003"
TITLE = "Task name"


def pid(number):
    return "44444444-aaaa-4bbb-8ccc-%012d" % number


def url(number):
    return "https://app.notion.com/p/" + pid(number).replace("-", "")


def row(number, status="Backlog", title=None, parent=None, epic=False, **extra):
    """A SELECT * row."""
    body = {"id": pid(number), "url": url(number), "userDefined:ID": number, "Status": status,
            "Task type": '["Feature"]', "Parent task": json.dumps([url(parent)]) if parent else None,
            "Is Epic": "__YES__" if epic else "__NO__",
            TITLE: title or "[STO-%d] Widget %d" % (number, number)}
    body.update(extra)
    return body


def blocks(body):
    return [{"type": "text", "text": json.dumps(body)}]


def query(rows, where="Status IN ('Backlog','In Progress')", limit=60, has_more=False, source=DS,
          select="*", wrapped=False, sql=None, response=None):
    sql = sql or 'SELECT %s FROM "collection://%s"%s%s' % (
        select, source, " WHERE " + where if where else "", " LIMIT %d" % limit if limit else "")
    args = {"data_source_urls": json.dumps(["collection://" + source]), "query": sql}
    body = {"results": rows, "has_more": has_more, "data_source_ids": [source]}
    return {"tool_name": "mcp__notion__notion-query-data-sources", "tool_input": {"data": args} if wrapped else args,
            "tool_response": blocks(body) if response is None else response}


def fetch(number, status="Backlog", title=None, parent=None, epic=False, source=DS, database=DB, **extra):
    title = title or "[STO-%d] Widget %d" % (number, number)
    escaped = title.replace("[", "\\[").replace("]", "\\]")
    props = {"Status": status, "Is Epic": "__YES__" if epic else "__NO__", TITLE: escaped, "url": url(number),
             "userDefined:ID": "STO-%d" % number, "Task type": ["Bug"]}
    if parent:
        props["Parent task"] = [url(parent)]
    props.update(extra)
    text = ('Here is the result of "fetch" for the Page:\n<page url="%s">\n<ancestor-path>\n'
            '<parent-data-source url="collection://%s" name="Tasks"/>\n'
            '<ancestor-2-database url="https://app.notion.com/p/%s" title="Tasks"/>\n</ancestor-path>\n'
            "<properties>\n%s\n</properties>\n<content>\nbody\n</content>\n</page>"
            % (url(number), source, database.replace("-", ""), json.dumps(props)))
    body = {"metadata": {"type": "page"}, "title": title, "url": url(number) + "?pvs=204", "text": text}
    return {"tool_name": "mcp__notion__notion-fetch", "tool_input": {"id": pid(number)},
            "tool_response": json.dumps(body)}


def create(number, parent=None, properties=None, source=DS):
    props = dict({TITLE: "Fresh idea", "Status": "Backlog", "Task type": '["Feature"]'}, **(properties or {}))
    if parent:
        props["Parent task"] = json.dumps([url(parent)])
    return {"tool_name": "mcp__notion__notion-create-pages",
            "tool_input": {"parent": {"type": "data_source_id", "data_source_id": source},
                           "pages": [{"properties": props, "content": "x"}]},
            "tool_response": blocks({"pages": [{"id": pid(number), "url": url(number) + "?pvs=204",
                                                "properties": props}]})}


def update(number, **properties):
    return {"tool_name": "mcp__notion__notion-update-page",
            "tool_input": {"page_id": pid(number).replace("-", ""), "command": "update_properties",
                           "properties": properties},
            "tool_response": blocks({"page_id": pid(number)})}


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = (Path(self.temp.name) / "repo").resolve()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
            subprocess.run(["git", "config", key, value], cwd=str(self.root), check=True)
        self.configure()
        self.path = self.root / ".claude/notion-dev/tickets.json"

    def tearDown(self):
        self.temp.cleanup()

    def configure(self, **ticket_system):
        settings = dict({"databaseId": DB, "dataSourceId": DS, "typeProperty": "Task type"}, **ticket_system)
        path = self.root / ".claude/notion-dev.config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"project": {"name": "Demo", "key": "STO"}, "ticketSystem": settings}),
                        encoding="utf-8")

    def send(self, payload, cwd=None, raw=None, argv=None):
        payload = dict(payload or {}, cwd=str(cwd or self.root))
        data = json.dumps(payload).encode("utf-8") if raw is None else raw
        done = subprocess.run(argv or [sys.executable, str(SCRIPTS / "tickets.py"), "hook"], input=data,
                              capture_output=True, cwd=str(self.root))
        self.assertEqual((done.returncode, done.stdout), (0, b""), done.stderr)
        return done

    def listed(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def entries(self):
        return self.listed()["tickets"]

    def log(self):
        path = self.root / ".claude/notion-dev/notion-dev-issues.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""


class StatusQueryTests(Base):
    """The query `/notion-dev:status` tells the model to run must be one the hook counts as full."""

    def status_query(self, scope=None):
        """The command's SQL template, filled in; `scope` = (name, value) adds its documented WHERE."""
        text = (ROOT / "plugins/notion-dev/commands/status.md").read_text(encoding="utf-8")
        template = [line.strip() for line in text.split("\n") if line.strip().startswith('SELECT url,')]
        self.assertEqual(len(template), 1, template)
        sql = template[0]
        self.assertNotIn("WHERE", sql)          # no filter of its own: a status list could be incomplete
        if scope:
            clause = re.findall(r"`(WHERE [^`]+)`", text)
            self.assertEqual(len(clause), 1, clause)
            where = clause[0].replace("<scope name>", scope[0]).replace("<scope value>", scope[1])
            sql = sql.replace(" LIMIT ", " %s LIMIT " % where)
        for placeholder, value in (("<idProperty>", "ID"), ("<title property>", TITLE),
                                   ("<statusProperty>", "Status"), ("<typeProperty>", "Task type"),
                                   ("<parentTaskProperty>", "Parent task"), ("<epicMarkerProperty>", "Is Epic"),
                                   ("<dataSourceId>", DS)):
            sql = sql.replace(placeholder, value)
        self.assertNotIn("<", sql)
        return sql

    def check_full(self, sql):
        """The query is a full one: absent tickets are dropped whatever their status."""
        self.send(query([row(2), row(3, "Done"), row(4, "Parked")], where=None))
        rows = [{"url": url(1), "id": 1, "title": "[STO-1] Widget", "status": "Done", "type": "Bug",
                 "parent": None, "epic_marker": "__NO__"}]
        self.send(query(rows, sql=sql))
        self.assertTrue(self.listed()["synced"])
        self.assertEqual(sorted(self.entries()), ["STO-1"])
        entry = self.entries()["STO-1"]
        self.assertEqual((entry["title"], entry["status"], entry["type"], entry["url"]),
                         ("Widget", "Done", "Bug", url(1)))

    def test_the_status_commands_query_refreshes_the_list(self):
        self.check_full(self.status_query())

    def test_the_status_commands_scoped_query_is_full_too(self):
        self.configure(scopeProperties={"Project": "Demo"})
        sql = self.status_query(("Project", "Demo"))
        self.send(query([row(2, Project="Demo")], where="Project = 'Demo'"))
        rows = [{"url": url(1), "id": 1, "title": "[STO-1] Widget", "status": "Done", "type": "Bug",
                 "parent": None, "epic_marker": "__NO__"}]
        self.send(query(rows, sql=sql))
        self.assertEqual(sorted(self.entries()), ["STO-1"])


class QueryTests(Base):
    def test_a_full_query_records_sets_synced_and_self_ignores(self):
        self.send(query([row(1, "In Progress")]))
        body = self.listed()
        self.assertEqual((body["version"], body["database"]), (1, DB))
        self.assertTrue(body["synced"])
        entry = body["tickets"]["STO-1"]
        self.assertEqual((entry["title"], entry["status"], entry["type"], entry["url"]),
                         ("Widget 1", "In Progress", "Feature", url(1)))
        self.assertNotIn("statusChanged", entry)          # first sight is not a change
        self.assertEqual((self.path.parent / ".gitignore").read_text(), "*\n")
        self.assertNotIn(b"\r\n", self.path.read_bytes())

    def test_a_status_change_sets_statusChanged(self):
        self.send(query([row(1)]))
        self.send(query([row(1, "In Progress")]))
        self.assertTrue(self.entries()["STO-1"]["statusChanged"])

    def test_a_full_query_drops_absent_tickets_in_its_status_filter_only(self):
        self.send(query([row(1), row(2, "In Progress"), row(3, "Done")], where=None))
        self.send(query([row(1)]))
        self.assertEqual(sorted(self.entries()), ["STO-1", "STO-3"])

    def test_the_status_filter_is_case_sensitive_like_the_database(self):
        self.send(query([row(1), row(2, "In Progress")], where=None))
        self.send(query([row(1)], where="Status IN ('Backlog','In progress')"))
        self.assertEqual(sorted(self.entries()), ["STO-1", "STO-2"])

    def test_nothing_is_dropped_by_a_query_that_is_not_full(self):
        self.send(query([row(1), row(2)]))
        synced = self.listed()["synced"]
        partial = [
            query([row(1)], limit=1),                              # truncated at its LIMIT
            query([row(1)], has_more=True),
            query([row(1)], where="Status = 'Backlog' OR Status = 'Done'"),
            query([row(1)], where="Status = 'Backlog' AND \"Priority\" = 'High'"),
            query([row(1)], where="\"userDefined:ID\" = 1"),
            query([], where="Status = ?"),
            query([row(1)], sql='SELECT * FROM "collection://%s" LIMIT 60 OFFSET 10' % DS),
            query([{"n": 1}], select="count(*) AS n"),
        ]
        for payload in partial:
            self.send(payload)
            self.assertEqual(sorted(self.entries()), ["STO-1", "STO-2"], payload["tool_input"])
            self.assertEqual(self.listed()["synced"], synced, payload["tool_input"])

    def test_aliased_columns_the_data_wrapper_and_plain_string_responses(self):
        rows = [{"url": url(5), "id": 5, "title": "[STO-5] Aliased", "status": "Backlog", "parent": None}]
        payload = query(rows, wrapped=True, select=('url, "userDefined:ID" AS id, "%s" AS title, "Status" AS status, '
                                                    '"Parent task" AS parent') % TITLE)
        payload["tool_response"] = payload["tool_response"][0]["text"]
        self.send(payload)
        self.assertEqual(self.entries()["STO-5"]["title"], "Aliased")
        self.assertTrue(self.listed()["synced"])

    def test_another_data_source_is_ignored(self):
        self.send(query([row(1)], source=OTHER))
        self.assertFalse(self.path.exists())

    def test_scope_properties_leave_another_project_out(self):
        self.configure(scopeProperties={"Project": "Demo"})
        self.send(query([row(1, Project="Demo"), row(2, Project="Elsewhere")],
                        where="Status IN ('Backlog') AND Project = 'Demo'"))
        self.assertEqual(sorted(self.entries()), ["STO-1"])
        self.assertTrue(self.listed()["synced"])
        self.send(fetch(3, Project="Elsewhere"))
        self.assertEqual(sorted(self.entries()), ["STO-1"])


    def test_a_listed_ticket_that_left_the_scope_is_dropped(self):
        self.configure(scopeProperties={"Project": "Demo"})
        self.send(query([row(1, Project="Demo")]))
        self.send(query([row(1, Project="Elsewhere")]))
        self.assertEqual(self.entries(), {})

    def test_a_scope_condition_in_the_query_vouches_for_unselected_rows(self):
        self.configure(scopeProperties={"Project": "Demo"})
        partial = {"url": url(1), "userDefined:ID": 1, "Status": "Backlog"}
        self.send(query([partial], where="Project = 'Demo'",
                        select='url, "userDefined:ID", "Status"'))
        self.assertEqual(sorted(self.entries()), ["STO-1"])


class PageTests(Base):
    def test_a_fetched_page_is_recorded_with_its_bare_title(self):
        self.send(fetch(7, "In Progress"))
        entry = self.entries()["STO-7"]
        self.assertEqual((entry["title"], entry["status"], entry["type"]), ("Widget 7", "In Progress", "Bug"))
        self.assertIsNone(self.listed()["synced"])

    def test_a_page_from_another_database_is_ignored(self):
        self.send(fetch(7, source=OTHER, database=OTHER))
        self.assertFalse(self.path.exists())
        self.assertEqual(self.log(), "")

    def test_without_dataSourceId_the_database_is_matched_and_its_data_source_learned(self):
        self.configure(dataSourceId="")
        self.send(fetch(7, source=OTHER, database=OTHER))
        self.assertFalse(self.path.exists())
        self.send(fetch(7))
        self.send(query([row(8)], where=None))
        self.assertEqual(sorted(self.entries()), ["STO-8"])
        self.assertTrue(self.listed()["synced"])

    def test_a_known_epic_resolves_to_its_key(self):
        self.send(fetch(60, epic=True))
        self.send(fetch(61, parent=60))
        self.assertTrue(self.entries()["STO-60"]["isEpic"])
        self.assertEqual(self.entries()["STO-61"]["epic"], "STO-60")
        self.assertNotIn("epicPage", self.entries()["STO-61"])

    def test_an_unknown_epic_resolves_once_its_page_is_recorded(self):
        self.send(fetch(61, parent=60))
        self.assertNotIn("epic", self.entries()["STO-61"])
        self.assertEqual(self.entries()["STO-61"]["epicPage"], pid(60).replace("-", ""))
        self.send(query([row(60, epic=True), row(61, parent=60)]))
        self.assertEqual(self.entries()["STO-61"]["epic"], "STO-60")
        self.assertNotIn("epicPage", self.entries()["STO-61"])

    def test_a_child_keeps_its_epic_after_the_epic_left_the_list(self):
        self.send(query([row(60, epic=True), row(61, parent=60)], where=None))
        self.send(query([row(61, parent=60)], where=None))
        self.assertEqual(sorted(self.entries()), ["STO-61"])
        self.send(query([row(61, "In Progress", parent=60)], where=None))
        self.assertEqual(self.entries()["STO-61"]["epic"], "STO-60")

    def test_the_card_leaves_epic_containers_out_of_tickets(self):
        self.send(query([row(60, epic=True), row(61, parent=60)]))
        lines = card.tickets(self.root)["lines"]
        self.assertEqual([line["text"] for line in lines], ["Backlog \u00b7 [STO-61] Widget 61"])


class WriteTests(Base):
    def test_update_page_applies_the_input_to_a_listed_page(self):
        self.send(query([row(1)]))
        self.send(update(1, Status="In Progress"))
        entry = self.entries()["STO-1"]
        self.assertEqual(entry["status"], "In Progress")
        self.assertTrue(entry["statusChanged"])

    def test_update_page_alone_never_creates_a_ticket(self):
        self.send(update(9, Status="Done", **{TITLE: "[STO-9] Ghost"}))
        self.assertFalse(self.path.exists())

    def test_create_with_a_number_is_recorded_at_once(self):
        self.send(create(4, properties={TITLE: "[STO-4] Numbered"}))
        self.assertEqual(self.entries()["STO-4"]["title"], "Numbered")

    def test_create_without_a_number_waits_for_the_retitle(self):
        self.send(fetch(60, epic=True))
        self.send(create(4, parent=60))
        self.assertEqual(sorted(self.entries()), ["STO-60"])
        self.send(update(4, **{TITLE: "[STO-4] Fresh idea"}))
        entry = self.entries()["STO-4"]
        self.assertEqual((entry["title"], entry["status"], entry["epic"]), ("Fresh idea", "Backlog", "STO-60"))
        self.assertEqual(self.listed()["pending"], {})

    def test_create_in_another_data_source_is_ignored(self):
        self.send(create(4, properties={TITLE: "[STO-4] Numbered"}, source=OTHER))
        self.assertFalse(self.path.exists())

    def test_sessions_writing_at_once_lose_nothing(self):
        processes = []
        for number in range(1, 9):
            payload = dict(fetch(number), cwd=str(self.root))
            path = Path(self.temp.name) / ("in%d" % number)
            path.write_text(json.dumps(payload), encoding="utf-8")
            with open(str(path), "rb") as stream:
                processes.append(subprocess.Popen([sys.executable, str(SCRIPTS / "tickets.py"), "hook"],
                                                  stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        for process in processes:
            self.assertEqual(process.communicate(timeout=60)[0], b"")
        self.assertEqual(len(self.entries()), 8)


    def test_a_first_writer_that_loses_the_gitignore_race_still_writes(self):
        real = Path.exists
        directory = self.root / ".claude/notion-dev"
        directory.mkdir(parents=True)
        (directory / ".gitignore").write_text("*\n", encoding="utf-8")
        with unittest.mock.patch.object(Path, "exists", lambda p: p.name != ".gitignore" and real(p)):
            self.assertEqual(workflow.local_dir(self.root), directory)


class MissingResponseTests(Base):
    def test_update_page_applies_its_input_without_a_readable_response(self):
        self.send(query([row(1)]))
        absent = object()
        for status, response in (("In Progress", None), ("Implemented", absent), ("Done", "Updated the page {")):
            payload = dict(update(1, Status=status), tool_response=response)
            if response is absent:
                del payload["tool_response"]
            self.send(payload)
            self.assertEqual(self.entries()["STO-1"]["status"], status, response)
        self.assertEqual(self.log(), "")

    def test_an_update_flagged_as_an_error_applies_nothing(self):
        self.send(query([row(1)]))
        payload = update(1, Status="In Progress")
        for flagged in (dict(payload, tool_response=None, is_error=True),
                        dict(payload, tool_response={"isError": True, "content": "nope"}),
                        dict(payload, tool_response={"is_error": True}),
                        dict(payload, tool_response=blocks({"code": "validation_error", "message": "no"}))):
            self.send(flagged)
            self.assertEqual(self.entries()["STO-1"]["status"], "Backlog", flagged)

    def test_a_null_response_to_the_other_tools_is_nothing_read(self):
        self.send(query([row(1)]))
        before = self.path.read_bytes()
        for payload in (fetch(2), query([row(2)]), create(2, properties={TITLE: "[STO-2] New"})):
            self.send(dict(payload, tool_response=None))
            del payload["tool_response"]
            self.send(payload)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.log(), "")


class FailureTests(Base):
    def test_garbage_leaves_the_file_unchanged_and_logs(self):
        self.send(query([row(1)]))
        before = self.path.read_bytes()
        self.send(query([], response=[{"type": "text", "text": "Error: result exceeds maximum {"}]))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIn("## unexpected:ticket-list-unparseable", self.log())

    def test_an_unparseable_payload_logs_and_writes_nothing(self):
        self.send(None, raw=b"\xff{nope")
        self.assertFalse(self.path.exists())
        self.assertIn("## unexpected:ticket-list-unparseable", self.log())

    def test_an_mcp_error_response_is_not_an_issue(self):
        self.send(query([], response=blocks({"code": "validation_error", "message": "no"})))
        self.assertFalse(self.path.exists())
        self.assertEqual(self.log(), "")

    def test_a_broken_list_is_left_alone_until_a_full_query_rebuilds_it(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{nope", encoding="utf-8")
        self.send(fetch(1))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{nope")
        self.assertIn("ticket-list-unparseable", self.log())
        self.send(query([row(1)]))
        self.assertEqual(sorted(self.entries()), ["STO-1"])

    def test_a_config_that_is_not_an_object_is_silent(self):
        for text in ("[1]", '"x"', "5"):
            (self.root / ".claude/notion-dev.config.json").write_text(text, encoding="utf-8")
            done = self.send(fetch(1))
            self.assertEqual(done.stderr, b"", text)
            self.assertFalse(self.path.parent.exists())

    def test_an_unconfigured_repository_gets_no_files(self):
        (self.root / ".claude/notion-dev.config.json").unlink()
        self.send(fetch(1))
        self.assertFalse(self.path.parent.exists())


class CliTests(Base):
    def test_a_worktree_session_writes_the_main_checkout(self):
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "init"], cwd=str(self.root), check=True)
        tree = Path(self.temp.name) / "wt"
        subprocess.run(["git", "worktree", "add", "-q", str(tree), "-b", "ticket/x"], cwd=str(self.root), check=True)
        self.send(fetch(1), cwd=tree)
        self.assertEqual(sorted(self.entries()), ["STO-1"])
        self.assertFalse((tree / ".claude/notion-dev").exists())

    def test_the_shell_hook_runs_the_script_and_stays_silent(self):
        bash = card.source_bash(self.root)
        self.send(fetch(1), argv=[bash, str(HOOK)])
        self.assertEqual(sorted(self.entries()), ["STO-1"])
        self.send(None, raw=b"", argv=[bash, str(HOOK)])

    def test_show_prints_the_list(self):
        self.send(fetch(60, epic=True))
        self.send(fetch(61, "In Progress", parent=60))
        done = subprocess.run([sys.executable, str(SCRIPTS / "tickets.py"), "show", "--root", str(self.root)],
                              capture_output=True, encoding="utf-8", check=True)
        self.assertIn("STO-61 · In Progress · Widget 61 · epic STO-60", done.stdout)
        self.assertIn("never", done.stdout)


if __name__ == "__main__":
    unittest.main()
