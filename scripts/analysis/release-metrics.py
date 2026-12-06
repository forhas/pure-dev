#!/usr/bin/env python3
"""Per-ticket release metrics, to compare a notion-dev release with the spec 3 baseline.

Usage:  python3 release-metrics.py --transcripts '<glob>' --project <repo> --since YYYY-MM-DD

Transcripts: the usage fields of assistant records, counted the way bucket-context.py walks a
session (one pass over JSONL, bookkeeping skipped, no content emitted). A request is one
assistant message id; its input is input + cache-read + cache-creation tokens, and the peak
context is the largest single request. A transcript belongs to the ticket key it names most
often in its user turns (--ticket-pattern overrides the key regex).
Ledger: `<repo>/.claude/notion-dev/runtime/*/state.json`. Review rounds are the completeness
workers of a ticket; "later-round findings" counts findings those workers reported after the
first round, a proxy for fix-induced findings (the ledger carries no such flag).
Ticketless merges: `workflow.py catch-up` notes plus merged PRs from `gh` whose title and
branch name no ticket key.
Standard library only, Python 3.8. Prints markdown; savings claims stay with the reader.
"""
import argparse
import glob
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from collections import Counter, defaultdict

DEFAULT_KEY = r"\b[A-Z][A-Z0-9]+-\d+\b"
HERE = Path(__file__).resolve().parent
WORKFLOW = HERE.parents[1] /"plugins/notion-dev/scripts/workflow.py"


def read_transcript(path, since, key_re):
    """(ticket key or None, requests: list of (model, input_tokens))."""
    seen, requests, keys = set(), [], Counter()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or (rec.get("timestamp") or "9999")[:10] < since:
                continue
            msg = rec.get("message") or {}
            if rec.get("type") == "user":
                content = msg.get("content")
                if isinstance(content, list):
                    content = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
                keys.update(key_re.findall(content if isinstance(content, str) else ""))
            elif rec.get("type") == "assistant" and isinstance(msg.get("usage"), dict):
                ident = msg.get("id") or rec.get("requestId") or rec.get("uuid")
                if ident in seen:
                    continue
                seen.add(ident)
                u = msg["usage"]
                tokens = sum(int(u.get(k) or 0) for k in
                             ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                requests.append((msg.get("model") or "", tokens))
    return (keys.most_common(1)[0][0] if keys else None), requests


def ticket_usage(paths, since, key_re):
    tickets = defaultdict(lambda: {"input": 0, "opus": 0, "requests": 0, "peak": 0})
    for path in paths:
        key, requests = read_transcript(path, since, key_re)
        if key is None or not requests:
            continue
        row = tickets[key]
        for model, tokens in requests:
            row["input"] += tokens
            row["opus"] += tokens if "opus" in model.lower() else 0
            row["requests"] += 1
            row["peak"] = max(row["peak"], tokens)
    return tickets


def ledger_rounds(project):
    """ticket -> (review rounds, later-round findings), from the runtime state files."""
    found = {}
    for path in sorted(Path(project).glob(".claude/notion-dev/runtime/*/state.json")):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            workers = [w for w in state["workers"].values() if w.get("role") == "completeness"]
            ticket = state["ticket"]
        except (OSError, ValueError, KeyError, AttributeError):
            continue
        rounds, later = found.get(ticket, (0, 0))
        for i, w in enumerate(workers):
            result = w.get("result") or {}
            count = sum(len((result.get(name) or {}).get("findings", []))
                        for name in ("code_review", "correction_review"))
            later += count if i else 0
        found[ticket] = (rounds + len(workers), later)
    return found


def _run(cmd):
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return proc.returncode, proc.stdout.decode("utf-8")
    except OSError as exc:
        return 1, str(exc)


def ticketless(project, since, key_re):
    lines, notes = [], []
    code, out = _run([sys.executable, str(WORKFLOW), "catch-up", "--project", str(project)])
    if code:
        notes.append("catch-up unavailable")
    else:
        try:
            lines += [n for n in json.loads(out).get("notes", []) if "without a ticket" in n]
        except ValueError:
            notes.append("catch-up output unreadable")
    code, out = _run(["gh", "pr", "list", "--state", "merged", "--search", "merged:>=" + since,
                      "--json", "number,title,headRefName", "--limit", "200"])
    if code:
        notes.append("gh unavailable")
    else:
        try:
            for pr in json.loads(out):
                if not key_re.search(pr.get("title", "") + " " + pr.get("headRefName", "")):
                    if not any("PR #%s " % pr["number"] in l for l in lines):
                        lines.append("PR #%s merged without a ticket: %s" % (pr["number"], pr.get("title", "")))
        except (ValueError, KeyError, TypeError):
            notes.append("gh output unreadable")
    return lines, notes


def render(usage, rounds, merged, notes):
    out = ["| Ticket | Input tokens | Opus share | Requests | Peak context | Review rounds | Later-round findings |",
           "|---|---|---|---|---|---|---|"]
    for key in sorted(set(usage) | set(rounds)):
        u = usage.get(key) or {"input": 0, "opus": 0, "requests": 0, "peak": 0}
        r = rounds.get(key)
        share = "%.1f%%" % (100.0 * u["opus"] / u["input"]) if u["input"] else "-"
        out.append("| %s | %s | %s | %d | %s | %s | %s |" % (
            key, format(u["input"], ","), share, u["requests"], format(u["peak"], ","),
            r[0] if r else "-", r[1] if r else "-"))
    out += ["", "PRs merged without a ticket: %d" % len(merged)]
    out += ["- " + m for m in merged] + ["- (" + n + ")" for n in notes]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--transcripts", required=True, help="glob of session .jsonl files")
    ap.add_argument("--project", required=True, help="repo root holding .claude/notion-dev")
    ap.add_argument("--since", required=True, help="YYYY-MM-DD")
    ap.add_argument("--ticket-pattern", default=DEFAULT_KEY)
    args = ap.parse_args(argv)
    key_re = re.compile(args.ticket_pattern)
    usage = ticket_usage(sorted(glob.glob(os.path.expanduser(args.transcripts))), args.since, key_re)
    merged, notes = ticketless(args.project, args.since, key_re)
    sys.stdout.write(render(usage, ledger_rounds(args.project), merged, notes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
