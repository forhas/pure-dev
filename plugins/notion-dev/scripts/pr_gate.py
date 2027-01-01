#!/usr/bin/env python3
"""review-and-merge's pre-merge GitHub gate (spec §5.10): one call, `{"passed", "reasons"}`.

Runs inside the merge turn, after the rebase onto `origin/<base>` and `workflow.py verify`, and
before `merge-turn confirm` -> `gh pr merge`. It passes only when every one of these holds:

- the PR is open and not a draft, and its live head is the reviewed head (`--head`, default the
  worktree's HEAD) and its live base the reviewed base (`--base`, when given; never retargeted);
- its live body equals the frozen rendered body (`--body-file`, or with `--state` the run's
  `pr-body.md` beside its runtime, which must exist: the build renders it, or `review-inputs`
  freezes the reviewed live body when no build did; CRLF read as LF, and the attribution lines Claude Code
  puts at the very end left out on both sides, nothing else);
- the base is current: `origin/<base>`, freshly fetched, is contained in the head;
- `gh pr checks --required`: every required check passed or was skipped, none pending; and no
  check at all failed (a pending optional check alone does not block). "No checks reported" is
  zero checks, which satisfies the gate; any other failed read never does;
- zero unresolved review threads across ALL GraphQL `reviewThreads` pages.

A failed or unparsable read is a reason, never an empty result. Triage of new feedback, the
ticket re-fetch and `runtime.py merge-gate` stay with the model and the runtime.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from review_inputs import same_body
from runtime import Invalid, require

GREEN = {"pass", "skipping"}
# gh 2.97: "no checks reported on the '<b>' branch", and with --required
# "no required checks reported on the '<b>' branch" (both exit 1): zero checks, not a failure.
NO_CHECKS = re.compile(r"no (required )?checks reported")
FAILED = {"fail", "cancel"}
THREADS_QUERY = """query($owner:String!,$repo:String!,$pr:Int!,$cursor:String){
  repository(owner:$owner,name:$repo){
    pullRequest(number:$pr){
      reviewThreads(first:100, after:$cursor){
        pageInfo{ hasNextPage endCursor }
        nodes{ id isResolved }
      }
    }
  }
}"""
MAX_PAGES = 100


def gh(project, *args):
    from workflow import gh_command
    done = subprocess.run(gh_command() + list(args), cwd=str(project), capture_output=True,
                          encoding="utf-8", errors="replace", timeout=120)
    return done.returncode, done.stdout, done.stderr.strip()


def git(project, *args):
    done = subprocess.run(["git", "-C", str(project), *args], capture_output=True, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout.strip(), done.stderr.strip()


def pr_facts(project, pr):
    code, out, err = gh(project, "pr", "view", str(pr), "--json", "headRefOid,baseRefName,state,isDraft,body")
    require(code == 0, "gh pr view failed (exit " + str(code) + "): " + err[-200:])
    try:
        facts = json.loads(out)
    except ValueError:
        raise Invalid("gh pr view printed something other than JSON")
    require(isinstance(facts, dict) and facts.get("headRefOid"), "gh pr view returned no head")
    return facts


def checks(project, pr, required):
    """The checks `gh pr checks` lists; [] only for gh's own "no (required) checks reported"."""
    args = ["pr", "checks", str(pr)] + (["--required"] if required else []) + ["--json", "name,bucket,state"]
    code, out, err = gh(project, *args)
    try:
        listed = json.loads(out) if out.strip() else None
    except ValueError:
        listed = None
    if isinstance(listed, list):
        return [check for check in listed if isinstance(check, dict)]
    if NO_CHECKS.search(err):
        return []
    raise Invalid("gh pr checks failed (exit " + str(code) + "): " + err[-200:])


