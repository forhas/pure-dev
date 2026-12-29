"""cs's issue log, CS_HOME/issues.md: one section per signature, read by the feedback-harvest skill.

The section format is the one notion-dev writes into its own log, so one harvest reads both. Nothing
here raises: a failure to record must not become a second failure. No prompt, reply or summary text
is ever recorded; the paths, addresses and
ids it recognises in an error message are removed first.
"""
import json
import os
import re
import sys
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

from cs_tool import store

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 300
HEADER = """# cs runtime issues

Written by the cs plugin when something fails, and by `cs report`. The feedback-harvest skill of
pure-dev reads this file and removes the sections it has dealt with.
"""
REDACT = (
    (re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://\S+|\bwww\.\S+"), "<url>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
    # A link without a scheme: a host of three labels, or of two that is not a source file's name.
    (re.compile(r"(?<![\w.-])(?:(?:[\w-]+\.){2,}[A-Za-z]{2,}|[\w-]+\.(?:com|org|net|io|so|dev|app|ai|co))/\S*"), "<url>"),
    (re.compile(r"\b(?=[A-Z0-9]*[0-9])[UWCGDBT][A-Z0-9]{8,10}\b"), "<id>"),
    # A quoted path may hold spaces.
    (re.compile(r"(['\"])(?:[A-Za-z]:[\\/]|\\\\|~?/)[^'\"]*\1"), "<path>"),
    # A user folder's name may hold a space, at the end of a path too.
    (re.compile(r"(?i)(?:\b[A-Za-z]:|(?<![\w.<-])~?)[\\/](?:users|home)[\\/][^\\/'\"():]+"), "<path>"),
    # Folders may hold spaces: everything up to the last separator goes, then the last name.
    (re.compile(r"(?:\b[A-Za-z]:|\\\\|<path>|(?<![\w.<-])~?(?=/[^\s/'\"()]+/))(?:[\\/][^\\/'\"():]{0,60}(?=[\\/]))*[\\/]?[^\s'\"()]*"), "<path>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b(?::\d+)?|\b(?:[\w-]+\.)+(?!(?:py|js|md|json|html):)[A-Za-z]{2,}:\d+\b"), "<host>"),
    (re.compile(r"\b(?:req|org|msg|user|acct|sess|key|sk)[_-][A-Za-z0-9_-]{8,}"), "<id>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b|\b[0-9a-fA-F]{32}\b"), "<id>"),
)
_seen = set()  # the window server would otherwise count one fault at every poll


def path() -> Path:
    return store.home() / "issues.md"


def clean(text) -> str:
    text = " ".join(str(text).split())
    for pattern, placeholder in REDACT:
        text = pattern.sub(placeholder, text)
    return text[:LIMIT] or "-"


def slug(text) -> str:
    """A signature subject from a fixed reason: its words up to the first detail."""
    words = re.findall(r"[a-z0-9]+", re.split(r"[:(,;]", str(text).lower())[0])
    return "-".join(words[:6]) or "unknown"


def version() -> str:
    try:
        return str(json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"


def describe(error) -> str:
    """The type and the frames inside cs. Never the message: it can quote the owner's text."""
    frames = ["%s:%d" % (Path(f.filename).name, f.lineno) for f in traceback.extract_tb(error.__traceback__)
              if Path(f.filename).resolve().is_relative_to(ROOT)]
    return "%s at %s" % (type(error).__name__, " < ".join(reversed(frames[-4:])) or "outside cs")


def crash(where, error, effect) -> None:
    record("crash:%s-%s" % (where, type(error).__name__), "failed", where, "no unhandled error",
           describe(error), effect)


def record(signature, kind, where, expected, observed, effect) -> bool:
    """Append the signature's section, or count a repeat. Once per process per observation."""
    try:
        observed = clean(observed)
        key = (str(path()), signature, observed)
        if key in _seen and _present(signature):
            return True
        store.home().mkdir(parents=True, exist_ok=True)
        stamp = "%s (cs %s)" % (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), version())
        with store._lock(path().with_suffix(".lock")):
            try:
                text = path().read_text(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                text = HEADER
            text = _counted(text, signature, stamp) or text.rstrip("\n") + "\n\n" + "".join(line + "\n" for line in (
                "## " + signature,
                "**Kind**: %s · **Occurrences**: 1" % kind,
                "**First seen**: " + stamp,
                "**Last seen**: " + stamp,
                "**Where**: " + where,
                "**Expected**: " + clean(expected),
                "**Observed**: " + observed,
                "**Effect**: " + clean(effect),
                "**Context**: platform=%s · python=%d.%d" % ((_platform(),) + sys.version_info[:2])))
            temporary = path().with_suffix(".tmp")
            temporary.write_text(text, encoding="utf-8", newline="\n")
            store._retry(lambda: os.replace(temporary, path()))
        _seen.add(key)
        return True
    except Exception:
        return False


def _present(signature) -> bool:
    """A harvest removes a section it handled: a recurrence after that must be written again."""
    try:
        return "\n## %s\n" % signature in path().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _counted(text, signature, stamp):
    """text with the signature's Occurrences and Last seen moved on, or None if it has no section."""
    match = re.search(r"^## %s\n(?:(?!## [^\s:]+:\S+$).*\n)*" % re.escape(signature), text, re.M)
    if not match:
        return None
    section, counted = re.subn(r"(\*\*Occurrences\*\*: )(\d+)", lambda m: m[1] + str(int(m[2]) + 1), match[0], 1)
    section, seen = re.subn(r"(?m)^(\*\*Last seen\*\*: ).*$", lambda m: m[1] + stamp, section, 1)
    return text[:match.start()] + section + text[match.end():] if counted and seen else None


def _platform() -> str:
    from cs_tool import opener  # it imports this module
    return opener.platform()


def report(text) -> bool:
    """The owner's own words about something cs did wrong. Each report is its own section."""
    # The random part: a Windows clock ticks in milliseconds, so two reports can share a time.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return record("report:%s-%s" % (stamp, uuid.uuid4().hex[:6]), "unexpected", "cs report", "what the owner expected", text,
                  "the owner reported it")
