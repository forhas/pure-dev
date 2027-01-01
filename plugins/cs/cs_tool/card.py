"""The project card: the provider a repository publishes, the sections cs adds, and the text form."""
import json
import os
import re
import subprocess
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from cs_tool import issues, opener, projects, topics

PROVIDER = Path(".claude", "notion-dev", "card-provider.json")
RUNS = PROVIDER.with_name("runs")
CAUSE_LENGTH = 300
TIMEOUT = 20
DUE_DAYS = 7
# A prompt becomes an argument of claude, and on Windows may pass through cmd.exe (claude.cmd): only these
# characters, at most 500, and no leading "-", which would be an option.
PROMPT = re.compile(r"[A-Za-z0-9/][A-Za-z0-9 /:._,@#=+-]{0,499}")


def has_provider(root) -> bool:
    return (Path(root) / PROVIDER).is_file()


def _linked(root) -> bool:
    """A symlink on the way to the file: git's index says nothing about where it leads."""
    return any(os.path.islink(os.path.join(str(root), *PROVIDER.parts[:n])) for n in range(1, len(PROVIDER.parts) + 1))


def _tracked(root) -> bool:
    try:
        return subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", PROVIDER.as_posix()],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=3,
                              creationflags=opener.NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def run_provider(root, since):
    """The card dict, {"error": reason}, or None if the repository publishes no card."""
    result = _run_provider(root, since)
    if result and "error" in result:
        issues.record("card:" + issues.slug(result["error"]), "failed", "card provider of " + projects.name(str(root)),
                      "a project card", result["error"], "the card is unavailable")
    return result


def _run_provider(root, since):
    if not has_provider(root):
        return None
    argv, problem = command(root, "argv")
    if problem:
        return {"error": problem}
    result, _, problem = execute(root, argv + ["--since", since, "--root", str(root)], TIMEOUT)
    if problem:
        return {"error": problem}
    if not isinstance(result, dict) or result.get("version") != 1:
        return {"error": "unsupported card version"}
    return result if _renderable(result) else {"error": "invalid card"}


def command(root, key):
    """(argv, problem): the command the provider file names under key. (None, None) if it names none."""
    if _linked(root):
        return None, "card-provider.json path contains a symlink"
    if _tracked(root):      # it names a program to run: only one written on this machine counts
        return None, "card-provider.json is tracked by git"
    try:
        info = json.loads((Path(root) / PROVIDER).read_text(encoding="utf-8-sig"))
        if info["version"] != 1:
            raise ValueError
        if key != "argv" and key not in info:
            return None, None
        argv = info[key]
        if not (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv)):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return None, "bad card-provider.json"
    if any(a.endswith(".py") and not os.path.exists(os.path.join(str(root), a)) for a in argv):
        return None, ("the provider's plugin version is gone; start a Claude Code session in %s to republish it"
                      % projects.name(str(root)))
    return argv, None


def execute(root, argv, timeout, given=subprocess.DEVNULL):
    """(parsed JSON, kind of problem, problem). `given` is the command's stdin. The problem may quote the
    command's last error line; the kind never does."""
    # Files, not pipes: a grandchild that holds a pipe open must not outlast the timeout.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            code = subprocess.run(argv, stdin=given, stdout=out, stderr=err, cwd=str(root),
                                  env=opener.clean_env(), timeout=timeout,
                                  creationflags=opener.NO_WINDOW).returncode
        except subprocess.TimeoutExpired:
            return None, "timeout", "timed out after %s s" % timeout
        except (OSError, ValueError) as e:
            return None, "not-started", "did not start (%s)" % e
        out.seek(0)
        err.seek(0)
        if code:
            lines = err.read().decode("utf-8", "replace").strip().splitlines()
            return None, "exit-code", "exit code %s%s" % (code, ": " + lines[-1][:200] if lines else "")
        try:
            return json.loads(out.read().decode("utf-8")), None, None
        except ValueError:
            return None, "invalid-json", "invalid JSON"