def thread_counts(project, pr):
    """(total, unresolved) over every reviewThreads page; any unreadable page raises."""
    total = unresolved = 0
    cursor = None
    for _ in range(MAX_PAGES):
        args = ["api", "graphql", "-f", "query=" + THREADS_QUERY, "-F", "owner={owner}", "-F", "repo={repo}",
                "-F", "pr=" + str(pr)] + (["-f", "cursor=" + cursor] if cursor else [])
        code, out, err = gh(project, *args)
        require(code == 0, "gh api graphql failed (exit " + str(code) + "): " + err[-200:])
        try:
            threads = json.loads(out)["data"]["repository"]["pullRequest"]["reviewThreads"]
            nodes, info = threads["nodes"], threads["pageInfo"]
        except (ValueError, KeyError, TypeError):
            raise Invalid("gh api graphql returned no reviewThreads page")
        require(isinstance(nodes, list) and isinstance(info, dict), "gh api graphql returned no reviewThreads page")
        total += len(nodes)
        unresolved += sum(1 for node in nodes if not (isinstance(node, dict) and node.get("isResolved") is True))
        if not info.get("hasNextPage"):
            return total, unresolved
        cursor = info.get("endCursor")
        require(cursor, "gh api graphql reported another page without a cursor")
    raise Invalid("more than " + str(MAX_PAGES) + " reviewThreads pages")


def lf(text):
    return str(text or "").replace("\r\n", "\n")


def check(project, pr, head=None, base=None, body_file=None):
    project = Path(project)
    reasons = []
    result = {"passed": False, "reasons": reasons, "head": None, "base": None, "required_checks": None, "threads": None}
    head = head or git(project, "rev-parse", "HEAD")[1]
    body = lf(Path(body_file).read_bytes().decode("utf-8")) if body_file else None
    result["head"] = head
    try:
        facts = pr_facts(project, pr)
    except Invalid as error:
        reasons.append("PR could not be read: " + str(error))
        facts = None
    if facts is not None:
        result["base"] = live_base = facts.get("baseRefName")
        if facts.get("state") != "OPEN":
            reasons.append("PR is " + str(facts.get("state")) + ", not OPEN")
        if facts.get("isDraft"):
            reasons.append("PR is a draft")
        if facts.get("headRefOid") != head:
            reasons.append("live PR head " + str(facts.get("headRefOid")) + " is not the reviewed head " + head)
        if body is not None and not same_body(lf(facts.get("body")), body):
            reasons.append("live PR body differs from the reviewed body in " + str(body_file))
        if base and live_base != base:
            reasons.append("PR base is " + str(live_base) + ", not the reviewed base " + base + "; never retarget")
        if live_base:
            code, _, err = git(project, "fetch", "-q", "origin", live_base)
            if code != 0:
                reasons.append("fetch of origin " + live_base + " failed: " + err[-200:])
            elif git(project, "merge-base", "--is-ancestor", "origin/" + live_base, head)[0] != 0:
                reasons.append("origin/" + live_base + " is not contained in the head: rebase in the turn")
    try:
        required = checks(project, pr, True)
        result["required_checks"] = len(required)
        for item in required:
            bucket, name = item.get("bucket"), str(item.get("name"))
            if bucket == "pending":
                reasons.append("required check pending: " + name)
            elif bucket not in GREEN:
                reasons.append("required check failed: " + name)
    except Invalid as error:
        reasons.append("required checks could not be read: " + str(error))
    try:
        for item in checks(project, pr, False):
            if item.get("bucket") in FAILED:
                reasons.append("check failed: " + str(item.get("name")))
    except Invalid as error:
        reasons.append("checks could not be read: " + str(error))
    try:
        total, unresolved = thread_counts(project, pr)
        result["threads"] = {"total": total, "unresolved": unresolved}
        if unresolved:
            reasons.append(str(unresolved) + " unresolved review thread" + ("s" if unresolved != 1 else ""))
    except Invalid as error:
        reasons.append("review threads could not be read: " + str(error))
    result["passed"] = not reasons
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("check", help="the pre-merge GitHub gate; exit 0 passed, 1 not")
    p.add_argument("--project", default=".", help="the PR worktree")
    p.add_argument("--pr", type=int, required=True)
    p.add_argument("--head", help="the reviewed head SHA (default: the worktree's HEAD)")
    p.add_argument("--base", help="the reviewed base branch; a different live base fails")
    p.add_argument("--body-file", help="the frozen rendered PR body; any other difference than a Claude Code footer fails")
    p.add_argument("--state", help="the run's runtime state: its frozen pr-body.md is the body file")
    args = parser.parse_args()
    body_file = args.body_file
    if args.state:
        from workflow import pr_body_path
        require(not body_file, "--state and --body-file name the same body; pass one")
        body_file = pr_body_path(args.state)
        require(body_file.is_file(), "no frozen PR body at " + str(body_file) + "; the build renders it with pr-body --state")
    result = check(args.project, args.pr, args.head, args.base, body_file)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
