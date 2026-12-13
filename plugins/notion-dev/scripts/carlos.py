"""Carlos: state sync, due follow-ups, the write guard, and approved launches (spec §5.3).

Standard library only. Carlos is the project's PM agent (`notion-dev:carlos`); this script is
every mechanism he needs that is not judgment:

  state setup|pull|push|status|adopt-karlos   his one state file, on an orphan branch worktree
  due                                         SessionStart hook: follow-ups dated today or earlier
  guard                                       PreToolUse hook: his file writes stay in two folders
  launch --prompt P [--role R]                one owner-approved unit, as a `claude --bg` session
  new-info-prompt --fact F --epic E ...       the quoted /notion-dev:new-info line for shown facts

The state lives on branch `carlos-state` (worktree `.claude/agent-memory/carlos/`, ignored on the
base branch), so it syncs between machines through origin without commits on the base branch, CI
runs or a dirty tree. Output is UTF-8 and LF on every platform.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from runtime import Invalid, require

BRANCH = "carlos-state"
REL_DIR = Path(".claude") / "agent-memory" / "carlos"
DRAFTS_DEFAULT = "carlos-drafts"
PULL_TIMEOUT = 8
MAX_ITEMS = 8
LINE = re.compile(r"^\s*-\s*\[ \]\s*(\d{4}-\d{2}-\d{2})\s*[·|-]\s*(.*)$")
GUARDED_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
INFO_LINE = "/notion-dev:new-info"
LAUNCH_ROLES = ("record", "exploration", "carlos", "carlos-advisor")
RIDER = "Mention these to the user when relevant; do not act on them unasked."

TEMPLATE = """# Carlos state

Rules: pointers, not copies. Every item cites a source and the date it was last checked.
Dated follow-ups only under "## Follow-ups", one per line, in the form
`- [ ] YYYY-MM-DD · what · src: <source>` — `carlos.py due` parses it.

## Follow-ups

## Waiting on

## Open items

## Open questions

## Cursors
- last report: none

## Last report
none yet
"""


def git(args, cwd, timeout=60):
    """(ok, stdout, stderr); never prompts, UTF-8 whatever the platform's code page."""
    try:
        done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, "", str(error)
    return done.returncode == 0, done.stdout.strip(), done.stderr.strip()


def main_root(cwd, timeout=60):
    """The primary checkout's root, also from inside a ticket worktree (one common dir)."""
    ok, out, _ = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd, timeout=timeout)
    return Path(out).parent if ok and out else None


