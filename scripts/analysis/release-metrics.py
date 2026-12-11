#!/usr/bin/env python3
"""Per-ticket release metrics, to compare a notion-dev release with the spec 3 baseline.

Usage:  python3 release-metrics.py --transcripts '<glob>' --project <repo> --since YYYY-MM-DD
                                   [--key-prefix <KEY>]

Transcripts: the usage fields of assistant records, counted the way bucket-context.py walks a
session (one pass over JSONL, bookkeeping skipped, no content emitted). A request is one
assistant message id; its input is input + cache-read + cache-creation tokens, and the peak
context is the largest single request. A session's `<session>/subagents/*.jsonl` (reviewers,
scouts) count under the session's ticket. A session belongs to the `ticket` of its result file
`<repo>/.claude/notion-dev/results/<session>.json`; only without one, to the ticket key it names
most often in its user turns. A key is `<KEY>-<n>` with the --key-prefix, by default the
config's `project.key`, so `UTF-8` or `SHA-256` never reads as a ticket.
Ledger: `<repo>/.claude/notion-dev/runtime/*/state.json`, runs started on or after --since.
Review rounds are the completeness workers of a ticket; "later-round findings" counts findings
those workers reported after the first round. It is an UPPER BOUND on fix-induced findings, not
a count of them: the ledger carries no such flag, so a late finding about untouched code counts.
Ticketless merges: `workflow.py catch-up` notes plus merged PRs from `gh` (run in --project)
whose title and branch name no ticket key.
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

HERE = Path(__file__).resolve().parent
WORKFLOW = HERE.parents[1] /"plugins/notion-dev/scripts/workflow.py"


def key_pattern(prefix):
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(prefix) + r"-\d+\b")


def configured_prefix(project):
    try:
        config = json.loads((Path(project) / ".claude/notion-dev.config.json").read_text(encoding="utf-8"))
        key = (config.get("project") or {}).get("key")
    except (OSError, ValueError, AttributeError):
        return None
    return key if isinstance(key, str) and key else None


def session_ticket(project, session):
    """The `ticket` of the session's result file (result.py's path), or None."""
    path = Path(project) / ".claude/notion-dev/results" / (re.sub(r"[^A-Za-z0-9._-]", "_", session) + ".json")
    try:
        ticket = json.loads(path.read_text(encoding="utf-8-sig")).get("ticket")
    except (OSError, ValueError, AttributeError):
        return None
    return ticket if isinstance(ticket, str) and ticket else None


def read_transcript(path, since, key_re, seen=None):
    """(ticket key or None, requests: list of (model, input_tokens))."""
    seen = set() if seen is None else seen
    requests, keys = [], Counter()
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


def ticket_usage(paths, since, key_re, project=None):
    tickets = defaultdict(lambda: {"input": 0, "opus": 0, "requests": 0, "peak": 0})
    for path in paths:
        path = Path(path)
        if path.parent.name == "subagents":
            continue                               # counted with its parent session below
        seen = set()
        key, requests = read_transcript(path, since, key_re, seen)
        for sub in sorted(path.with_suffix("").glob("subagents/*.jsonl")):
            requests += read_transcript(sub, since, key_re, seen)[1]
        key = (session_ticket(project, path.stem) if project is not None else None) or key
        if key is None or not requests:
            continue
        row = tickets[key]
        for model, tokens in requests:
            row["input"] += tokens
            row["opus"] += tokens if "opus" in model.lower() else 0
            row["requests"] += 1
            row["peak"] = max(row["peak"], tokens)
    return tickets


def ledger_rounds(project, since):
    """ticket -> (review rounds, later-round findings), from runs started on or after `since`."""
    found = {}
    for path in sorted(Path(project).glob(".claude/notion-dev/runtime/*/state.json")):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            workers = [w for w in state["workers"].values() if w.get("role") == "completeness"]
            ticket = state["ticket"]
            started = str(state["events"][0]["utc"])[:10]
        except (OSError, ValueError, KeyError, AttributeError, IndexError, TypeError):
            continue
        if started < since:
            continue
        rounds, later = found.get(ticket, (0, 0))
        for i, w in enumerate(workers):
            result = w.get("result") or {}
            count = sum(len((result.get(name) or {}).get("findings", []))
                        for name in ("code_review", "correction_review"))
            later += count if i else 0
        found[ticket] = (rounds + len(workers), later)
    return found


def _run(cmd, cwd=None):
    try:
        proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return proc.returncode, proc.stdout.decode("utf-8", "replace")
    except OSError as exc:
        return 1, str(exc)


def ticketless(project, since, key_re, workflow=None):
    lines, notes = [], []
    code, out = _run([sys.executable, str(workflow or WORKFLOW), "catch-up", "--project", str(project)])
    if code:
        notes.append("catch-up unavailable")
    else:
        try:
            lines += [n for n in json.loads(out).get("notes", []) if "without a ticket" in n]
        except ValueError:
            notes.append("catch-up output unreadable")
    code, out = _run(["gh", "pr", "list", "--state", "merged", "--search", "merged:>=" + since,
                      "--json", "number,title,headRefName", "--limit", "200"], cwd=str(project))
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
    ap.add_argument("--key-prefix", help="ticket key prefix (default: the config's project.key)")
    ap.add_argument("--workflow", help="path to the plugin's scripts/workflow.py, for the ticketless-merge catch-up when this script is run outside a full checkout")
    args = ap.parse_args(argv)
    prefix = args.key_prefix or configured_prefix(args.project)
    if not prefix:
        ap.error("no project.key in " + args.project + "/.claude/notion-dev.config.json; pass --key-prefix")
    key_re = key_pattern(prefix)
    usage = ticket_usage(sorted(glob.glob(os.path.expanduser(args.transcripts))), args.since, key_re, args.project)
    merged, notes = ticketless(args.project, args.since, key_re, args.workflow)
    sys.stdout.write(render(usage, ledger_rounds(args.project, args.since), merged, notes))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    sys.exit(main())
