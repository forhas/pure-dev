"""The project card: the provider a repository publishes, the sections cs adds, and the text form."""
import json
import os
import subprocess
import tempfile
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

from cs_tool import opener, projects, topics

PROVIDER = Path(".claude", "notion-dev", "card-provider.json")
TIMEOUT = 20
DUE_DAYS = 7
MAX_PROMPT = 500


def has_provider(root) -> bool:
    return (Path(root) / PROVIDER).is_file()


def run_provider(root, since):
    """The card dict, {"error": reason}, or None if the repository publishes no card."""
    if not has_provider(root):
        return None
    try:
        info = json.loads((Path(root) / PROVIDER).read_text(encoding="utf-8-sig"))
        argv = info["argv"]
        if info["version"] != 1 or not (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv)):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return {"error": "bad card-provider.json"}
    # Files, not pipes: a grandchild that holds a pipe open must not outlast the timeout.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            code = subprocess.run(argv + ["--since", since, "--root", str(root)], stdin=subprocess.DEVNULL,
                                  stdout=out, stderr=err, cwd=str(root), env=opener.clean_env(),
                                  timeout=TIMEOUT, creationflags=opener.NO_WINDOW).returncode
        except subprocess.TimeoutExpired:
            return {"error": "timed out after %s s" % TIMEOUT}
        except (OSError, ValueError) as e:
            return {"error": "did not start (%s)" % e}
        out.seek(0)
        err.seek(0)
        if code:
            lines = err.read().decode("utf-8", "replace").strip().splitlines()
            return {"error": "exit code %s%s" % (code, ": " + lines[-1][:200] if lines else "")}
        try:
            result = json.loads(out.read().decode("utf-8"))
        except ValueError:
            return {"error": "invalid JSON"}
    if not isinstance(result, dict) or result.get("version") != 1:
        return {"error": "unsupported card version"}
    return result if _renderable(result) else {"error": "invalid card"}


def _safe_prompt(prompt) -> bool:
    """A prompt becomes an argument of claude. Below PowerShell, Windows passes `"` unescaped and claude.cmd
    runs through cmd.exe (`"`, `%`); on every platform a leading `-` is an option."""
    return len(prompt) <= MAX_PROMPT and not prompt.startswith("-") and not any(
        c in '"%' or unicodedata.category(c) == "Cc" for c in prompt)


def _renderable(result) -> bool:
    """What cs reads, has the types cs expects."""
    def rows(value, *keys):
        return isinstance(value, list) and all(
            isinstance(row, dict) and all(isinstance(row.get(k), str) for k in keys) for row in value)

    return rows(result.get("sections"), "title") and rows(result.get("actions"), "label", "prompt") and all(
        _safe_prompt(a["prompt"]) for a in result["actions"]) and all(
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