def config(root):
    try:
        return json.loads((Path(root) / ".claude" / "notion-dev.config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def carlos_config(root):
    block = config(root).get("carlos")
    return block if isinstance(block, dict) else {}


def opted_in(root):
    """The block's presence is the opt-in; `"carlos": {}` is a valid, all-defaults configuration."""
    return isinstance(config(root).get("carlos"), dict)


def state_dir(root):
    return Path(root) / REL_DIR


def is_set_up(directory):
    return (Path(directory) / ".git").exists()


def fail(message, code=1):
    print("carlos: " + message, file=sys.stderr)
    return code


def commit_message(now=None, host=None):
    now = now or datetime.now()
    host = host or os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or "host"
    return "carlos: state " + now.strftime("%Y-%m-%d %H:%M") + " (" + host + ")"


NOT_SET_UP = "not set up on this machine; run: carlos.py state setup (the Carlos tool command, with `state setup`)"


def write_lf(path, text):
    """UTF-8 with LF on every platform; the Path method for this needs Python 3.10, the floor is 3.8."""
    with open(str(path), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def exclude_state(root):
    """Keep the state worktree out of `git status` on the base branch without touching a tracked file."""
    ok, out, _ = git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], root)
    if not ok or not out:
        return
    path = Path(out)
    entry = "/" + REL_DIR.as_posix() + "/"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if entry not in text.split("\n"):
        path.parent.mkdir(parents=True, exist_ok=True)
        write_lf(path, text + ("" if text.endswith("\n") or not text else "\n") + entry + "\n")


def ensure_upstream(directory, remote):
    """Finish an initialisation whose first push failed: a state branch without an upstream cannot pull or push."""
    if git(["rev-parse", "--symbolic-full-name", "@{upstream}"], directory)[0]:
        return True, ""
    if git(["ls-remote", "--exit-code", "--heads", remote, BRANCH], directory)[0]:
        git(["fetch", "--quiet", remote, BRANCH + ":refs/remotes/" + remote + "/" + BRANCH], directory)
        ok, _, err = git(["branch", "--set-upstream-to", remote + "/" + BRANCH], directory)
    else:
        ok, _, err = git(["push", "--quiet", "-u", remote, BRANCH], directory)
    return ok, err


def setup(root, remote="origin"):
    exclude_state(root)
    directory = state_dir(root)
    if is_set_up(directory):
        print("already set up: " + str(directory))
        ok, err = ensure_upstream(directory, remote)
        if not ok:
            return fail("the state branch has no upstream and publishing it failed: " + err)
        return pull(root)
    if directory.exists() and any(directory.iterdir()):
        return fail(str(directory) + " exists and is not a worktree; move its contents away, then run setup again")
    if directory.exists():
        directory.rmdir()
    remote_has = git(["ls-remote", "--exit-code", "--heads", remote, BRANCH], root)[0]
    local_has = git(["rev-parse", "--verify", "--quiet", "refs/heads/" + BRANCH], root)[0]
    if remote_has or local_has:
        if remote_has:
            ok, _, err = git(["fetch", "--quiet", remote, BRANCH + ":refs/remotes/" + remote + "/" + BRANCH], root)
            if not ok:
                return fail(err)
        args = ["worktree", "add", str(directory), BRANCH] if local_has else \
            ["worktree", "add", "--track", "-b", BRANCH, str(directory), remote + "/" + BRANCH]
        ok, _, err = git(args, root)
        if not ok:
            return fail(err)
        print("set up from " + ("local" if local_has else remote) + " " + BRANCH + ": " + str(directory))
        return pull(root) if local_has and remote_has else 0
    # `worktree add --orphan` needs git 2.42; a detached worktree turned orphan works everywhere.
    for step, where in ((["worktree", "add", "--detach", str(directory)], root),
                        (["checkout", "-q", "--orphan", BRANCH], directory),
                        (["rm", "-rf", "-q", "--ignore-unmatch", "."], directory)):
        ok, _, err = git(step, where)
        if not ok:
            return fail(err)
    write_lf(directory / "MEMORY.md", TEMPLATE)
    for step in (["add", "MEMORY.md"], ["commit", "--quiet", "-m", "carlos: initial state"],
                 ["push", "--quiet", "-u", remote, BRANCH]):
        ok, _, err = git(step, directory)
        if not ok:
            return fail("git " + step[0] + ": " + err)
    print("created " + BRANCH + " and pushed it to " + remote + ": " + str(directory))
    return 0


def conflicted(directory):
    """True when the state worktree has unmerged files, e.g. an autostash pop that collided.

    A git read that itself fails (an ownership refusal, a missing git) is unknown, not a conflict."""
    ok, out, _ = git(["diff", "--name-only", "--diff-filter=U"], directory)
    return ok and bool(out.strip())


def pull(root):
    directory = state_dir(root)
    if not is_set_up(directory):
        return fail(NOT_SET_UP, 3)
    before = git(["rev-parse", "HEAD"], directory)[1]
    ok, _, err = git(["pull", "--quiet", "--rebase", "--autostash"], directory)
    if not ok:
        return fail("pull failed, state may be stale: " + err)
    if conflicted(directory):
        return fail("the other machine's state collided with local edits; resolve the conflict markers in "
                    + str(directory / "MEMORY.md") + " and run state push", 4)
    print("up to date" if before == git(["rev-parse", "HEAD"], directory)[1] else "updated")
    return 0


def push(root, now=None):
    directory = state_dir(root)
    if not is_set_up(directory):
        return fail(NOT_SET_UP, 3)
    ok, _, err = git(["add", "-A"], directory)
    if not ok:
        return fail(err)
    if not git(["diff", "--cached", "--quiet"], directory)[0]:
        ok, _, err = git(["commit", "--quiet", "-m", commit_message(now)], directory)
        if not ok:
            return fail(err)
    if git(["push", "--quiet"], directory)[0]:
        print("pushed")
        return 0
    ok, _, err = git(["pull", "--quiet", "--rebase"], directory)   # the other machine pushed first
    if not ok:
        git(["rebase", "--abort"], directory)
        return fail("push was refused and pulling the other machine's state failed too; if it is a conflict, "
                    "resolve it by hand in " + str(directory) + ": " + err)
    ok, _, err = git(["push", "--quiet"], directory)
    if not ok:
        return fail(err)
    print("pushed (after rebase)")
    return 0


def status(root):
    directory = state_dir(root)
    if not is_set_up(directory):
        return fail(NOT_SET_UP, 3)
    git(["fetch", "--quiet"], directory, timeout=15)
    counts = (git(["rev-list", "--left-right", "--count", "HEAD...@{u}"], directory)[1].split() + ["?", "?"])[:2]
    dirty = git(["status", "--porcelain"], directory)[1] != ""
    print("set up: " + str(directory) + "\nahead " + counts[0] + ", behind " + counts[1] +
          ", uncommitted changes: " + ("yes" if dirty else "no"))
    return 0


def adopt_karlos(root):
    """Carry a project's Karlos state over: copy his MEMORY.md into an untouched Carlos state."""
    source = Path(root) / ".claude" / "agent-memory" / "karlos" / "MEMORY.md"
    target = state_dir(root) / "MEMORY.md"
    if not is_set_up(state_dir(root)):
        return fail(NOT_SET_UP, 3)
    if not source.exists():
        return fail("no Karlos state at " + str(source) + "; nothing to adopt")
    current = target.read_text(encoding="utf-8") if target.exists() else ""
    if current.strip() not in ("", TEMPLATE.strip()):
        return fail("Carlos state already has content; adopt only into a fresh state")
    text = source.read_text(encoding="utf-8")
    text = re.sub(r"^# Karlos state", "# Carlos state", text, count=1, flags=re.M)
    write_lf(target, text)
    print("adopted " + str(source) + " (" + str(len(text.splitlines())) + " lines); run `state push` to share it")
    return 0


def due_items(markdown, today):
    """Open follow-ups dated today or earlier, oldest first, without their `src:` tail."""
    items, inside = [], False
    for line in markdown.replace("\r\n", "\n").split("\n"):
        if re.match(r"^##\s", line):
            inside = bool(re.match(r"^##\s+Follow-ups\b", line, re.I))
            continue
        match = LINE.match(line) if inside else None
        if match and match.group(1) <= today:
            what = re.split(r"\s+·\s+src:", match.group(2))[0].strip()
            items.append({"date": match.group(1), "what": what, "overdue": match.group(1) < today})
    return sorted(items, key=lambda item: item["date"])


def render_due(items, synced=True):
    if not items:
        return None
    overdue = sum(1 for item in items if item["overdue"])
    head = ("Carlos: %d follow-up%s due" % (len(items), "s" if len(items) > 1 else "") +
            (" (%d overdue)" % overdue if overdue else "") + ("" if synced else " (state not synced)"))
    shown = ["- %s · %s" % (item["date"], item["what"]) for item in items[:MAX_ITEMS]]
    if len(items) > MAX_ITEMS:
        shown.append("- … %d more (ask Carlos)" % (len(items) - MAX_ITEMS))
    text = "\n".join([head, *shown])
    return {"systemMessage": text, "hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": text + "\n(From Carlos's state file. " + RIDER + ")"}}


