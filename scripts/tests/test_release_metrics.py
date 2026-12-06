"""release-metrics.py on a synthetic transcript and ledger (no client data)."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("release_metrics", ROOT / "scripts/analysis/release-metrics.py")
rm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rm)


def usage(i, model, inp, read, create, day="2026-12-02"):
    return {"type": "assistant", "timestamp": day + "T10:00:00Z",
            "message": {"id": "m%d" % i, "model": model,
                        "usage": {"input_tokens": inp, "cache_read_input_tokens": read,
                                  "cache_creation_input_tokens": create}}}


def said(text):
    return {"type": "user", "timestamp": "2026-12-02T09:00:00Z", "message": {"content": text}}


def jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\nnot json\n", encoding="utf-8")


def state(run, ticket, workers, day="2026-12-02"):
    run.mkdir(parents=True)
    events = [{"seq": 1, "kind": "run_started", "utc": day + "T08:00:00+00:00"}]
    (run / "state.json").write_text(json.dumps({"ticket": ticket, "events": events, "workers": workers}),
                                    encoding="utf-8")


class ReleaseMetrics(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.transcripts = self.tmp / "transcripts"
        jsonl(self.transcripts / "s.jsonl", [
            said("run ABC-7 now; UTF-8, SHA-256 and EIP-2935 are not tickets, nor UTF-16 nor SHA-512"),
            usage(1, "claude-opus-4", 10, 90, 0),
            usage(2, "claude-sonnet-4", 5, 195, 0),
            usage(2, "claude-sonnet-4", 5, 195, 0),               # duplicate id: one request
            usage(3, "claude-opus-4", 1, 0, 0, day="2026-11-01"),  # before --since
        ])
        self.key_re = rm.key_pattern("ABC")
        finding = {"findings": [{"blocking": True}]}
        runtime = self.tmp / ".claude/notion-dev/runtime"
        state(runtime / "r1", "ABC-7", {
            "w1": {"role": "completeness", "result": {"code_review": finding}},
            "w2": {"role": "completeness", "result": {"code_review": finding}},
            "w3": {"role": "scout"}})
        state(runtime / "r0", "ABC-7", {"w1": {"role": "completeness"}}, day="2026-11-01")  # before --since
        self.usage = rm.ticket_usage([str(self.transcripts / "s.jsonl")], "2026-12-01", self.key_re)

    def test_usage_per_ticket(self):
        self.assertEqual(self.usage["ABC-7"], {"input": 300, "opus": 100, "requests": 2, "peak": 200})

    def test_default_pattern_needs_the_configured_prefix(self):
        self.assertEqual(self.key_re.findall("UTF-8 SHA-256 EIP-2935 XABC-1 ABC-12 (ABC-3)"), ["ABC-12", "ABC-3"])
        (self.tmp / ".claude/notion-dev.config.json").write_text(json.dumps({"project": {"key": "ABC"}}),
                                                                encoding="utf-8")
        self.assertEqual(rm.configured_prefix(self.tmp), "ABC")
        self.assertIsNone(rm.configured_prefix(self.transcripts))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            rm.main(["--transcripts", str(self.transcripts / "*.jsonl"), "--project", str(self.transcripts),
                     "--since", "2026-12-01"])                     # no prefix configured or given

    def test_result_file_names_the_ticket_and_subagents_count_under_it(self):
        # The session names ABC-7 most, but its result says it ran ABC-9: the result wins.
        jsonl(self.transcripts / "sess-b.jsonl", [said("ABC-7 ABC-7 then ABC-9"), usage(10, "claude-sonnet-4", 100, 0, 0)])
        jsonl(self.transcripts / "sess-b/subagents/agent-1.jsonl",
              [said("review ABC-7"), usage(11, "claude-opus-4", 400, 0, 0)])
        results = self.tmp / ".claude/notion-dev/results"
        results.mkdir(parents=True)
        (results / "sess-b.json").write_text(json.dumps({"session": "sess-b", "ticket": "ABC-9"}), encoding="utf-8")
        paths = sorted(str(p) for p in self.transcripts.rglob("*.jsonl"))   # a glob may list subagents too
        found = rm.ticket_usage(paths, "2026-12-01", self.key_re, project=self.tmp)
        self.assertEqual(found["ABC-9"], {"input": 500, "opus": 400, "requests": 2, "peak": 400})
        self.assertEqual(found["ABC-7"], {"input": 300, "opus": 100, "requests": 2, "peak": 200})

    def test_ledger_rounds_inside_since(self):
        self.assertEqual(rm.ledger_rounds(self.tmp, "2026-12-01"), {"ABC-7": (2, 1)})
        self.assertEqual(rm.ledger_rounds(self.tmp, "2026-10-01"), {"ABC-7": (3, 1)})

    def test_gh_runs_in_the_project(self):
        calls = []
        def run(cmd, cwd=None):
            calls.append((cmd[0], cwd))
            return 0, json.dumps({"notes": []}) if cmd[0] != "gh" else json.dumps(
                [{"number": 9, "title": "chore: UTF-8 fix", "headRefName": "chore/utf8"}])
        with patch.object(rm, "_run", run):
            merged, notes = rm.ticketless(self.tmp, "2026-12-01", self.key_re)
        self.assertIn(("gh", str(self.tmp)), calls)
        self.assertEqual(merged, ["PR #9 merged without a ticket: chore: UTF-8 fix"])

    def test_render(self):
        text = rm.render(self.usage, rm.ledger_rounds(self.tmp, "2026-12-01"), ["PR #9 merged without a ticket: x"], [])
        self.assertIn("| ABC-7 | 300 | 33.3% | 2 | 200 | 2 | 1 |", text)
        self.assertIn("PRs merged without a ticket: 1", text)


if __name__ == "__main__":
    unittest.main()
