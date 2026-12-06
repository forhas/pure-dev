#!/usr/bin/env python3
"""The issue-log write procedure (spec §5.10): one call appends a new entry or counts a repeat.

The judgment stays with the model and `notion-dev:issue-log`: whether a condition is logged at
all, which signature names it, which `Kind` applies, and what the evidence says. This script owns
the mechanics the skill used to describe: the file in the PRIMARY checkout's
`.claude/notion-dev/notion-dev-issues.md` (self-ignoring directory), the header written once, the
entry format, dedup on the exact `## <signature>` heading (the LAST of duplicates, never a third),
and on a repeat only `Last seen` and `Occurrences` change. Entries stay byte-compatible with the
logs clients already hold, because feedback-harvest reads them.

Evidence that matches a forbidden pattern (emails, URLs, absolute paths, UUIDs, Notion/Slack ids)
is refused with exit 2 naming the pattern; nothing is written.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from runtime import Invalid, require

LOG_NAME = "notion-dev-issues.md"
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
KINDS = ("failed", "degraded", "unexpected")
CONTEXT_KEYS = ("idProperty", "epicProperty", "phaseProperty", "stepProperty", "epicMarkerProperty",
                "parentTaskProperty", "assigneeProperty", "prProperty", "creationDateProperty",
                "statusProperty", "typeProperty", "flow", "reviewer", "db")
SIGNATURE = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*:[A-Za-z0-9_][A-Za-z0-9_-]*")
# A section ends at the next SIGNATURE heading (colon, no spaces), the boundary feedback-harvest uses.
BOUNDARY = re.compile(r"## [^\s:]+:\S+\s*")
OCCURRENCES = re.compile(r"(\*\*Kind\*\*: .* · \*\*Occurrences\*\*: )(\d+)(\s*)")
LAST_SEEN = re.compile(r"(\*\*Last seen\*\*: )(.*?)(\s*)")
# File extensions that read as a TLD before a `/` in evidence but name a file, not a host.
# `rs` and `sh` stay out: docs.rs/ and bun.sh/ are real hosts.
SOURCE_EXTENSIONS = (r"(?:md|js|mjs|cjs|ts|tsx|jsx|py|json|ya?ml|toml|txt|cfg|ini|lock|css|html|go|"
                     r"rb|java|kt|sql|csv|xml)")
FORBIDDEN = (
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    # A scheme, `www.`, or a scheme-less host with a TLD followed by `/` (`notion.so/abc`,
    # `github.com/org/repo`, `team.slack.com/archives`, `bun.sh/docs`). A plugin-relative path
    # (`skills/x/y.md`) has no dot before its first `/`. A single-label name whose "TLD" is a
    # common source-file extension (`node.js/npm`, `README.md/notes`) is a file name, so it passes;
    # with two or more labels (`api.foo.md/v1`) it is a host whatever the extension.
    ("url", re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://|\bwww\.[A-Za-z0-9-]+\.|"
                       r"\b(?:[A-Za-z0-9-]+\.){2,}[A-Za-z]{2,}/|"
                       r"(?<![\w.-])[A-Za-z0-9-]+\.(?!" + SOURCE_EXTENSIONS + r"/)[A-Za-z]{2,}/")),
    ("absolute-path", re.compile(r"(?:^|[\s(\[`'\"=:])~?(?:/[^\s/`'\")\]]+){2,}")),
    ("windows-path", re.compile(r"\b[A-Za-z]:[\\/]|\\\\[^\\\s]+\\")),
    ("uuid", re.compile(r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b")),
    ("notion-id", re.compile(r"\b[0-9A-Fa-f]{32}\b")),
    ("slack-id", re.compile(r"\b(?=[A-Z0-9]*[0-9])[UWCGDB][A-Z0-9]{8,10}\b")),
)


def plugin_version():
    """The version in the plugin manifest at write time; never a hardcoded copy."""
    manifest = Path(__file__).resolve().parent.parent / ".claude-plugin" / "plugin.json"
    try:
        return str(json.loads(manifest.read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"


def screen(field, value):
    """Refuse a value that carries a forbidden pattern, naming the pattern and the field."""
    for name, pattern in FORBIDDEN:
        if pattern.search(value):
            raise Invalid("evidence refused: " + name + " in " + field + "; strip it to the shape and record again")


def one_line(field, value):
    require(isinstance(value, str) and value.strip(), field + " must be a non-empty string")
    require("\n" not in value and "\r" not in value,
            field + " must be one line: a wrapped line could begin a `## ` section boundary")
    screen(field, value)
    return value.strip()


def render_context(context):
    if context in (None, "none", {}):
        return "none"
    require(isinstance(context, dict), "context must be an object of permitted keys, or omitted")
    pairs = []
    for key, value in context.items():
        require(key in CONTEXT_KEYS, "context key " + repr(key) + " is not permitted; use only " + ", ".join(CONTEXT_KEYS))
        value = one_line("context." + key, value)
        require(" · " not in value, "context." + key + " must not contain the ` · ` separator")
        pairs.append(key + "=" + value)
    return " · ".join(pairs)


def render_note(note):
    require(isinstance(note, str) and note.strip(), "the note must be non-empty text")
    lines = note.replace("\r\n", "\n").strip("\n").split("\n")
    for line in lines:
        require(not re.match(r"#{1,2}\s", line),
                "a note line may not begin a depth-one or depth-two heading: use a bolded lead-in or ### or deeper")
    screen("note", note)
    return lines


def entry(signature, kind, where, evidence, stamp):
    return "".join(line + "\n" for line in (
        "## " + signature,
        "**Kind**: " + kind + " · **Occurrences**: 1",
        "**First seen**: " + stamp,
        "**Last seen**: " + stamp,
        "**Where**: " + where,
        "**Expected**: " + evidence["expected"],
        "**Observed**: " + evidence["observed"],
        "**Effect**: " + evidence["effect"],
        "**Context**: " + evidence["context"]))


def validate(signature, kind, where, evidence):
    require(isinstance(signature, str) and SIGNATURE.fullmatch(signature),
            "signature must be <class>:<subject>, kebab-case class, no spaces: " + repr(signature))
    screen("signature", signature)
    require(kind in KINDS, "kind must be one of " + "/".join(KINDS) + " (did the run continue?), not the signature's class")
    where = one_line("where", where)
    require(isinstance(evidence, dict), "evidence must be a JSON object with expected, observed, effect, context")
    clean = {field: one_line(field, evidence.get(field)) for field in ("expected", "observed", "effect")}
    clean["context"] = render_context(evidence.get("context"))
    return where, clean


def last_section(lines, signature):
    """(start, end) of the LAST section headed exactly `## <signature>`, or None."""
    heading = "## " + signature
    starts = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == heading]
    if not starts:
        return None
    start = starts[-1]
    end = next((i for i in range(start + 1, len(lines)) if BOUNDARY.fullmatch(lines[i].rstrip("\r\n"))), len(lines))
    return start, end


def increment(lines, section, stamp):
    """Bump Occurrences and rewrite Last seen in place; the new count, or None when unparsable."""
    start, end = section
    count = seen = None
    for i in range(start + 1, end):
        body = lines[i].rstrip("\r\n")
        ending = lines[i][len(body):]
        match = OCCURRENCES.fullmatch(body)
        if match and count is None:
            count = int(match.group(2)) + 1
            lines[i] = match.group(1) + str(count) + match.group(3) + ending
            continue
        match = LAST_SEEN.fullmatch(body)
        if match and seen is None:
            seen = i
            lines[i] = match.group(1) + stamp + match.group(3) + ending
    return count if count is not None and seen is not None else None


def insert_note(lines, end, note, newline):
    """Below the section's last non-blank line: a blank line, the note, and the blank separator."""
    last = end - 1
    while last > 0 and not lines[last].strip():
        last -= 1
    block = [newline] + [line + newline for line in note]
    if end < len(lines) and lines[last + 1:end] == []:
        block.append(newline)
    lines[last + 1:last + 1] = block


