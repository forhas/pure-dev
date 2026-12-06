"""Merges on the base that no record step saw (spec 5.12).

Only the plugin's own record step re-checks a concept's `applies_to`, so work merged outside any
lane never triggered it. `unrecorded` lists the first-parent commits of `origin/<base>` inside a
bounded window (30 days / 200 commits by default) that no `Notion-Dev-Recorded:` trailer in the
window names by sha (the record step's knowledge commit carries it); `catch_up` adds the
`knowledge.py touched` re-check and the ticketless report.
Squash merges are the norm, so a "merge" is a first-parent commit, not a two-parent one.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from runtime import Invalid, require

TRAILER = "Notion-Dev-Recorded"
TRAILER_LINE = re.compile(r"^" + TRAILER + r":[ \t]*(\S+)[ \t]*$", re.M)
DEFAULT_DAYS = 30
DEFAULT_COMMITS = 200
ABBREVIATION = 12


def _git(project, *args, check=True):
    proc = subprocess.run(["git", "-C", str(project), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and proc.returncode:
        raise Invalid("git " + " ".join(args[:2]) + " failed: " + proc.stderr.decode("utf-8", "replace").strip())
    return proc.returncode, proc.stdout.decode("utf-8", "replace")


def load_config(project):
    path = Path(project) / ".claude/notion-dev.config.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _log(project, *args):
    """NUL-terminated records of sha, committer time, subject and full body."""
    _, out = _git(project, "log", "--first-parent", "-z", "--format=%H%x1f%ct%x1f%s%x1f%B", *args)
    commits = []
    for record in out.split("\0"):
        if not record.strip("\n"):
            continue
        sha, when, subject, body = record.lstrip("\n").split("\x1f", 3)
        commits.append({"sha": sha, "time": int(when), "subject": subject, "body": body})
    return commits


def _under(path, directory):
    return path == directory or path.startswith(directory + "/")


def _tracked_dirs(config):
    dirs = [(config.get("knowledge") or {}).get("dir") or "knowledge"]
    epic = (config.get("epicDocs") or {}).get("dir")
    if epic:
        dirs.append(epic)
    return [re.sub(r"^(\./)+", "", d.replace(os.sep, "/")).strip("/") for d in dirs]


def _changed(project, sha):
    code, out = _git(project, "diff", "--name-only", "--no-renames", "-z", sha + "^1", sha, check=False)
    if code:                                   # a root commit has no first parent
        _, out = _git(project, "diff-tree", "--root", "-r", "--name-only", "--no-renames", "-z", "--no-commit-id", sha)
    return [p for p in out.split("\0") if p]


def _parse(commit, config, base_key):
    subject = commit["subject"]
    pr = re.search(r"\(#(\d+)\)\s*$", subject) or re.match(r"Merge pull request #(\d+)\b", subject)
    ticket = re.search(r"(?<![A-Za-z0-9])" + re.escape(base_key) + r"-\d+\b", subject) if base_key else None
    return {"sha": commit["sha"], "subject": subject,
            "pr": int(pr.group(1)) if pr else None, "ticket": ticket.group(0) if ticket else None}


def unrecorded(project, base, days=None, commits=None, config=None, now=None):
    """-> {"unrecorded": [{sha, subject, pr, ticket}] oldest first, "bound": {...}}

    Always the bounded window: the newest `commits` first-parent commits of origin/<base> no older
    than `days`. A trailer is newer than the merge it records, so a recorded merge inside the
    window has its trailer inside it too. A merge is excluded only when a trailer names its sha
    (full, or an abbreviation of at least ABBREVIATION characters); a ticket key never excludes.
    """
    config = load_config(project) if config is None else config
    ref = "refs/remotes/origin/" + base
    require(_git(project, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False)[0] == 0,
            "origin/" + base + " does not resolve in " + str(project) + "; fetch the base first")
    setting = config.get("catchup") or {}
    days = int(setting.get("days", DEFAULT_DAYS)) if days is None else days
    count = int(setting.get("commits", DEFAULT_COMMITS)) if commits is None else commits
    cutoff = (time.time() if now is None else now) - days * 86400
    raw = _log(project, "-n", str(count), ref)
    window = [c for c in raw if c["time"] >= cutoff]
    truncated = len(raw) == count and raw[-1]["time"] >= cutoff
    named = set()
    for commit in window:
        named.update(v.lower() for v in TRAILER_LINE.findall(commit["body"]))
    key = (config.get("project") or {}).get("key")
    hidden = _tracked_dirs(config)
    found = []
    for commit in window:                     # newest first
        if TRAILER_LINE.search(commit["body"]) \
                or any(len(v) >= ABBREVIATION and commit["sha"].startswith(v) for v in named):
            continue
        if all(any(_under(p, d) for d in hidden) for p in _changed(project, commit["sha"])):
            continue                          # the plugin's own knowledge/epic commits, or empty
        found.append(_parse(commit, config, key))
    return {"unrecorded": list(reversed(found)),
            "bound": {"kind": "window", "days": days, "commits": count, "truncated": truncated}}


def _touched(project, bundle, sha):
    script = Path(__file__).with_name("knowledge.py")
    proc = subprocess.run([sys.executable, str(script), "touched", sha, "--dir", str(bundle)], cwd=str(project),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace").strip()
    return proc.returncode, [line.strip() for line in out.splitlines() if line.strip()], err


def catch_up(project, base=None):
    """The record step's first action: what no record saw, re-checked, and what to report."""
    config = load_config(project)
    git_cfg = config.get("git") or {}
    base = base or git_cfg.get("prTargetBranch") or git_cfg.get("baseBranch")
    require(base, "git.baseBranch missing from the config; pass --base")
    result = unrecorded(project, base, config=config)
    result.update({"touched": {}, "notes": []})
    if result["bound"]["truncated"]:
        result["notes"].append("catch-up window truncated at " + str(result["bound"]["commits"])
                               + " commits inside " + str(result["bound"]["days"]) + " days; older bypassed merges are unseen")
    items = result["unrecorded"]
    bundle = Path(project) / ((config.get("knowledge") or {}).get("dir") or "knowledge")
    if not items:
        result["recheck"] = "none: nothing unrecorded"
    elif not (bundle / ".iwe/config.toml").is_file():
        result["recheck"] = "skipped: no knowledge bundle at " + str(bundle)
    else:
        result["recheck"] = "ran"
        for item in items:
            code, concepts, err = _touched(project, bundle, item["sha"])
            if code:
                result["recheck"] = "failed"
                result["notes"].append("applies_to re-check failed for " + item["sha"][:7] + ": " + (err or "exit " + str(code)))
            elif concepts:
                result["touched"][item["sha"]] = concepts
    for item in items:
        if item["ticket"] is None:
            what = "PR #" + str(item["pr"]) if item["pr"] else "commit " + item["sha"][:7]
            result["notes"].append(what + " merged without a ticket: " + item["subject"] + " (" + item["sha"][:7] + ")")
    return result
