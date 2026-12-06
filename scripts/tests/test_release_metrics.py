"""release-metrics.py on a synthetic transcript and ledger (no client data)."""
import importlib.util
import json
from pathlib import Path
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("release_metrics", ROOT / "scripts/analysis/release-metrics.py")
rm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rm)


def usage(i, model, inp, read, create, day="2026-12-02"):
    return {"type": "assistant", "timestamp": day + "T10:00:00Z",
            "message": {"id": "m%d" % i, "model": model,
                        "usage": {"input_tokens": inp, "cache_read_input_tokens": read,
                                  "cache_creation_input_tokens": create}}}


class ReleaseMetrics(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        records = [
            {"type": "user", "timestamp": "2026-12-02T09:00:00Z", "message": {"content": "run ABC-7 now"}},
            usage(1, "claude-opus-4", 10, 90, 0),
            usage(2, "claude-sonnet-4", 5, 195, 0),
            usage(2, "claude-sonnet-4", 5, 195, 0),               # duplicate id: one request
            usage(3, "claude-opus-4", 1, 0, 0, day="2026-11-01"),  # before --since
        ]
        self.transcript = self.tmp / "s.jsonl"
        self.transcript.write_text("\n".join(json.dumps(r) for r in records) + "\nnot json\n", encoding="utf-8")
        run = self.tmp / ".claude/notion-dev/runtime/r1"
        run.mkdir(parents=True)
        finding = {"findings": [{"blocking": True}]}
        (run / "state.json").write_text(json.dumps({"ticket": "ABC-7", "workers": {
            "w1": {"role": "completeness", "result": {"code_review": finding}},
            "w2": {"role": "completeness", "result": {"code_review": finding}},
            "w3": {"role": "scout"}}}), encoding="utf-8")
        self.usage = rm.ticket_usage([str(self.transcript)], "2026-12-01", re.compile(rm.DEFAULT_KEY))

    def test_usage_per_ticket(self):
        self.assertEqual(self.usage["ABC-7"], {"input": 300, "opus": 100, "requests": 2, "peak": 200})

    def test_ledger_rounds(self):
        self.assertEqual(rm.ledger_rounds(self.tmp), {"ABC-7": (2, 1)})

    def test_render(self):
        text = rm.render(self.usage, rm.ledger_rounds(self.tmp), ["PR #9 merged without a ticket: x"], [])
        self.assertIn("| ABC-7 | 300 | 33.3% | 2 | 200 | 2 | 1 |", text)
        self.assertIn("PRs merged without a ticket: 1", text)


if __name__ == "__main__":
    unittest.main()
