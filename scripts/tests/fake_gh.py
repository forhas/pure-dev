"""A stand-in for the `gh` reads workflow.py's script waits make. Not a test module.

Run as `sys.executable fake_gh.py ...` through $NOTION_DEV_GH_FAKE, the way fake_claude.py
stands in for `claude`: never a `.cmd` on PATH, which cmd.exe would re-parse on Windows.
Driven by a JSON world file named by $NOTION_DEV_FAKE_GH_WORLD:
  reviews, issue_comments, review_comments   what each `gh api` endpoint lists
  runs          what `gh run list` lists (newest first), as `--json` prints it
  delay         seconds every call sleeps before answering (a slow network)
  staged        {"reviews": [...], ...} appended to the lists once `stage_after` calls were made
  then          {"runs": [...], ...} replacing those keys once `stage_after` calls were made
  stage_after   calls before `staged` / `then` apply (default 0: never)
  fail_next     the next that many calls fail like a network error (exit 1, stderr)
  calls         every argv this fake received, appended in order
pr_gate.py's reads:
  pr            what `gh pr view <n> --json ...` prints
  checks_required, checks_all
                what `gh pr checks <n> [--required] --json ...` prints: a list of checks (exit 8 when
                one is pending, 1 when one failed, as gh does), or {"exit", "stdout", "stderr"}
  thread_pages  `gh api graphql` reviewThreads pages, each a list of thread nodes; page i is
                answered for cursor `c<i>` (no cursor: page 0), with hasNextPage while pages remain
closeout.py's reads:
  prs           what `gh pr list [--head <b>] [--state open|all] [--limit n]` filters and prints
"""
import json
import os
import re
import sys
import time

for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", newline="\n")

path = os.environ["NOTION_DEV_FAKE_GH_WORLD"]
with open(path, encoding="utf-8") as stream:
    world = json.load(stream)
argv = sys.argv[1:]
world.setdefault("calls", []).append(argv)


def save():
    with open(path, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(world, stream)


if world.get("fail_next"):
    world["fail_next"] -= 1
    save()
    print("error connecting to api.github.com", file=sys.stderr)
    sys.exit(1)
if world.get("stage_after") and len(world["calls"]) > world["stage_after"]:
    for name, items in world.pop("staged", {}).items():
        world.setdefault(name, []).extend(items)
    world.update(world.pop("then", {}))
save()
time.sleep(world.get("delay", 0))
if argv[:2] == ["pr", "list"]:
    option = lambda name, default: argv[argv.index(name) + 1] if name in argv else default
    listed = [pr for pr in world.get("prs", [])
              if option("--head", pr.get("headRefName")) == pr.get("headRefName")
              and option("--state", "open") in ("all", str(pr.get("state", "")).lower())]
    print(json.dumps(listed[:int(option("--limit", 30))]))
    sys.exit(0)
if argv[:2] == ["pr", "view"]:
    print(json.dumps(world.get("pr", {})))
    sys.exit(0)
if argv[:2] == ["pr", "checks"]:
    spec = world.get("checks_required" if "--required" in argv else "checks_all", [])
    if isinstance(spec, dict):
        sys.stdout.write(spec.get("stdout", ""))
        sys.stderr.write(spec.get("stderr", ""))
        sys.exit(spec.get("exit", 0))
    print(json.dumps(spec))
    buckets = {check.get("bucket") for check in spec}
    sys.exit(8 if "pending" in buckets else 1 if buckets & {"fail", "cancel"} else 0)
if argv[:2] == ["api", "graphql"]:
    cursor = next((a[len("cursor="):] for a in argv if a.startswith("cursor=")), "")
    pages = world.get("thread_pages", [[]])
    index = int(cursor[1:]) if cursor else 0
    more = index + 1 < len(pages)
    threads = {"pageInfo": {"hasNextPage": more, "endCursor": "c" + str(index + 1) if more else None},
               "nodes": pages[index]}
    print(json.dumps({"data": {"repository": {"pullRequest": {"reviewThreads": threads}}}}))
    sys.exit(0)
if argv[:2] == ["run", "list"]:
    print(json.dumps(world.get("runs", [])))
    sys.exit(0)
endpoint = next((a for a in argv if a.startswith("repos/")), "")
match = re.fullmatch(r"repos/\{owner\}/\{repo\}/(pulls|issues)/\d+/(reviews|comments)(?:\?.*)?", endpoint)
if argv[:1] != ["api"] or "--paginate" not in argv or not match:
    print("fake gh: unsupported " + repr(argv), file=sys.stderr)
    sys.exit(1)
name = {("pulls", "reviews"): "reviews", ("issues", "comments"): "issue_comments",
        ("pulls", "comments"): "review_comments"}.get(match.groups())
if name is None:
    print("fake gh: unsupported " + repr(argv), file=sys.stderr)
    sys.exit(1)
items = world.get(name, [])
# --paginate prints one JSON array per page, back to back, exactly as the real gh does.
for start in range(0, max(len(items), 1), 2):
    sys.stdout.write(json.dumps(items[start:start + 2]))
sys.stdout.write("\n")