def shell_word(text):
    """Quoted only when it must be, so a permission rule can match the plain command."""
    text = text.replace("\\", "/")           # Git Bash eats backslashes; C:/Python313/python.exe works there
    return text if re.fullmatch(r"[A-Za-z0-9_./:\\-]+", text) else '"' + text.replace('"', '\\"') + '"'


def tool_command():
    """How to run this script: an agent body cannot name the plugin root, the hook can."""
    return shell_word(sys.executable) + " " + shell_word(os.path.abspath(__file__))


def tool_line():
    return "Carlos tool (run state/launch/new-info-prompt with it): " + tool_command()


REMINDER_LABELS = 3


def render_inflight(result):
    """The reminder line, or None when nothing (leftover worktrees aside) is in flight."""
    shown = [i for i in result.get("items", []) if i["kind"] != "leftover-worktree"]
    if not shown:
        return None
    labels = [i["label"] for i in shown[:REMINDER_LABELS]]
    if len(shown) > REMINDER_LABELS:
        labels.append("+%d more" % (len(shown) - REMINDER_LABELS))
    return ("notion-dev: %d item%s in flight (%s) — claude --agent notion-dev:carlos to catch up"
            % (len(shown), "" if len(shown) == 1 else "s", ", ".join(labels)))


def reminder(payload):
    """The in-flight line for a repo with a notion-dev config, else None."""
    try:
        root = main_root((payload or {}).get("cwd") or os.getcwd(), timeout=GIT_FAST)
        if root is None or not (Path(root) / ".claude" / "notion-dev.config.json").is_file():
            return None
        return render_inflight(inflight(root))
    except Exception:                   # a reminder never breaks a session, nor drops the follow-ups
        return None


