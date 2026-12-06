#!/usr/bin/env python3
"""The primary-checkout write prologue and epilogue (spec §5.10): one call each.

`take` holds the primary lock (`knowledge.py lock take`, whose directory, owner, re-entrancy and
stale rule it reuses unchanged), then fetches `<branch>`, puts the primary on it and
fast-forwards it with `pull --ff-only`. A take that fails after acquiring the lock itself
releases it before returning, so a failed take never leaves a lock behind; a re-entrant take or
`--held` never releases the enclosing section's lock. `release` is safe on every exit path: it
removes only this run's own lock and reports `released: false` when there is none.

`<branch>` defaults to the epic branch: `git.prTargetBranch`, falling back to `git.baseBranch`.
Never stashes and never resets: a diverged base is a failure for a person, not for this script.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from runtime import Invalid, require

KNOWLEDGE = Path(__file__).resolve().parent / "knowledge.py"
EXEMPT = {".claude/notion-dev.config.json", ".mcp.json", ".claude/settings.local.json"}
CHECKOUT = ("auto", "never")


def git(root, *args, raw=False):
    """(returncode, stdout, stderr) of one git call in the primary; never raises on a git failure."""
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout if raw else done.stdout.strip(), done.stderr.strip()


def lock(root, *args):
    done = subprocess.run([sys.executable, str(KNOWLEDGE), "lock", *args], cwd=str(root),
                          capture_output=True, encoding="utf-8", errors="replace")
    return done.returncode, [line for line in done.stdout.splitlines() if line.strip()]


def epic_branch(root):
    try:
        config = json.loads((root / ".claude/notion-dev.config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    settings = config.get("git", {}) if isinstance(config, dict) else {}
    branch = settings.get("prTargetBranch") or settings.get("baseBranch")
    require(branch, "no branch: pass --branch, or set git.baseBranch in .claude/notion-dev.config.json")
    return branch


def dirty(root):
    """Tracked changes outside the three exempt setup files."""
    code, out, _ = git(root, "status", "--porcelain", "--untracked-files=no", "-z", raw=True)
    if code != 0:
        return True
    entries = out.split("\0")
    paths, index = [], 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in "RC":
            index += 1                      # -z prints a rename's source as its own entry
    return any(path not in EXEMPT for path in paths)


def sync_primary(root, branch, checkout, note_branch):
    """The cause the primary could not be put on a fresh `branch`, or None."""
    code, _, err = git(root, "fetch", "-q", "origin", branch)
    if code != 0:
        return "fetch of origin " + branch + " failed: " + err[-200:]
    _, current, _ = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if note_branch:
        if current != note_branch:
            return "primary checkout is not on " + note_branch
        code, _, _ = git(root, "merge-base", "--is-ancestor", "origin/" + branch, "HEAD")
        return None if code == 0 else note_branch + " no longer contains origin/" + branch
    if current != branch:
        if checkout == "never":
            return "primary checkout is not on " + branch
        if dirty(root):
            return "primary checkout is dirty and not on " + branch
        code, _, err = git(root, "checkout", "-q", branch)
        if code != 0:
            return "checkout of " + branch + " failed: " + err[-200:]
    code, _, _ = git(root, "pull", "-q", "--ff-only", "origin", branch)
    return None if code == 0 else branch + " has diverged from origin"


def take(project, session, section, branch=None, wait=600, checkout="auto", sync=True, held=False,
         note_branch=None):
    from workflow import primary
    require(session, "--session (the run id carried through this run's take and release) is required")
    require(checkout in CHECKOUT, "--checkout must be one of " + "/".join(CHECKOUT))
    root = primary(project)
    if sync:
        branch = branch or epic_branch(root)        # before the lock: a config error never holds it
    result = {"taken": False, "lock": None, "branch": None, "head": None, "broke": None, "released": False}
    if held:
        result["lock"] = "held-by-caller"
    else:
        code, lines = lock(root, "take", "--run", session, "--section", section, "--wait", str(wait))
        for line in lines:
            if line.startswith("stale: run: "):
                result["broke"] = line[len("stale: run: "):]
        if code != 0:
            result["cause"] = "primary lock " + (lines[-1] if lines else "take failed")
            return result
        result["lock"] = lines[-1] if lines else "taken"
    try:
        if sync:
            result["branch"] = branch
            cause = sync_primary(root, branch, checkout, note_branch)
            if cause:
                result["cause"] = cause
                if result["lock"] == "taken":
                    result["released"] = release(root, session)["released"]
                return result
            result["head"] = git(root, "rev-parse", "HEAD")[1]
    except BaseException:
        if result["lock"] == "taken":                # any error after this call's own take releases it
            release(root, session)
        raise
    result["taken"] = True
    return result


def release(project, session):
    """Remove this run's own lock. Never another run's; `released: false` when there is none."""
    from workflow import primary
    require(session, "--session (the run id the take used) is required")
    root = primary(project)
    code, lines = lock(root, "release", "--run", session)
    if code == 0:
        return {"released": True, "owner": None}
    last = lines[-1] if lines else ""
    return {"released": False, "owner": last[len("refused: "):] if last.startswith("refused: ") else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("take", help="lock, then put the primary on a fast-forwarded <branch>")
    p.add_argument("--project", default=".")
    p.add_argument("--session", required=True, help="the run id; a re-take under it is re-entrant")
    p.add_argument("--section", required=True)
    p.add_argument("--branch", help="default: git.prTargetBranch, else git.baseBranch")
    p.add_argument("--wait", type=int, default=600, help="seconds to wait for a held lock (default 600, as knowledge.py lock)")
    p.add_argument("--checkout", choices=CHECKOUT, default="auto",
                   help="auto: check out <branch> when the primary is clean outside the exempt files; never: assert it")
    p.add_argument("--lock-only", action="store_true", help="take the lock and run no git step")
    p.add_argument("--held", action="store_true", help="LOCK_HELD: an enclosing section holds the lock; sync only")
    p.add_argument("--note-branch", help="assert HEAD is this branch and still contains origin/<branch>; no pull")
    p = commands.add_parser("release", help="release this run's lock; safe on every exit path")
    p.add_argument("--project", default=".")
    p.add_argument("--session", required=True)
    args = parser.parse_args()
    if args.command == "release":
        print(json.dumps(release(args.project, args.session), ensure_ascii=False))
        return 0
    require(args.wait >= 0, "--wait must be >= 0")
    result = take(args.project, args.session, args.section, args.branch, args.wait, args.checkout,
                  not args.lock_only, args.held, args.note_branch)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["taken"] else 1


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
