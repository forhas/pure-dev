#!/usr/bin/env python3
"""session-closeout's git/gh sources (spec §5.10): one query, one key per source.

`closeout.py sources` replaces the commands session-closeout §1 had the model run by hand. Each
source the skill names is one key: 1 `uncommitted`, 2 `unpushed`, 3 `worktrees` (leftover
worktrees and branches whose pull request landed or closed), 4 `open_prs`, 6 `deferred`; plus
`stashes` and `runtime_open` (the runtime's workers neither accepted nor terminated). It reports;
it never judges. Which entry is this run's tail, and whether it is resolved, tracked or blocked,
stays with the skill. A source whose read failed is named in `errors`, never returned as empty.

The traps the old snippets carried are here once: `@{upstream}` fails rather than reporting a
branch with no upstream; a fork branch checked out by `gh pr checkout` has no remote-tracking ref
but is pushed, so its configured push target is fetched and compared by direction (ahead, behind,
diverged), never by sha inequality; `git branch --merged` is blind to squash merges, so a stale
branch is found by its pull request's state.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from runtime import Invalid, require


def git(where, *args, raw=False):
    done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout if raw else done.stdout.strip(), done.stderr.strip()


def gh_json(project, *args):
    from workflow import gh_command
    done = subprocess.run(gh_command() + list(args), cwd=str(project), capture_output=True,
                          encoding="utf-8", errors="replace", timeout=120)
    require(done.returncode == 0, "gh " + " ".join(args[:2]) + " failed (exit " + str(done.returncode) + "): " +
            done.stderr.strip()[-200:])
    try:
        return json.loads(done.stdout)
    except ValueError:
        raise Invalid("gh " + " ".join(args[:2]) + " printed something other than JSON")


def worktrees(root):
    code, out, err = git(root, "worktree", "list", "--porcelain")
    require(code == 0, "git worktree list failed: " + err)
    found, current = [], None
    for line in out.splitlines() + [""]:
        if line.startswith("worktree "):
            current = {"path": Path(line[len("worktree "):]).resolve().as_posix(), "branch": None}   # one spelling on Windows too
        elif line.startswith("branch refs/heads/") and current is not None:
            current["branch"] = line[len("branch refs/heads/"):]
        elif not line.strip() and current is not None:
            current["primary"] = not found
            found.append(current)
            current = None
    return found


def owned_by(branch, owned):
    return None if owned is None else branch in owned


def uncommitted(trees, owned):
    found = []
    for tree in trees:
        code, out, err = git(tree["path"], "status", "--porcelain", raw=True)
        lines = [line for line in out.splitlines() if line.strip()] if code == 0 else ["error: " + err]
        if lines:
            found.append({"worktree": tree["path"], "branch": tree["branch"], "primary": tree["primary"],
                          "owned": owned_by(tree["branch"], owned), "lines": lines})
    return found


def direction(where, local, remote):
    """ahead/behind/diverged/None (in sync) of `local` against `remote`, by ancestry."""
    if local == remote:
        return None, 0
    if git(where, "merge-base", "--is-ancestor", remote, local)[0] == 0:
        return "ahead", int(git(where, "rev-list", "--count", remote + ".." + local)[1] or 0)
    if git(where, "merge-base", "--is-ancestor", local, remote)[0] == 0:
        return "behind", 0
    return "diverged", int(git(where, "rev-list", "--count", remote + ".." + local)[1] or 0)


def unpushed(root, trees, owned):
    found = []
    has_remote = git(root, "remote", "get-url", "origin")[0] == 0
    for tree in trees:
        where, branch = tree["path"], tree["branch"]
        if not branch:
            continue                                    # detached HEAD: nothing to push
        entry = {"worktree": where, "branch": branch, "owned": owned_by(branch, owned)}
        if not has_remote:
            found.append(dict(entry, state="no-remote"))
            continue
        local = git(where, "rev-parse", "HEAD")[1]
        code, upstream, _ = git(where, "rev-parse", "--verify", "--quiet", "@{upstream}")
        if code == 0 and upstream:
            state, ahead = direction(where, local, upstream)
            if state:
                found.append(dict(entry, state=state, ahead=ahead))
            continue
        remote = git(where, "config", "--get", "branch." + branch + ".remote")[1]
        merge = git(where, "config", "--get", "branch." + branch + ".merge")[1]
        if not (remote and merge):
            found.append(dict(entry, state="no-upstream"))
            continue
        if git(where, "fetch", "-q", remote, merge)[0] != 0:
            found.append(dict(entry, state="unfetchable", remote=remote, ref=merge))
            continue
        state, ahead = direction(where, local, git(where, "rev-parse", "FETCH_HEAD")[1])
        if state:
            found.append(dict(entry, state=state, ahead=ahead, remote=remote, ref=merge))
    return found


def local_branches(root):
    code, out, err = git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    require(code == 0, "git for-each-ref failed: " + err)
    return [line for line in out.splitlines() if line]


def leftovers(root, trees, bases, errors):
    found = [{"kind": "worktree", "path": tree["path"], "branch": tree["branch"]} for tree in trees if not tree["primary"]]
    for branch in local_branches(root):
        if branch in bases:
            continue
        try:
            listed = gh_json(root, "pr", "list", "--head", branch, "--state", "all", "--limit", "1", "--json", "state")
        except (Invalid, OSError, subprocess.SubprocessError) as error:
            errors.append("worktrees: " + branch + ": " + str(error))
            continue
        state = listed[0].get("state") if isinstance(listed, list) and listed and isinstance(listed[0], dict) else None
        if state in ("MERGED", "CLOSED"):
            found.append({"kind": "branch", "branch": branch, "pr": state})
    return found


def open_prs(root, owned, errors):
    heads = set(owned) if owned is not None else set(local_branches(root))
    try:
        listed = gh_json(root, "pr", "list", "--state", "open", "--limit", "200", "--json", "number,headRefName,url")
    except (Invalid, OSError, subprocess.SubprocessError) as error:
        errors.append("open_prs: " + str(error))
        return []
    require(isinstance(listed, list), "gh pr list did not print a list")
    return [{"number": pr.get("number"), "branch": pr.get("headRefName"), "url": pr.get("url")}
            for pr in listed if isinstance(pr, dict) and pr.get("headRefName") in heads]


def stashes(root):
    code, out, err = git(root, "stash", "list", "--format=%gd%x00%H%x00%gs")
    require(code == 0, "git stash list failed: " + err)
    return [dict(zip(("ref", "sha", "subject"), line.split("\0"))) for line in out.splitlines() if line]


def runtime_open(state):
    if not state:
        return []
    from runtime import read_json
    workers = read_json(state).get("workers", {})
    require(isinstance(workers, dict), "runtime state has no workers map")
    return [{"id": w.get("id", key), "role": w.get("role"), "status": w.get("status")}
            for key, w in workers.items()
            if isinstance(w, dict) and not w.get("terminated") and not w.get("accepted")]


def deferred(where, base, errors):
    """`Deferred:` and `Unmet:` trailers on this session's commits: origin/<base>..HEAD."""
    code, out, err = git(where, "log", "--format=%H%x00%B%x1e", "--grep", "^Deferred:", "--grep", "^Unmet:",
                         "origin/" + base + "..HEAD")
    if code != 0:
        errors.append("deferred: git log origin/" + base + "..HEAD failed: " + err[-200:])
        return []
    found = []
    for record in out.split("\x1e"):
        sha, _, body = record.strip("\n").partition("\0")
        for line in body.splitlines():
            if line.startswith(("Deferred:", "Unmet:")):
                found.append({"commit": sha, "trailer": line.strip()})
    return found