def request(root, body, timeout):
    """(reply, problem) of the provider's `tickets` command, which gets `body` as JSON on stdin: text by others
    never reaches a command line. (None, None): this project has no such command."""
    argv, problem = command(root, "tickets") if has_provider(root) else (None, None)
    if not argv:
        return None, problem
    with tempfile.TemporaryFile() as given:
        given.write(json.dumps(body).encode("ascii"))
        given.seek(0)
        reply, kind, problem = execute(root, argv, timeout, given)
    if problem:         # it may quote ticket text: the log gets the kind only
        issues.record("tickets:" + kind, "failed", "tickets command of the provider", "a reply", kind,
                      "the ticket list or a change of it is not known")
    return reply, problem


def runs(root) -> dict:
    """Ticket, or "coordinator-" and an epic -> {"state", "seen", "cause"}: the marks notion-dev keeps of its runs, when
    each last gave a sign of life, and why it stopped. Its facts know more, but they come together with the mail."""
    found = {}
    for path in (Path(root) / RUNS).glob("*.json"):
        try:
            mark = json.loads(path.read_text(encoding="utf-8-sig"))
            found[path.stem] = {"state": str(mark["state"]), "seen": str(mark["heartbeat"]),
                                "cause": _cause(root, mark) if mark["state"] == "stopped" else ""}
        except (OSError, ValueError, KeyError, TypeError):
            pass        # being written, or not a mark
    return found


def _cause(root, mark) -> str:
    """Why a run stopped, as one line of plain text, or "". That of an epic's run stands in the state its mark names."""
    cause = mark.get("cause")
    if not cause and isinstance(mark.get("state_path"), str):
        try:
            path = Path(mark["state_path"]).resolve()
            path.relative_to((Path(root) / RUNS.parent).resolve())       # a mark names no other file of this computer
            cause = json.loads(path.read_text(encoding="utf-8-sig"))["cause"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    text = " ".join("".join(c if c.isprintable() else " " for c in cause).split()) if isinstance(cause, str) else ""
    return text if len(text) <= CAUSE_LENGTH else text[:CAUSE_LENGTH - 1] + "\u2026"


def _renderable(result) -> bool:
    """What cs reads, has the types cs expects."""
    def rows(value, *keys):
        return isinstance(value, list) and all(
            isinstance(row, dict) and all(isinstance(row.get(k), str) for k in keys) for row in value)

    return rows(result.get("sections"), "title") and rows(result.get("actions"), "label", "prompt") and all(
        PROMPT.fullmatch(a["prompt"]) for a in result["actions"]) and all(
        rows(s.get("lines"), "text", "tag") and isinstance(s.get("note", ""), str) for s in result["sections"])


def cs_sections(project, since, records, today=None) -> list:
    """Due and Closed topics come from cs's own records, not from the provider."""
    today = today or date.today()
    last = datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp()
    mine = [r for r in records if projects.of(r) == project]
    due = sorted((r for r in mine if r["state"] == "open" and r["due"]
                  and r["due"] <= (today + timedelta(DUE_DAYS)).isoformat()), key=lambda r: r["due"])
    closed = sorted((r for r in mine if r["state"] == "done" and r["closed_at"] >= last),
                    key=lambda r: r["closed_at"], reverse=True)
    sections = [
        ("Due", [{"text": "%s · %s" % (v["due_mark"], v["title"]),
                  "tag": "warn" if r["due"] < today.isoformat() else "fact"}
                 for r in due for v in [topics.view(r, None, today)]]),
        ("Closed topics", [{"text": "%s · %s" % (date.fromtimestamp(r["closed_at"]).isoformat(),
                                                  topics.view(r, None, today)["title"]), "tag": "fact"}
                           for r in closed]),
    ]
    return [{"title": title, "lines": lines} for title, lines in sections if lines]


def day(since) -> str:
    """The local date of an ISO time."""
    return datetime.fromisoformat(since.replace("Z", "+00:00")).astimezone().date().isoformat()


def text(root, since, result, sections) -> str:
    """The card for the terminal. result is a good provider card."""
    marks = {"warn": "! ", "stale": "~ "}
    out = ["%s, since %s" % (projects.name(root), day(since))]
    for s in result["sections"] + sections:
        out += ["", s["title"] + (" (%s)" % s["note"] if s.get("note") else "")]
        out += ["  %s%s" % (marks.get(line["tag"], ""), line["text"]) for line in s["lines"]]
    for action in result["actions"]:
        out += ["", "%s:" % action["label"], "  " + opener.prompt_command(root, action["prompt"])]
    return "\n".join(out)