def write_atomic(path, data):
    fd, temporary = tempfile.mkstemp(prefix=".issue-log-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(temporary, str(path))
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


LOCK_NAME = ".issue-log.lock"
LOCK_WAIT = 10.0      # seconds to wait for another session's write
LOCK_STALE = 60.0     # a lock older than this was left by a killed writer


def take_lock(directory):
    """Serialise the whole read/modify/replace: parallel sessions share one primary-checkout log."""
    lock = directory / LOCK_NAME
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            lock.mkdir()
            return lock
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE:
                    lock.rmdir()
                    continue
            except OSError:
                continue                         # released (or broken) between the two calls
        require(time.monotonic() < deadline, "the issue log is locked by another session: " + str(lock))
        time.sleep(0.05)


def record(project, signature, kind, where, evidence, now=None, version=None, note=None):
    where, clean = validate(signature, kind, where, evidence)
    note_lines = render_note(note) if note is not None else None
    from workflow import local_dir, primary
    path = local_dir(primary(project)) / LOG_NAME
    stamp = (now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")) + \
        " (notion-dev " + (version or plugin_version()) + ")"
    fresh = entry(signature, kind, where, clean, stamp)
    lock = take_lock(path.parent)
    try:
        return update(path, signature, fresh, stamp, note_lines)
    finally:
        try:
            lock.rmdir()
        except OSError:
            pass


def update(path, signature, fresh, stamp, note_lines):
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = None
    if raw is None:
        text = HEADER + "\n" + fresh + ("\n" + "\n".join(note_lines) + "\n" if note_lines else "")
        write_atomic(path, text.encode("utf-8"))
        return {"recorded": "created", "signature": signature, "occurrences": 1, "path": str(path)}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = None                              # not parsable: append, never repair
    lines = text.splitlines(keepends=True) if text is not None else []
    newline = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    section = last_section(lines, signature) if text is not None else None
    if section is not None:
        count = increment(lines, section, stamp)
        if count is not None:
            if note_lines:
                insert_note(lines, section[1], note_lines, newline)
            write_atomic(path, "".join(lines).encode("utf-8"))
            return {"recorded": "incremented", "signature": signature, "occurrences": count, "path": str(path)}
    tail = b"" if raw.endswith(b"\n") or not raw else newline.encode("utf-8")
    addition = newline + fresh.replace("\n", newline)
    if note_lines:
        addition += newline + "".join(line + newline for line in note_lines)
    write_atomic(path, raw + tail + addition.encode("utf-8"))
    return {"recorded": "appended", "signature": signature, "occurrences": 1, "path": str(path)}


def read_text_file(path):
    require(not str(path).startswith(("/dev/fd/", "/proc/")), "use a real file, not process substitution")
    return Path(path).read_text(encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("record", help="append a new entry, or count a repeat of its signature")
    p.add_argument("--project", default=".")
    p.add_argument("--signature", required=True)
    p.add_argument("--kind", required=True, choices=KINDS)
    p.add_argument("--where", required=True)
    p.add_argument("--evidence-file", required=True,
                   help='JSON: {"expected", "observed", "effect", "context": {key: value} | omitted}')
    p.add_argument("--note-file", help="a recurrence note, appended inside this signature's own section")
    args = parser.parse_args()
    evidence = json.loads(read_text_file(args.evidence_file))
    note = read_text_file(args.note_file) if args.note_file else None
    print(json.dumps(record(args.project, args.signature, args.kind, args.where, evidence, note=note),
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