def base_branches(root, base):
    if base:
        return base, {base}
    try:
        config = json.loads((root / ".claude/notion-dev.config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    settings = config.get("git", {}) if isinstance(config, dict) else {}
    names = [name for name in (settings.get("prTargetBranch"), settings.get("baseBranch")) if name]
    return (names[0] if names else "main"), set(names or ["main"])


def sources(project, state=None, owned=None, base=None):
    from workflow import primary
    root = primary(project)
    trees = worktrees(root)
    target, bases = base_branches(root, base)
    errors = []
    return {
        "uncommitted": uncommitted(trees, owned),
        "unpushed": unpushed(root, trees, owned),
        "worktrees": leftovers(root, trees, bases, errors),
        "open_prs": open_prs(root, owned, errors),
        "stashes": stashes(root),
        "runtime_open": runtime_open(state),
        "deferred": deferred(Path(project).resolve(), target, errors),
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("sources", help="every git/gh closeout source, one key each; judges nothing")
    p.add_argument("--project", default=".", help="the run's worktree (deferred trailers are read from its HEAD)")
    p.add_argument("--state", help="RUNTIME_STATE: its open workers become runtime_open")
    p.add_argument("--owned", action="append", help="a branch this run created or pushed to (repeat); marks `owned`")
    p.add_argument("--base", help="default: git.prTargetBranch, else git.baseBranch")
    args = parser.parse_args()
    print(json.dumps(sources(args.project, args.state, args.owned, args.base), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
