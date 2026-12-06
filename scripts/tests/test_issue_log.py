"""issue_log.py: the issue-log write procedure as code (spec §5.10).

The file location, header, entry format, dedup on the signature heading and occurrence counting
are byte-compatible with the entries clients already hold, because feedback-harvest reads them.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/notion-dev/scripts"))
import issue_log
from runtime import Invalid

SCRIPT = ROOT / "plugins/notion-dev/scripts/issue_log.py"
EVIDENCE = {"expected": '`parentTaskProperty` "Parent task" present, self-referential relation',
            "observed": "property absent from live database",
            "effect": "epic linkage skipped; ticket resolved without a Resolution Log entry",
            "context": {"idProperty": "unique_id", "db": "…a41f9c", "epicProperty": "present"}}
# The header and entry exactly as issue-log's SKILL.md specified them before this script existed.
HEADER = """# notion-dev runtime issues

Written automatically by the notion-dev plugin when a command or skill hits
something unexpected. You do not need to run anything to produce it.

**If you are seeing this, send the whole file to whoever maintains the plugin.**
It contains identifiers only — no ticket titles, bodies, diffs, or user details.

This records what the plugin noticed and had the opportunity to record. It is
not a complete account of everything that went wrong: a run killed mid-flight
leaves nothing behind to record its own death. A short file is not evidence of
a healthy run.
"""
ENTRY = """## missing-property:parentTaskProperty
**Kind**: degraded · **Occurrences**: 1
**First seen**: 2026-08-02T14:32Z (notion-dev 0.9.0)
**Last seen**: 2026-08-02T14:32Z (notion-dev 0.9.0)
**Where**: /notion-dev:ticket → epic-update step 1
**Expected**: `parentTaskProperty` "Parent task" present, self-referential relation
**Observed**: property absent from live database
**Effect**: epic linkage skipped; ticket resolved without a Resolution Log entry
**Context**: idProperty=unique_id · db=…a41f9c · epicProperty=present
"""
SIG = "missing-property:parentTaskProperty"
WHERE = "/notion-dev:ticket → epic-update step 1"


class Repo(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="notion-issue-log-")
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name).resolve() / "p"
        self.project.mkdir()
        subprocess.run(["git", "-C", str(self.project), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.project), "-c", "user.name=t", "-c", "user.email=t@t",
                        "commit", "-q", "--allow-empty", "-m", "base"], check=True)
        self.log = self.project / ".claude/notion-dev/notion-dev-issues.md"

    def record(self, signature=SIG, evidence=None, now="2026-08-02T14:32Z", version="0.9.0", **kw):
        return issue_log.record(self.project, signature, kw.pop("kind", "degraded"), kw.pop("where", WHERE),
                                EVIDENCE if evidence is None else evidence, now=now, version=version, **kw)

    def text(self):
        return self.log.read_bytes().decode("utf-8")


class WriteTests(Repo):
    def test_first_write_creates_header_entry_and_gitignore(self):
        result = self.record()
        self.assertEqual((result["recorded"], result["occurrences"]), ("created", 1))
        self.assertEqual(self.text(), HEADER + "\n" + ENTRY)
        self.assertEqual((self.project / ".claude/notion-dev/.gitignore").read_text(encoding="utf-8"), "*\n")
        self.assertNotIn(b"\r", self.log.read_bytes())

    def test_repeat_changes_only_last_seen_and_occurrences(self):
        self.record()
        before = self.text()
        changed = dict(EVIDENCE, observed="something else entirely")
        result = self.record(evidence=changed, now="2026-08-05T09:11Z", version="1.0.0", kind="failed")
        self.assertEqual((result["recorded"], result["occurrences"]), ("incremented", 2))
        expected = before.replace("**Occurrences**: 1", "**Occurrences**: 2").replace(
            "**Last seen**: 2026-08-02T14:32Z (notion-dev 0.9.0)", "**Last seen**: 2026-08-05T09:11Z (notion-dev 1.0.0)")
        self.assertEqual(self.text(), expected)

    def test_a_new_signature_appends_after_a_blank_line(self):
        self.record()
        self.record("mcp-unavailable:notion", evidence={"expected": "the notion MCP server answers",
                                                        "observed": "server not registered", "effect": "aborted"},
                    kind="failed", where="/notion-dev:ticket Phase 1")
        text = self.text()
        self.assertTrue(text.startswith(HEADER + "\n" + ENTRY + "\n## mcp-unavailable:notion\n"))
        self.assertIn("**Context**: none\n", text)

    def test_duplicate_headings_update_the_last_and_never_add_a_third(self):
        self.record()
        second = ENTRY.replace("**Occurrences**: 1", "**Occurrences**: 5")
        with self.log.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write("\n" + second)
        self.record(now="2026-09-01T00:00Z")
        text = self.text()
        self.assertEqual(text.count("## " + SIG + "\n"), 2)
        first, last = text.split("## " + SIG + "\n")[1:]
        self.assertIn("**Occurrences**: 1", first)
        self.assertIn("**Occurrences**: 6", last)
        self.assertIn("**Last seen**: 2026-09-01T00:00Z", last)

    def test_a_signature_prefix_is_not_a_match(self):
        self.record("mcp-unavailable:notion-never-registered", kind="failed")
        result = self.record("mcp-unavailable:notion", kind="failed")
        self.assertEqual(result["recorded"], "appended")

    def test_note_lands_in_its_own_section_and_still_increments(self):
        self.record()
        self.record("mcp-unavailable:notion", kind="failed")
        note = "**Recurrence, 2026-08-09.** A second consumer of the same defect.\n\n### Detail\nwider window"
        result = self.record(now="2026-08-09T00:00Z", note=note)
        self.assertEqual(result["occurrences"], 2)
        text = self.text()
        own, other = text.split("## mcp-unavailable:notion\n")
        self.assertIn("**Recurrence, 2026-08-09.**", own)
        self.assertIn("### Detail\nwider window\n", own)
        self.assertNotIn("Recurrence", other)
        self.assertTrue(own.endswith("wider window\n\n"))

    def test_note_never_starts_a_depth_two_heading(self):
        self.record()
        with self.assertRaisesRegex(Invalid, "depth-two heading"):
            self.record(note="text\n## Implementation was skipped")

    def test_multiline_evidence_is_refused(self):
        with self.assertRaisesRegex(Invalid, "one line"):
            self.record(evidence=dict(EVIDENCE, effect="skipped the\n## Tasks section"))
        self.assertFalse(self.log.exists())

    def test_crlf_file_keeps_every_other_byte(self):
        self.record()
        crlf = self.log.read_bytes().replace(b"\n", b"\r\n")
        self.log.write_bytes(crlf)
        self.record(now="2026-08-03T00:00Z")
        expected = crlf.replace(b"**Occurrences**: 1", b"**Occurrences**: 2").replace(
            b"**Last seen**: 2026-08-02T14:32Z", b"**Last seen**: 2026-08-03T00:00Z")
        self.assertEqual(self.log.read_bytes(), expected)

    def test_unparsable_section_falls_back_to_append(self):
        self.log.parent.mkdir(parents=True)
        # Bytes, not write_text: on Windows text mode would write CRLF and the append follows it.
        self.log.write_bytes((HEADER + "\n## " + SIG + "\nhand-edited, no fields\n").encode("utf-8"))
        result = self.record()
        self.assertEqual(result["recorded"], "appended")
        self.assertTrue(self.text().endswith("hand-edited, no fields\n\n" + ENTRY))

    def test_worktree_writes_to_the_primary(self):
        tree = Path(self.temp.name).resolve() / "wt"
        subprocess.run(["git", "-C", str(self.project), "worktree", "add", "-q", str(tree)], check=True)
        issue_log.record(tree, SIG, "degraded", WHERE, EVIDENCE, now="2026-08-02T14:32Z", version="0.9.0")
        self.assertEqual(self.text(), HEADER + "\n" + ENTRY)
        self.assertFalse((tree / ".claude/notion-dev/notion-dev-issues.md").exists())

    def test_version_defaults_to_the_manifest(self):
        manifest = json.loads((ROOT / "plugins/notion-dev/.claude-plugin/plugin.json").read_text(encoding="utf-8"))
        self.record(version=None)
        self.assertIn("(notion-dev " + manifest["version"] + ")", self.text())


class LockTests(Repo):
    def test_concurrent_records_keep_every_entry(self):
        import threading, time
        self.record()
        original = issue_log.write_atomic

        def slow(path, data):
            time.sleep(0.3)                      # widen the read/replace window
            original(path, data)
        issue_log.write_atomic = slow
        self.addCleanup(setattr, issue_log, "write_atomic", original)
        threads = [threading.Thread(target=self.record, args=(sig,))
                   for sig in ("mcp-unavailable:notion", "abort:project-scope")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for sig in (SIG, "mcp-unavailable:notion", "abort:project-scope"):
            self.assertIn("## " + sig + "\n", self.text())
        self.assertFalse((self.log.parent / issue_log.LOCK_NAME).exists())

    def test_a_held_lock_times_out_and_a_stale_one_is_broken(self):
        self.record()
        lock = self.log.parent / issue_log.LOCK_NAME
        lock.mkdir()
        self.addCleanup(lambda: lock.exists() and lock.rmdir())
        wait, stale = issue_log.LOCK_WAIT, issue_log.LOCK_STALE
        self.addCleanup(setattr, issue_log, "LOCK_WAIT", wait)
        self.addCleanup(setattr, issue_log, "LOCK_STALE", stale)
        issue_log.LOCK_WAIT, issue_log.LOCK_STALE = 0.2, 3600
        with self.assertRaisesRegex(Invalid, "issue log is locked"):
            self.record("abort:project-scope")
        issue_log.LOCK_STALE = 0                 # the held lock is now older than the stale bound
        self.assertEqual(self.record("abort:project-scope")["recorded"], "appended")
        self.assertFalse(lock.exists())


class ValidationTests(Repo):
    def refused(self, field, value):
        with self.assertRaises(Invalid) as caught:
            self.record(evidence=dict(EVIDENCE, **{field: value}))
        self.assertFalse(self.log.exists())
        return str(caught.exception)

    def test_issue_log_refuses_email(self):
        self.assertIn("email", self.refused("observed", "rejected for someone@example.com"))

    def test_refuses_each_forbidden_pattern(self):
        cases = {"url": "object_not_found at https://api.notion.com/v1/pages",
                 "absolute-path": "could not read /home/user/repo/.claude",
                 "windows-path": "could not read C:\\Users\\x\\repo",
                 "uuid": "page 1c2b3a4d-5e6f-4a1b-9c8d-7e6f5a4b3c2d not found",
                 "notion-id": "page 1c2b3a4d5e6f4a1b9c8d7e6f5a4b3c2d not found",
                 "slack-id": "posted to channel C04ABCD1234"}
        for pattern, value in cases.items():
            with self.subTest(pattern=pattern):
                self.assertIn(pattern, self.refused("observed", value))

    def test_context_values_and_where_are_screened(self):
        self.assertIn("email", self.refused("context", {"assigneeProperty": "a@b.io"}))
        with self.assertRaisesRegex(Invalid, "url"):
            self.record(where="https://x.example/ticket")

    def test_scheme_less_urls_are_refused(self):
        for value in ("page notion.so/abc123 not found", "see github.com/org/repo/pull/5",
                      "fetched api.notion.com/v1/pages", "posted in myteam.slack.com/archives/x",
                      "see docs.rs/serde", "install from bun.sh/docs", "called api.foo.md/v1"):
            with self.subTest(value=value):
                self.assertIn("url", self.refused("observed", value))

    def test_source_file_name_before_a_slash_is_not_a_host(self):
        for value in ("node.js/npm mismatch", "README.md/notes", "config.json/key absent",
                      "test_issue_log.py/case failed"):
            with self.subTest(value=value):
                self.record(evidence=dict(EVIDENCE, observed=value))

    def test_routine_text_passes(self):
        self.record(evidence=dict(EVIDENCE, observed="object_not_found: requested resource not found; see `## Tasks`, present/absent"))
        self.assertTrue(self.log.exists())

    def test_plugin_relative_paths_pass(self):
        for value in ("read skills/x/y.md first", "ran ${CLAUDE_PLUGIN_ROOT}/scripts/issue_log.py",
                      "wrote .claude/notion-dev/notion-dev-issues.md", "references/config.md and workflow.py verify"):
            with self.subTest(value=value):
                self.record(evidence=dict(EVIDENCE, effect=value))

    def test_closed_vocabularies(self):
        with self.assertRaisesRegex(Invalid, "kind"):
            self.record(kind="mcp-unavailable")
        with self.assertRaisesRegex(Invalid, "signature"):
            self.record("mcp-unavailable:notion [never registered]")
        with self.assertRaisesRegex(Invalid, "context key"):
            self.record(evidence=dict(EVIDENCE, context={"title": "x"}))
        with self.assertRaisesRegex(Invalid, "expected"):
            self.record(evidence={"observed": "x", "effect": "y"})


class CliTests(Repo):
    def run_cli(self, evidence, *extra):
        path = Path(self.temp.name) / "evidence.json"
        path.write_text(json.dumps(evidence), encoding="utf-8")
        return subprocess.run([sys.executable, str(SCRIPT), "record", "--project", str(self.project),
                               "--signature", SIG, "--kind", "degraded", "--where", WHERE,
                               "--evidence-file", str(path), *extra],
                              capture_output=True, encoding="utf-8")

    def test_cli_records_and_prints_json(self):
        done = self.run_cli(EVIDENCE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["occurrences"], 1)
        self.assertTrue(self.text().startswith(HEADER))

    def test_cli_refusal_exits_2_naming_the_pattern(self):
        done = self.run_cli(dict(EVIDENCE, observed="mail x@y.com"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("email", json.loads(done.stderr)["error"])
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
