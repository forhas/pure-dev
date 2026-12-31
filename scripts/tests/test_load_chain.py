"""load_chain.py: the per-phase instruction load chain, measured on a fixture plugin tree."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import load_chain

TICKET = """---
description: names `notion-dev:ghost` in frontmatter, which is never followed
---

# ticket

Read
`${CLAUDE_PLUGIN_ROOT}/references/intake.md` and follow it.
Read `${CLAUDE_PLUGIN_ROOT}/references/rare.md` only for the rare branch.
(When it applies, read `references/rare.md` too.) Read `references/sub.md` always.
Never read `${CLAUDE_PLUGIN_ROOT}/references/forbidden.md` here.
Status values are read-only; see `references/readonly.md`.
Run `/notion-dev:other` next; invoke `notion-dev:sk` to review.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" guide --stage alpha
```

Load `workflow.py guide --stage alpha` before dispatch and
`--stage beta` for review.

## 5. Record (`--phase all`)

Read `${CLAUDE_PLUGIN_ROOT}/references/record.md`.

## 6. Finish

Read `references/intake.md` again.
"""

FINALIZE = """# finalize

Read `${CLAUDE_PLUGIN_ROOT}/references/common.md` first.

1. Shared step: read `references/missing.md`.
4. **OPEN** (`--phase review|all`): check the PR.
   Then invoke `notion-dev:sk` to review.
6. (`--phase record|all`) Read `references/record.md` and run it.
"""

WORKFLOW = """import sys
TEXT = {"alpha": "alpha guide: read `references/from-guide.md`.\\n", "beta": "b" * 50 + "\\n"}
if sys.argv[1:3] != ["guide", "--stage"] or sys.argv[3] not in TEXT:
    sys.exit(2)
sys.stdout.write(TEXT[sys.argv[3]])
"""

FILES = {
    "commands/work.md": "| `start` | `run-ticket.md` |\n",
    "references/run-ticket.md": TICKET,
    "references/finish-run.md": FINALIZE,
    "references/intake.md": "Read `sub.md` next.\n",
    "references/sub.md": "sub\n",
    "references/rare.md": "rare\n" * 40,
    "references/forbidden.md": "forbidden\n" * 40,
    "references/readonly.md": "readonly\n" * 40,
    "references/record.md": "record: see `workflow.py guide --stage beta`.\n",
    "references/common.md": "common\n",
    "references/from-guide.md": "from guide\n",
    "skills/sk/SKILL.md": "Read `references/own.md` in this skill.\n",
    "skills/sk/references/own.md": "own\n",
    "skills/ghost/SKILL.md": "ghost\n",
    "skills/other/SKILL.md": "other\n",
    "scripts/workflow.py": WORKFLOW,
}


class LoadChain(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="load-chain-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name, text in FILES.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))

    def size(self, name):
        return (self.root / name).stat().st_size

    def test_build_follows_wrapped_reads_skills_and_guides(self):
        result = load_chain.measure(self.root, "build")
        self.assertEqual(result["files"], [
            "commands/work.md", "references/run-ticket.md", "references/intake.md", "references/sub.md", "skills/sk/SKILL.md",
            "workflow.py guide --stage alpha", "workflow.py guide --stage beta",
            "skills/sk/references/own.md", "references/from-guide.md"])
        expected = sum(self.size(n) for n in result["files"] if not n.startswith("workflow.py"))
        guide = len("alpha guide: read `references/from-guide.md`.\n".encode("utf-8"))
        self.assertEqual(result["sizes"]["workflow.py guide --stage alpha"], guide)
        self.assertEqual(result["sizes"]["workflow.py guide --stage beta"], 51)
        self.assertEqual(result["bytes"], expected + guide + 51)

    def test_conditional_reads_are_listed_not_counted(self):
        result = load_chain.measure(self.root, "build")
        self.assertIn("references/rare.md", result["conditional"])
        self.assertNotIn("references/rare.md", result["sizes"])
        # a parenthesised conditional sentence does not swallow the unconditional one after it
        self.assertEqual(result["via"]["references/sub.md"],
                         "references/run-ticket.md: Read `references/sub.md` always.")

    def test_never_read_read_only_and_commands_are_not_reads(self):
        result = load_chain.measure(self.root, "build")
        for name in ("references/forbidden.md", "references/readonly.md",
                     "skills/other/SKILL.md", "skills/ghost/SKILL.md"):
            self.assertNotIn(name, result["sizes"])

    def test_a_section_for_another_phase_is_skipped_and_ends_at_the_next_heading(self):
        result = load_chain.measure(self.root, "build")
        self.assertIn("references/record.md", result["other_phase"])
        self.assertNotIn("references/record.md", result["sizes"])
        self.assertEqual(result["files"].count("references/intake.md"), 1)

    def test_review_and_record_differ_by_phase_gated_list_items(self):
        review = load_chain.measure(self.root, "review")
        record = load_chain.measure(self.root, "record")
        self.assertIn("skills/sk/SKILL.md", review["sizes"])
        self.assertNotIn("references/record.md", review["sizes"])
        self.assertIn("references/record.md", record["sizes"])
        self.assertIn("workflow.py guide --stage beta", record["sizes"])
        self.assertNotIn("skills/sk/SKILL.md", record["sizes"])
        self.assertIn("skills/sk/SKILL.md", record["other_phase"])
        self.assertEqual(review["unresolved"], ["references/finish-run.md -> references/missing.md"])

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "scripts/load_chain.py"),
                               "--plugin-root", str(self.root)] + list(args),
                              capture_output=True, encoding="utf-8")

    def test_cli_budget_and_require(self):
        total = load_chain.measure(self.root, "record")["bytes"]
        done = self.run_cli("--phase", "record", "--max", str(total))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["bytes"], total)
        self.assertEqual(self.run_cli("--phase", "record", "--max", str(total - 1)).returncode, 1)
        self.assertEqual(self.run_cli("--phase", "record", "--require", "references/record.md").returncode, 0)
        missing = self.run_cli("--phase", "review", "--require", "references/record.md")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("not in the chain: references/record.md", missing.stderr)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_reading_verbs_bare_skills_and_router_operations(self):
        self.write("references/common.md", "\n".join([
            "`--phase review` also reads `references/also.md`.",
            "Follow `references/follow.md`; write the facts per the rules in `references/per.md`.",
            "Then invoke epic-update with the ticket.",
            "Through epic-doc, refresh the brief.",
            "Invoke router record with the report.",
            "Triage was decided by `notion-dev:review-and-merge` `## 2`.",
            "Record `missing-property:prProperty` via issue-log.",
            "Runs `knowledge.py touched` on each.",
            "Fetch the ticket with ticket-system first.",
            "Use router `fetchTicket` with the key.",
            "Through router `setLink`, set the link.",
            "Report why it read `false` and see `references/pastread.md`.",
            "The flag read `true` in `references/pastread2.md`.",
            "Earlier they read the list in `references/pastread3.md`.",
            "", "| read | `tableread.md` |", ""]))
        for name in ("also", "follow", "per", "tableread", "pastread", "pastread2", "pastread3"):
            self.write("references/" + name + ".md", name + "\n")
        for skill in ("epic-update", "ticket-system", "issue-log", "review-and-merge", "knowledge", "epic-doc"):
            self.write("skills/" + skill + "/SKILL.md", skill + "\n")
        self.write("skills/router/SKILL.md", "| Operation | Reference |\n|---|---|\n"
                   "| record | `rrec.md` |\n| note | `rnote.md` |\n| fetchTicket | `rfetch.md` |\n"
                   "| setStatus / setLink | `rwrite.md`, `rrules.md` |\n| setBody / setTitle | `rstyle.md` |\n")
        self.write("skills/router/references/rfetch.md", "rfetch\n")
        self.write("skills/router/references/rrec.md", "rrec\n")
        self.write("skills/router/references/rnote.md", "rnote\n")
        for name in ("rwrite", "rrules", "rstyle"):
            self.write("skills/router/references/" + name + ".md", name + "\n")
        result = load_chain.measure(self.root, "review")
        for name in ("references/also.md", "references/follow.md", "references/per.md",
                     "skills/epic-update/SKILL.md", "skills/ticket-system/SKILL.md", "skills/epic-doc/SKILL.md",
                     "skills/router/SKILL.md", "skills/router/references/rrec.md",
                     "skills/router/references/rfetch.md",
                     # an operation listed second in a multi-operation row loads every reference the row names
                     "skills/router/references/rwrite.md", "skills/router/references/rrules.md"):
            self.assertIn(name, result["sizes"])
        for name in ("skills/router/references/rnote.md", "skills/router/references/rstyle.md",
                     "skills/review-and-merge/SKILL.md",
                     "references/tableread.md", "skills/issue-log/SKILL.md", "skills/knowledge/SKILL.md",
                     "references/pastread.md", "references/pastread2.md", "references/pastread3.md"):
            self.assertNotIn(name, result["sizes"])
        # recording an issue-log signature is a failure branch, not the routine path
        self.assertIn("skills/issue-log/SKILL.md", result["conditional"])

    def test_build_is_the_larger_of_a_named_and_a_picked_ticket(self):
        self.assertEqual(load_chain.measure(self.root, "build")["entry"], ["commands/work.md", "references/run-ticket.md"])
        self.write("references/pick-ticket.md", "Read `references/big.md` first.\n")
        self.write("references/big.md", "big\n" * 250)
        result = load_chain.measure(self.root, "build")
        self.assertEqual(result["entry"], ["commands/work.md", "references/pick-ticket.md", "references/run-ticket.md"])
        self.assertIn("references/big.md", result["sizes"])
        self.assertIn("references/intake.md", result["sizes"])

    def test_failing_guide_is_unresolved_not_counted(self):
        (self.root / "references/record.md").write_text("see `workflow.py guide --stage gamma`.\n", encoding="utf-8")
        result = load_chain.measure(self.root, "record")
        self.assertEqual(result["unresolved"][-1], "workflow.py guide --stage gamma")
        self.assertNotIn("workflow.py guide --stage gamma", result["sizes"])


if __name__ == "__main__":
    unittest.main()