def due(payload, env=None, now=None):
    """The SessionStart hook's JSON, or None.

    Follow-ups due (only where the project opted in) and one reminder line when work is in
    flight (any repo with a notion-dev config). Silent in a session the plugin launched
    (`NOTION_DEV_LAUNCHED=1`, set through the launch's --settings) and under
    `NOTION_DEV_CARLOS_DUE=off`. A Carlos session gets no reminder (he runs `inflight`
    himself) but is told how to run this script, due or not."""
    env = os.environ if env is None else env
    if not is_carlos((payload or {}).get("agent_type")):
        if env.get("NOTION_DEV_LAUNCHED") == "1" or env.get("NOTION_DEV_CARLOS_DUE", "").lower() == "off":
            return None
        result = due_report(payload, env, now)
        line = reminder(payload)
        if not line:
            return result
        result = result or {}
        result["systemMessage"] = (result["systemMessage"] + "\n" if result.get("systemMessage") else "") + line
        out = result.setdefault("hookSpecificOutput", {"hookEventName": "SessionStart"})
        context = out.get("additionalContext")
        out["additionalContext"] = line + "\n" + (context if context else "(" + RIDER + ")")
        return result
    result = due_report(payload, env, now) or {}
    out = result.setdefault("hookSpecificOutput", {"hookEventName": "SessionStart"})
    out["additionalContext"] = tool_line() + ("\n" + out["additionalContext"] if out.get("additionalContext") else "")
    return result


def due_report(payload, env=None, now=None):
    env = os.environ if env is None else env
    if env.get("NOTION_DEV_CARLOS_DUE", "").lower() == "off":
        return None
    root = main_root((payload or {}).get("cwd") or os.getcwd())
    if root is None or not opted_in(root):
        return None
    directory = state_dir(root)
    if not is_set_up(directory):
        return {"systemMessage": "Carlos: state not set up on this machine. Run: " + tool_command() + " state setup"}
    synced = git(["pull", "--quiet", "--rebase", "--autostash"], directory, timeout=PULL_TIMEOUT)[0]
    if conflicted(directory):
        return {"systemMessage": "Carlos: state has an unresolved sync conflict in " + str(directory / "MEMORY.md")
                                 + "; follow-ups are not read until it is resolved"}
    memory = directory / "MEMORY.md"
    if not memory.exists():
        return None
    today = (now or datetime.now()).strftime("%Y-%m-%d")
    return render_due(due_items(memory.read_text(encoding="utf-8"), today), synced)


LIVE_MINUTES = 120        # the stop guard's and /notion-dev:ticket's heartbeat window
TICKET_MARKER = re.compile(r"[A-Za-z0-9_-]+-[0-9]+")
TICKET_BRANCH = r"refs/heads/ticket/({key}-[0-9]+)(?:-|$)"     # `workflow.claim`'s branch shape
ANY_KEY = r"[A-Za-z0-9_-]+?"
GIT_FAST = 5              # the SessionStart hook has 15 s; a local git read that takes longer is skipped
MARKER_ERRORS = (TypeError, AttributeError, ValueError, KeyError)
KIND_ORDER = ("epic-run", "ticket-run", "worktree", "leftover-worktree")


def read_object(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))     # a Windows pipe may add a BOM
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def age_minutes(stamp, now):
    """Minutes since an ISO stamp (`Z` or an offset); None when it does not parse (counts as stale)."""
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (now - when).total_seconds() / 60


def is_live(marker, now):
    age = age_minutes(marker.get("heartbeat"), now)
    return marker.get("state") == "running" and age is not None and age < LIVE_MINUTES


def days(marker, now):
    age = age_minutes(marker.get("heartbeat"), now)
    return None if age is None else int(age // 1440)


def slashed(path):
    return str(path).replace("\\", "/")


def latest_pr(local, ticket):
    """The PR of the newest result file for a ticket, or None."""
    found = []
    for path in (local / "results").glob("*.json") if (local / "results").is_dir() else []:
        body = read_object(path)
        if body and body.get("ticket") == ticket and isinstance(body.get("pr"), int):
            found.append((path.stat().st_mtime, body["pr"]))
    return max(found)[1] if found else None


def epic_runs(local, markers, now):
    """Unfinished run-epic coordinators: (items, tickets they launched)."""
    items, launched = [], set()
    for name, marker in markers.items():
        if not name.startswith("coordinator-"):
            continue
        try:
            item, tickets = epic_run(name[len("coordinator-"):], marker, now)
        except MARKER_ERRORS:
            continue                    # a mistyped field skips this marker, never the listing
        if item:
            items.append(item)
            launched.update(tickets)
    return items, launched


def epic_run(epic, marker, now):
    """(item, launched tickets) for one coordinator marker, or (None, []) when it is finished."""
    state = read_object(marker["state_path"]) if marker.get("state_path") else None
    unfinished = marker.get("state") == "running" or (state is not None and state.get("status") != "complete")
    if not unfinished:
        return None, []
    tickets = sorted({str(l.get("ticket")) for l in (state or {}).get("launches", [])
                      if isinstance(l, dict) and l.get("ticket")})
    item = {"kind": "epic-run", "epic": epic, "label": epic + " epic run", "state": marker.get("state"),
            "age_days": days(marker, now), "tickets": tickets,
            "resume": "/notion-dev:run-epic " + epic, "note": None}
    if is_live(marker, now):
        session = str(marker.get("claude_session") or "?")[:8]
        item.update(resume=None, note="running in session " + session
                    + " (claude attach " + session + " if it is a background session)")
    return item, tickets


def ticket_item(ticket, marker, local, now):
    item = {"kind": "ticket-run", "ticket": ticket, "state": marker.get("state"), "phase": marker.get("phase"),
            "age_days": days(marker, now), "label": ticket + " " + str(marker.get("state")), "note": None}
    pr = None if is_live(marker, now) else latest_pr(local, ticket)
    if is_live(marker, now):
        item.update(resume=None, note="running in another session")
    elif pr is not None:                # a PR is open, whatever phase the marker stopped at
        item["resume"] = "/notion-dev:finalize " + str(pr)
    elif marker.get("phase") in ("review", "record"):
        item.update(resume="/notion-dev:finalize",
                    note="PR for branch " + str(marker.get("branch")) + ": look it up with gh pr list --state all --head "
                         + str(marker.get("branch")))
    else:
        item["resume"] = "/notion-dev:ticket " + ticket
    return item


def worktree_items(root, markers):
    ok, out, _ = git(["worktree", "list", "--porcelain"], root, timeout=GIT_FAST)
    if not ok:
        return []
    key = (config(root).get("project") or {}).get("key")
    branch_re = re.compile(TICKET_BRANCH.format(key=re.escape(key) if isinstance(key, str) and key else ANY_KEY))
    container = os.path.normcase(os.path.realpath(str(root.parent / (root.name + "-worktrees"))))
    items = []
    for block in out.split("\n\n"):
        fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
        path, branch = fields.get("worktree"), branch_re.match(fields.get("branch", ""))
        if not path or not branch:
            continue
        if os.path.dirname(os.path.normcase(os.path.realpath(path))) != container:
            continue
        ticket = branch.group(1)
        marker = markers.get(ticket)
        if marker and marker.get("state") in ("running", "stopped"):
            continue                    # its ticket-run item already reports it
        item = {"ticket": ticket, "path": slashed(path), "branch": fields["branch"][len("refs/heads/"):]}
        if marker and marker.get("state") == "complete":
            item.update(kind="leftover-worktree", label=ticket + " leftover worktree", resume=None,
                        note="merged; worktree left behind")
        else:
            item.update(kind="worktree", label=ticket + " worktree", resume="/notion-dev:ticket " + ticket, note=None)
        items.append(item)
    return items


def inflight(root, now=None):
    """What is in flight in this checkout, each item with the command that resumes it.

    Offline and read-only: run markers under `.claude/notion-dev/runs/`, run-epic state, and
    `git worktree list`. No `gh`, no Notion, no network, nothing created."""
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    local = root / ".claude" / "notion-dev"
    markers = {}
    runs = local / "runs"
    for path in sorted(runs.glob("*.json")) if runs.is_dir() else []:
        body = read_object(path)
        if body is not None and not path.stem.startswith("preflight-"):
            markers[path.stem] = body
    items, launched = epic_runs(local, markers, now)
    for ticket, marker in markers.items():
        if (TICKET_MARKER.fullmatch(ticket) and not ticket.startswith("coordinator-")
                and marker.get("state") in ("running", "stopped") and ticket not in launched):
            try:
                items.append(ticket_item(ticket, marker, local, now))
            except MARKER_ERRORS:
                continue
    items += [i for i in worktree_items(root, markers) if i["ticket"] not in launched]
    items.sort(key=lambda i: (KIND_ORDER.index(i["kind"]), i.get("epic") or i.get("ticket") or ""))
    return {"items": items}


def inflight_count(result):
    return sum(1 for item in result.get("items", []) if item["kind"] != "leftover-worktree")


def is_carlos(agent_type):
    """`--agent notion-dev:carlos` may report the scoped or the bare name; both are Carlos."""
    return isinstance(agent_type, str) and agent_type.split(":")[-1] == "carlos"


def norm(path):
    resolved = os.path.normcase(os.path.realpath(str(path)))
    return resolved


def allowed(file, root, cwd, drafts):
    """Whether `file` is inside Carlos's state folder or his drafts folder under the primary root."""
    target = norm(Path(cwd) / file)
    for base in (state_dir(root), Path(root) / drafts):
        base_path = norm(base)
        if target == base_path or target.startswith(base_path + os.sep):
            return True
    return False


def guard(payload):
    """(block, reason). Fails open for any session that is not Carlos, closed for Carlos."""
    if not isinstance(payload, dict) or not is_carlos(payload.get("agent_type")):
        return False, ""
    if payload.get("tool_name") not in GUARDED_TOOLS:
        return False, ""
    tool_input = payload.get("tool_input") or {}
    file = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(file, str) or not file:
        return False, ""
    cwd = payload.get("cwd") or os.getcwd()
    root = main_root(cwd)
    if root is None:
        return True, "Carlos could not find the repository root, so his write is refused."
    drafts = str(carlos_config(root).get("draftsDir") or DRAFTS_DEFAULT)
    if allowed(file, root, cwd, drafts):
        return False, ""
    return True, ("Carlos may write only %s and %s/. Blocked: %s. Propose the change to the owner instead."
                  % (REL_DIR.as_posix() + "/", drafts, file))


def quote(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def new_info_prompt(facts, epics):
    """One `/notion-dev:new-info` segment per fact, each naming the epics the owner saw."""
    require(facts, "at least one fact")
    for fact in facts:
        require(isinstance(fact, str) and fact.strip() and "\n" not in fact and "\r" not in fact,
                "a fact is one non-empty line")
    for epic in epics:
        require(re.fullmatch(r"[A-Za-z0-9_-]+", epic), "an epic is a key like STO-60 or an id")
    scope = "".join(" --epic " + epic for epic in epics)
    lines = [INFO_LINE + " " + quote(fact.strip()) + scope for fact in facts]
    lines[-1] += " --non-interactive"
    return "\n".join(lines)


def check_launch_prompt(prompt):
    """Only notion-dev commands, and a multi-line prompt only as several new-info segments."""
    require(isinstance(prompt, str) and prompt.startswith("/notion-dev:"),
            "a launch prompt is a /notion-dev: command")
    lines = prompt.split("\n")
    if len(lines) > 1:
        require(all(line.startswith(INFO_LINE) for line in lines),
                "a multi-line prompt is several " + INFO_LINE + " segments only")
    require("\r" not in prompt and "\x00" not in prompt, "no control characters in a launch prompt")


def launch_unit(root, prompt, role):
    """Start one background session for an approved unit; the CLI never gets a bypass flag."""
    check_launch_prompt(prompt)
    require(role in LAUNCH_ROLES, "role is one of " + ", ".join(LAUNCH_ROLES))
    import coordinator
    import roles
    model, effort = roles.resolve(config(root), role)
    return coordinator.launch(str(root), prompt, model, effort)


def emit(value):
    print(json.dumps(value, ensure_ascii=False))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("state")
    p.add_argument("action", choices=["setup", "pull", "push", "status", "adopt-karlos"])
    commands.add_parser("due")
    commands.add_parser("inflight")
    commands.add_parser("guard")
    p = commands.add_parser("launch")
    p.add_argument("--prompt", required=True); p.add_argument("--role", default="record", choices=LAUNCH_ROLES)
    p = commands.add_parser("new-info-prompt")
    p.add_argument("--fact", action="append", required=True); p.add_argument("--epic", action="append", default=[])
    args = parser.parse_args()
    if args.command == "new-info-prompt":
        print(new_info_prompt(args.fact, args.epic))
        return 0
    if args.command in ("due", "guard"):
        try:
            payload = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            payload = {}
        if args.command == "due":
            try:
                result = due(payload)
            except Exception:
                result = None            # a reminder hook never breaks a session
            if result:
                print(json.dumps(result, ensure_ascii=False))
            return 0
        block, reason = guard(payload)
        if block:
            print(reason, file=sys.stderr)
            return 2
        return 0
    root = main_root(os.getcwd())
    if root is None:
        return fail("not inside a git checkout")
    if args.command == "launch":
        return emit(launch_unit(root, args.prompt, args.role))
    if args.command == "inflight":
        return emit(inflight(root))
    return {"setup": setup, "pull": pull, "push": push, "status": status,
            "adopt-karlos": adopt_karlos}[args.action](root)


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        sys.exit(2)
