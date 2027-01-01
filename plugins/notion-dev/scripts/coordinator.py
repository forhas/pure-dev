#!/usr/bin/env python3
"""The mechanics behind /notion-dev:work <epic> --all: background ticket sessions, judged between tickets.

The command owns every judgment; this helper owns everything mechanical. It drives the
`claude` CLI's background sessions (`claude --bg`, never `claude -p`, never a permission
bypass; the settings it passes are `launch_settings`), keeps the
coordinator's state file and its per-epic exclusivity marker, waits on a session, locates its
outcome, reads its JSON result and relays a user-given approval.

The background-session facts it rests on are measured, not assumed — spec
docs/superpowers/specs/2026-11-03-epic-coordinator-design.md facts 3-13, re-checked live by
scripts/analysis/probe-background-sessions.sh. Two of them shape the code below:

* a session started with a slash command never reads `state: done`; it settles as
  `status: idle` (fact 12);
* `claude stop` returns before the process exits, and a resume inside that window forks a
  copy under a new id even after `claude rm` (fact 13). `stop()` therefore waits for the
  process to exit, and `resume()` refuses any id other than the original.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import lanes
from migrate import require_current
import parallel
from result import read as result_read, result_path, view as result_view
import roles
from runtime import Invalid, atomic_json, read_json, require, state_lock

# Bounds for the CLI's asynchronous edges, seconds. Module-level so tests can shorten them.
EXIT_WAIT = 30      # stopped process -> exited (fact 13 measured ~1 s)
LIST_WAIT = 10      # rm -> gone from the list
APPEAR_WAIT = 15    # printed id -> listed with its sessionId

STALE_MINUTES = 120  # = hooks/stop-guard.sh STALE_MINUTES: an older marker is abandoned
REMEDIATION_BOUND = 2
VERDICTS = {"accepted", "remediate", "escalate", "declined"}
KINDS = {"next-task", "followup", "new-info", "phase"}     # next-task: only in states from before 5.0.0
PHASES = ("build", "review", "record")
ESCALATION_BOUND = 2    # build-session questions per ticket; then the owner decides

SHORT_ID = re.compile(r"(?:backgrounded · |claude logs )([0-9a-f]{8})")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def claude_command():
    """The CLI to run: the test fake when $NOTION_DEV_CLAUDE_FAKE names one, else `claude`."""
    fake = os.environ.get("NOTION_DEV_CLAUDE_FAKE")
    if fake:
        return [sys.executable, fake]
    found = shutil.which("claude")
    require(found, "claude is not on PATH; `--all` launches each ticket with `claude --bg` "
            "(Claude Code 2.1.317 or later)")
    if found.lower().endswith((".cmd", ".bat")):
        return shim_target(found)
    return [found]


def shim_target(shim):
    """The program behind an npm `claude.cmd` shim, run directly instead of through cmd.exe.

    cmd.exe re-parses every argument of a .cmd it runs, so `&`, `|`, `^` or `%` in a ticket's
    guidance or a fact's text would execute as commands. An npm shim only forwards `%*` to
    the program it names (`"%dp0%\\node_modules\\...\\bin\\claude.exe"` for current Claude
    Code, a `cli.js` under node for older ones), so run that program with the arguments
    untouched. A shim this cannot read is refused rather than run through cmd.exe.
    """
    refuse = ("claude resolves to " + shim + ", a script cmd.exe would re-parse each prompt through, "
              "and its target could not be read; install the native Claude Code "
              "(https://code.claude.com/docs/en/setup) and put it first on PATH")
    try:
        text = Path(shim).read_text(encoding="utf-8", errors="replace")
    except OSError:
        raise Invalid(refuse)
    targets = re.findall(r'"%dp0%\\([^"%]+)"', text)
    require(targets, refuse)
    target = Path(shim).parent.joinpath(*targets[-1].split("\\")).resolve()
    require(target.is_file(), refuse)
    if target.suffix.lower() == ".exe":
        return [str(target)]
    require(target.suffix.lower() in {".js", ".cjs", ".mjs"}, refuse)
    local = Path(shim).parent / "node.exe"
    node = str(local) if local.is_file() else shutil.which("node")
    require(node, refuse)
    return [node, str(target)]


def claude(*args, cwd=None, timeout=120):
    """Run one CLI call; UTF-8 both ways whatever the platform's code page."""
    try:
        done = subprocess.run(claude_command() + list(args), cwd=str(cwd) if cwd else None,
                              capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Invalid("`claude " + " ".join(args[:2]) + "` did not return within " + str(timeout) + " s")
    return done


def agents():
    done = claude("agents", "--json", "--all")
    try:
        value = json.loads(done.stdout)
    except ValueError:
        value = None
    require(isinstance(value, list), "`claude agents --json --all` did not print a JSON list "
            "(exit " + str(done.returncode) + "); `/notion-dev:work --all` needs Claude Code 2.1.317 or later")
    return [e for e in value if isinstance(e, dict)]


def entry(session):
    """The agents entry for a full session id. The host's own entry may lack `id`."""
    return next((e for e in agents() if e.get("sessionId") == session), None)


def short_entry(short_id):
    return next((e for e in agents() if e.get("id") == short_id), None)


def printed_id(output):
    found = SHORT_ID.findall(ANSI.sub("", output or ""))
    return found[-1] if found else None


def alive(pid):
    """Whether a process still runs. POSIX signal 0; Windows asks for the exit code.

    Never `os.kill(pid, 0)` on Windows: there it terminates the process.
    """
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def settle_entry(short_id):
    """A just-printed id can take a moment to appear in the list."""
    deadline = time.monotonic() + APPEAR_WAIT
    while True:
        found = short_entry(short_id)
        if found and found.get("sessionId") or time.monotonic() >= deadline:
            return found
        time.sleep(0.5)


def model_args(model=None, effort=None):
    """`--model`/`--effort` for a session's role (roles.py); nothing for a role-less launch."""
    return (["--model", model] if model else []) + (["--effort", effort] if effort else [])


def launch_settings():
    """`--settings` for every session the plugin launches or resumes.

    `env.NOTION_DEV_LAUNCHED` marks the session as plugin-launched, so the new-info
    guard refuses a card nobody could answer there (`probe-background-sessions.sh env`). Claude Code lets
    no --bg session write in the primary checkout, where every run keeps its files (a build's `context.md`)
    and recording commits, so that guard is off (`probe-background-sessions.sh iso`). The ticket's code still
    belongs in its worktree, by instruction; what a session left in the primary stops the next one's
    `workflow.preflight`, which names the files, and fails `workspace`."""
    return ["--settings", json.dumps({"env": {"NOTION_DEV_LAUNCHED": "1"}, "worktree": {"bgIsolation": "none"}})]


def launch(cwd, prompt, model=None, effort=None):
    done = claude("--bg", *launch_settings(), *model_args(model, effort), prompt, cwd=cwd)
    short = printed_id(done.stdout + "\n" + done.stderr)
    require(short, "`claude --bg` printed no session id (exit " + str(done.returncode) + "): " +
            ANSI.sub("", (done.stderr or done.stdout).strip())[-300:])
    found = settle_entry(short)
    if not (found and found.get("sessionId", "").startswith(short)):
        stop(short)                     # never leave an unrecorded session running
        remove(short)
        raise Invalid("background session " + short + " is not listed by `claude agents --json --all` "
                      "(stopped and removed it)")
    return {"id": short, "session": found["sessionId"]}


def stop(short_id):
    """Stop a session and return only once its process has exited (fact 13)."""
    found = short_entry(short_id)
    pid = found.get("pid") if found else None
    claude("stop", short_id)
    deadline = time.monotonic() + EXIT_WAIT
    while alive(pid):
        require(time.monotonic() < deadline, "session " + short_id + " was stopped but its process " +
                str(pid) + " is still running after " + str(EXIT_WAIT) + " s")
        time.sleep(0.25)


def remove(short_id):
    """Remove a session from the list, and fail unless it is actually gone.

    A session still listed would make a later resume fork (fact 10) and a finished run
    report a removal that never happened.
    """
    done = claude("rm", short_id)
    deadline = time.monotonic() + LIST_WAIT
    while short_entry(short_id):
        require(time.monotonic() < deadline, "session " + short_id + " is still listed after `claude rm` (exit " +
                str(done.returncode) + "): " + ANSI.sub("", (done.stderr or done.stdout).strip())[-200:])
        time.sleep(0.5)


def resume(cwd, session, prompt, model=None, effort=None):
    """Continue a session under its own id: stop -> exit -> rm -> `--bg --resume` (facts 10, 13).

    Any other id is a forked copy holding the whole run's context: it is stopped and removed
    at once and the resume is refused, never accepted as the session. A phase session resumes
    on the model and effort it was launched with: a resume without them would run the CLI's
    default instead.
    """
    short = session[:8]
    if short_entry(short):
        stop(short)
        remove(short)
    done = claude("--bg", "--resume", session, *launch_settings(), *model_args(model, effort), prompt, cwd=cwd)
    got = printed_id(done.stdout + "\n" + done.stderr)
    require(got, "`claude --bg --resume` printed no session id (exit " + str(done.returncode) + ")")
    if got != short:
        # The copy holds the whole run's context and started on the prompt; it runs for the
        # second this takes. Its run ownership checks key on the original id, so it cannot
        # complete the original run in that window.
        stop(got)
        remove(got)
        raise Invalid("resume forked " + session + " into a copy " + got + " (removed); the "
                      "original was still listed — retry after it has left `claude agents`")
    found = settle_entry(short)
    require(found and found.get("sessionId") == session, "resumed session " + short + " is not listed")
    return {"id": short, "session": session}


# ---------------------------------------------------------------- state and marker

def stamp(seconds=None):
    return datetime.fromtimestamp(time.time() if seconds is None else seconds, timezone.utc).isoformat()


def age_minutes(value):
    try:
        then = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return float("inf")
    return (datetime.now(timezone.utc) - then).total_seconds() / 60


def safe(value):
    return re.sub(r"[^A-Za-z0-9._-]", "_", value)


def paths(root, epic):
    from workflow import local_dir
    directory = local_dir(Path(root))
    (directory / "runs").mkdir(exist_ok=True)
    return directory / "runs" / ("coordinator-" + epic + ".json"), directory / "coordinator"


def session_live(session):
    """Whether a session is listed by the CLI and, when the entry names a pid, still running."""
    found = entry(session)
    if found is None:
        return False
    return alive(found.get("pid")) if found.get("pid") else found.get("status") in {"busy", "idle"}


def caller_session(caller=None):
    """The session making this call: explicit, or the host's $NOTION_DEV_SESSION_ID."""
    value = caller or os.environ.get("NOTION_DEV_SESSION_ID", "")
    require(value, "NOTION_DEV_SESSION_ID missing; the SessionStart hook publishes it")
    return value


def own(state, caller=None):
    """Refuse a coordinator session that no longer owns this run, before any side effect.

    Adoption rewrites the marker and the state for the new owner; the old session, resumed
    later (an answer to a question it asked hours ago), must stop rather than drive the epic
    alongside it.
    """
    caller = caller_session(caller)
    marker_path, _ = paths(state["root"], state["epic"])
    marker = read_json(marker_path) if marker_path.is_file() else {}
    require(marker.get("claude_session") == caller and state.get("session") == caller,
            "session " + caller + " no longer owns coordinator-" + state["epic"] + " (now " +
            str(marker.get("claude_session")) + "); stop here")
    return caller


def open_launches(state):
    return [l["session"] for l in state["launches"] if l.get("verdict") is None]


def live_phases(state):
    """Phase sessions not yet settled by the coordinator: launched, neither judged nor retired.

    A settled session awaiting a remediation still holds its slot: a remediation resumes it
    without a launch, so counting only busy sessions would let the next launch exceed the cap.
    """
    return [l["session"] for l in state["launches"]
            if l.get("kind") == "phase" and l.get("verdict") is None and not l.get("retired")]


def pending_facts(state):
    """Facts the user accepted whose new-info session was never launched (§A6b).

    The yes is recorded before the coordinator goes back to waiting, so a restart, compaction
    or adoption in between still launches it rather than losing the user's confirmation.
    """
    return [{"session": l["session"], "fact": f["fact"], "run": f.get("run")}
            for l in state["launches"] for f in l.get("facts", [])
            if f.get("verdict") == "accepted" and not f.get("launched")]


def settle_cleared(state):
    """A ticket run that the owner cleared is over: its session is not waited on and holds no place."""
    from card import read_object
    for launch in state["launches"]:
        if launch.get("verdict") is not None:
            continue
        if launch.get("ticket"):
            marker = read_object(paths(state["root"], state["epic"])[0].parent / (launch["ticket"] + ".json"))
        else:                                # `wait` had not named its ticket yet
            marker = run_marker(state["root"], launch["session"])
        since = launch.get("since") or launch["launched"]       # a session resumed after the clear runs again
        if marker and marker.get("state") == "dismissed" and epoch(marker.get("dismissed_at")) > epoch(since):
            launch["verdict"] = "declined"
            launch["notes"].append({"verdict": "declined", "note": "the owner cleared its run", "at": stamp()})


def start(project, epic, session, non_interactive):
    """Begin or resume this epic's coordinator run; one live coordinator per epic per machine.

    The marker carries the stop guard's five keys, so a --non-interactive coordinator is held
    to its run exactly like a ticket. A marker that is running, fresh and owned by another
    session that is still listed refuses the start; a stale one, or one whose session ended,
    is adopted with its unfinished state.
    """
    from workflow import primary
    require(re.fullmatch(r"[A-Za-z0-9_-]+", epic or ""), "epic must be a ticket key such as STO-67")
    require(session, "NOTION_DEV_SESSION_ID missing; the SessionStart hook publishes it")
    root = primary(project)
    require_current(lanes.load_config(root))
    agents()                            # claude present and new enough, before anything is written
    marker_path, states = paths(root, epic)
    with state_lock(marker_path.with_suffix(".claim.lock"), 5):
        marker = read_json(marker_path) if marker_path.is_file() else None
        adopted = None
        state_path = None
        if marker and marker.get("state") == "running" and marker.get("claude_session") != session:
            owner = marker.get("claude_session")
            fresh = age_minutes(marker.get("heartbeat")) < STALE_MINUTES
            if fresh:
                # The other session's absence proves it ended only where the list shows
                # this one: a CLI that does not list the host's session proves nothing.
                require(session_live(session) and not session_live(owner),
                        "coordinator-" + epic + " is live in session " + str(owner) + " (heartbeat " +
                        str(marker.get("heartbeat")) + "); attach to that session, or, if it has ended, remove " +
                        str(marker_path) + " and re-invoke")
            adopted = owner
        if marker and marker.get("state_path") and Path(marker["state_path"]).is_file():
            candidate = read_json(marker["state_path"])
            if candidate.get("status") != "complete":
                state_path = Path(marker["state_path"])
        if state_path is None and states.is_dir():
            unfinished = sorted(p for p in states.glob(safe(epic) + "-*.json")
                                if read_json(p).get("status") != "complete")
            state_path = unfinished[-1] if unfinished else None
        resumed = state_path is not None
        if resumed:
            state = read_json(state_path)
            if adopted:
                state.setdefault("adopted", []).append({"from": adopted, "by": session, "at": stamp()})
            settle_cleared(state)
            for launch in state["launches"]:       # nobody told this coordinator of a block: `wait` says it again
                launch.pop("blocked_reported", None)
            state.update(status="running", cause=None, non_interactive=non_interactive, session=session)
        else:
            invocation = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + os.urandom(4).hex()
            state_path = states / (safe(epic) + "-" + invocation + ".json")
            state = {"epic": epic, "root": str(root), "mode": "serial", "non_interactive": non_interactive,
                     "invocation": invocation, "session": session, "started": stamp(), "launches": [],
                     "remediations": {}, "status": "running", "cause": None}
        atomic_json(state_path, state)
        atomic_json(marker_path, {"run": "coordinator-" + epic, "phase": "iterate", "state": "running",
                                  "non_interactive": non_interactive, "claude_session": session,
                                  "heartbeat": stamp(), "state_path": str(state_path)})
    return {"state": str(state_path), "marker": str(marker_path), "resumed": resumed,
            "open": open_launches(state), "pending_facts": pending_facts(state), "adopted_from": adopted}


def heartbeat(state, caller=None, terminal=None):
    """Rewrite the marker (its mtime is the stop guard's heartbeat); refuse a lost run."""
    caller = caller_session(caller)
    marker_path, _ = paths(state["root"], state["epic"])
    with state_lock(marker_path.with_suffix(".claim.lock"), 5):
        marker = read_json(marker_path)
        require(marker.get("claude_session") == caller,
                "session " + caller + " no longer owns coordinator-" + state["epic"] + " (now " +
                str(marker.get("claude_session")) + "); stop here")
        marker["heartbeat"] = stamp()
        if terminal:
            marker.update(state=terminal, phase=terminal)
        atomic_json(marker_path, marker)


def update(state_path, change, caller=None):
    """Apply `change(state)` under the state lock as its owner, write it, refresh the heartbeat."""
    state_path = Path(state_path)
    with state_lock(state_path.with_suffix(".lock"), 5):
        state = read_json(state_path)
        own(state, caller)
        result = change(state)
        atomic_json(state_path, state)
    heartbeat(state, caller)
    return result


def find_launch(state, session):
    found = next((l for l in state["launches"] if l["session"] == session), None)
    require(found, str(session) + " is not a launch of this coordinator run")
    return found


def bound_key(state, launch):
    """Remediations are counted per ticket; a follow-up counts toward the ticket it came from."""
    if launch.get("kind") == "followup" and launch.get("parent"):
        launch = find_launch(state, launch["parent"])
    return launch.get("ticket") or launch["session"]


def spend(state, key):
    used = state["remediations"].get(key, 0)
    require(used < REMEDIATION_BOUND, "remediation bound reached for " + key + " (" + str(REMEDIATION_BOUND) +
            " per ticket); escalate to the user instead of launching again")
    state["remediations"][key] = used + 1


def record_launch(state_path, kind, prompt, ticket, parent, fact=None, phase=None, role=None):
    """Launch one background session and record it before anything waits on it (§A3.1).

    A `phase` launch is one phase of one ticket (spec §5.5) and names its role, which picks
    the session's model and effort (roles.py, over the project's `models.<role>`). Only the
    build may start without a ticket key: `/notion-dev:work <epic>` selects it, and `wait` records the key
    from the run marker.
    """
    require(kind in KINDS, "launch kind must be one of " + ", ".join(sorted(KINDS)))
    if kind == "phase":
        require(phase in PHASES, "a phase launch names its --phase (" + ", ".join(PHASES) + ")")
        require(role, "a phase launch names its --role (one of " + ", ".join(sorted(roles.DEFAULTS)) + ")")
        require(ticket or phase == "build", "a " + str(phase) + " phase launch names its --ticket")
    else:
        require(phase is None, "--phase belongs to a --kind phase launch")
    state = read_json(state_path)
    own(state)
    config = lanes.load_config(state["root"])
    if kind == "phase":
        limit = parallel.settings(config)["max_concurrent"]
        busy = live_phases(state)
        require(len(busy) < limit, "parallel.maxConcurrent is " + str(limit) + " and " + str(len(busy)) +
                " phase session(s) are live (" + ", ".join(busy) + "); wait on one and judge it before launching another")
    model, effort = roles.resolve(config, role) if role else (None, None)
    if kind == "followup":
        require(parent, "a follow-up launch names the session it came from")
        spend(state, bound_key(state, find_launch(state, parent)))
    now = stamp()                       # before the spawn, as the resume paths do: a fast session
    launched = launch(state["root"], prompt, model, effort)   # may save its result before launch() returns
    record = {"id": launched["id"], "session": launched["session"], "kind": kind, "prompt": prompt,
              "ticket": ticket, "parent": parent, "launched": now, "since": now, "verdict": None, "notes": [],
              "relays": [], "remediations": [], "retired": False}
    if kind == "phase" or role:
        record.update(phase=phase, role=role, model=model, effort=effort)

    def change(current):
        if kind == "followup":
            spend(current, bound_key(current, find_launch(current, parent)))
        if fact:                        # the accepted fact this new-info session routes
            for entry in find_launch(current, parent).get("facts", []):
                if entry["fact"] == fact and entry["verdict"] == "accepted" and not entry.get("launched"):
                    entry["launched"] = record["session"]
        current["launches"].append(record)
    update(state_path, change)
    return record


def next_tier(launch):
    """The tier a failure's remediation resumes on, or None when there is no higher one.
    A role-less launch has no tier to change and keeps resuming as it was launched."""
    current = (launch.get("model"), launch.get("effort"))
    up = roles.escalate(*current)
    return None if current[0] is not None and up == current else up


def remediate(state_path, session, prompt, relay=False):
    """Send an instruction back to the ticket's own session (decision 12), within the bound.

    A failure's remediation is a retry, so it resumes on the next tier (`roles.escalate`, spec
    §5.6), recorded on the launch: later resumes keep it. With no higher tier it is refused
    (the owner decides). `relay` (a transient stop, a user decision, a declined approval,
    recording recovery: not a failure) keeps the session's tier.
    """
    state = read_json(state_path)
    own(state)
    target = find_launch(state, session)
    spend(state, bound_key(state, target))           # refuse before resuming anything
    since = stamp()
    tier = (target.get("model"), target.get("effort")) if relay else next_tier(target)
    require(tier is not None, "no higher tier: escalate to the owner (" + session + " already runs " +
            str(target.get("model")) + "/" + str(target.get("effort")) + "); --relay keeps it for a non-failure")
    model, effort = tier
    resume(state["root"], session, prompt, model, effort)

    def change(current):
        launch = find_launch(current, session)
        spend(current, bound_key(current, launch))
        launch["remediations"].append({"prompt": prompt, "at": since, "model": model, "effort": effort, "relay": relay,
                                       "from": {"model": launch.get("model"), "effort": launch.get("effort")}})
        launch.update(verdict=None, retired=False, since=since, model=model, effort=effort)
        return {"session": session, "remediations": current["remediations"][bound_key(current, launch)],
                "model": model, "effort": effort}
    return update(state_path, change)


def judge(state_path, session, verdict, note, fact=None, run=None):
    """Record the coordinator's verdict on a launch, or with `fact` its decision on a handed-off fact."""
    require(verdict in VERDICTS, "verdict must be one of " + ", ".join(sorted(VERDICTS)))

    def change(state):
        launch = find_launch(state, session)
        if fact:
            launch.setdefault("facts", []).append({"fact": fact, "verdict": verdict, "note": note, "run": run,
                                                   "launched": None, "at": stamp()})
            return
        launch["verdict"] = verdict
        launch["notes"].append({"verdict": verdict, "note": note, "at": stamp()})
    update(state_path, change)
    return {"session": session, "verdict": verdict, "fact": fact}


UNHELD = ("none-selected", "epic-complete")   # a build that selected no ticket built nothing


def held_for_escalation(state, launch):
    """A build session of a ticket stays listed until that ticket's record phase is accepted.

    A later review finding may still dispute one of its choices, and the answer must come from
    the session that made it, resumed under its own id (spec §5.5 escalation), not a copy. A
    build with no ticket, or whose result selected none, has nothing to answer for.
    """
    if launch.get("kind") != "phase" or launch.get("phase") != "build":
        return False
    if not launch.get("ticket") or launch.get("outcome") in UNHELD:
        return False
    return not any(l.get("kind") == "phase" and l.get("phase") == "record" and l.get("verdict") == "accepted"
                   and l.get("ticket") and l.get("ticket") == launch.get("ticket") for l in state["launches"])


def retire(state_path, session):
    """Stop the session after its judgment; it stays listed so the user can still resume it.

    Stopping is all retire ever does; `finish` removes retired sessions, except a build
    session still held for escalation (`held_for_escalation`).
    """
    state = read_json(state_path)
    own(state)
    launch = find_launch(state, session)
    if short_entry(launch["id"]):
        stop(launch["id"])

    def change(current):
        find_launch(current, session)["retired"] = True
    update(state_path, change)
    return {"session": session, "retired": True, "held_for_escalation": held_for_escalation(state, launch)}


def finish(state_path, status, cause):
    """End the run: remove every retired session, write the terminal status to state and marker.

    `complete` releases every escalation hold: no review will dispute anything again. A
    `stopped` run may be resumed, so it keeps its held build sessions listed and names them
    under `held`.
    """
    require(status in {"complete", "stopped"}, "finish status is complete or stopped")
    state = read_json(state_path)
    own(state)
    hold = (lambda launch: False) if status == "complete" else (lambda launch: held_for_escalation(state, launch))
    removed = []
    for launch in state["launches"]:
        if launch.get("retired") and not hold(launch) and short_entry(launch["id"]):
            remove(launch["id"])
            removed.append(launch["id"])
    held = [l["id"] for l in state["launches"] if l.get("retired") and hold(l)]
    kept = [l["id"] for l in state["launches"] if not l.get("retired")] + held
    with state_lock(Path(state_path).with_suffix(".lock"), 5):
        state = read_json(state_path)
        own(state)
        state.update(status=status, cause=cause, finished=stamp())
        atomic_json(state_path, state)
    heartbeat(state, terminal=status)
    return {"status": status, "cause": cause, "removed": removed, "kept": kept, "held": held}


# ---------------------------------------------------------------- waiting and outcomes

STARTUP_SECONDS = 120   # a just-launched entry lists no status or pid for a few seconds
EXEMPT = {".claude/notion-dev.config.json", ".mcp.json", ".claude/settings.local.json"}  # = workflow.preflight


def run_marker(root, session):
    """The ticket run marker this session owns, never a preflight or coordinator marker."""
    from workflow import local_dir
    found = []
    for path in (local_dir(Path(root)) / "runs").glob("*.json"):
        if path.name.startswith(("preflight-", "coordinator-")):
            continue
        try:
            marker = read_json(path)
        except (OSError, ValueError):
            continue
        if isinstance(marker, dict) and marker.get("claude_session") == session:
            found.append((path.stat().st_mtime, path, marker))
    if not found:
        return None
    _, path, marker = max(found, key=lambda item: item[0])
    return {**marker, "path": str(path)}


def agent_state(found, launched):
    """One word for the entry: busy | idle | blocked | failed | stopped | exited | missing | starting.

    `status` is the settle signal; `state` alone never is (fact 12). Measured: a permission prompt or dialog is
    `waiting` and `blocked`, with `waitingFor`; a session that has ended its turn with a question to the user is
    `idle` and `blocked`.
    """
    if found is None:
        return "missing"
    if found.get("state") in {"failed", "stopped"}:
        return found["state"]
    if found.get("status") == "waiting":
        return "blocked"
    if found.get("state") == "blocked" and found.get("status") != "idle":
        return "blocked"
    if found.get("status") in {"busy", "idle"}:
        return found["status"]
    if found.get("state") == "done":
        return "idle"
    return "starting" if age_minutes(launched) * 60 < STARTUP_SECONDS else "exited"


def epoch(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return 0.0


def recording(marker):
    """§A5.5 from the run's own record, not the result: the `record-result.json` that
    `workflow.py record-summary` wrote next to the runtime. `passed: None` means no record."""
    runtime_state = (marker or {}).get("runtime_state")
    if not runtime_state:
        return {"passed": None, "unresolved": [], "source": None}
    source = Path(runtime_state).parent / "record-result.json"
    try:
        result = read_json(source)
    except (OSError, ValueError):
        return {"passed": None, "unresolved": [], "source": str(source)}
    return {"passed": result.get("passed"), "unresolved": result.get("unresolved", []),
            "record": result.get("record", {}), "source": str(source)}


def wait(state_path, sessions, seconds=540, interval=15):
    """Block until a session settles or `seconds` pass; keeps the coordinator's marker fresh.

    Waiting happens here, never as model polling (spec §5.5): while nothing settles the whole
    answer is one short line, `{"outcome": "working", "session": id}` (`"sessions"` for several),
    and the coordinator calls again. Given several sessions (`--parallel`) it returns the first
    to settle, named by `session`; a session reported `blocked` is not reported again until its
    block changes, its state changes or it is resumed, so it never starves the others. When nothing but
    reported blocks is left at the end of a slice, the first is told once more with `again`: waiting on would
    have no end. A session with its result is `done` whatever the list says of it. One bounded slice per call, so the coordinator stays in the
    foreground and never ends its turn while a ticket works (anti-goal). A settled session counts
    as `done` only with a result file written since its latest launch or resume, and a run
    marker that is not still `running` (§A4, Review Focus 4). The startup grace also counts from
    that latest launch or resume.
    """
    sessions = [sessions] if isinstance(sessions, str) else list(sessions)
    require(sessions, "wait names at least one --session")
    state = read_json(state_path)
    caller = own(state)
    launches = {session: find_launch(state, session) for session in sessions}
    since = {session: launch.get("since") or launch["launched"] for session, launch in launches.items()}
    deadline = time.monotonic() + seconds
    session, unblocked, signature = None, set(), {}

    def ended(name):
        """(whether its result is of this launch, whether its run is over too)."""
        saved, marker = result_path(state["root"], name), run_marker(state["root"], name)
        fresh = saved.is_file() and saved.stat().st_mtime >= epoch(since[name]) - 1
        return fresh, fresh and (marker is None or marker.get("state") != "running")
    while True:
        heartbeat(state, caller)
        listed, stuck = agents(), []
        for name in sessions:
            found = next((e for e in listed if e.get("sessionId") == name), None)
            word = agent_state(found, since[name])
            if word == "blocked" and ended(name)[1]:
                word = "idle"
            if word != "blocked" and launches[name].get("blocked_reported"):
                unblocked.add(name)
            if word in {"busy", "starting"}:
                continue
            if word == "blocked":
                signature[name] = blocked_signature(found)
                if reported_block(launches[name], since[name]) == signature[name] and name not in unblocked:
                    stuck.append(name)
                    continue                    # already reported, unchanged: never ahead of the others again
            session = name
            break
        left = deadline - time.monotonic()
        if session or left <= 0:
            break
        time.sleep(min(interval, left))
    again = session is None and len(stuck) == len(sessions)
    if again:
        session, word = stuck[0], "blocked"
    if session and word == "blocked" or unblocked:
        def note(current):
            for name in unblocked:
                find_launch(current, name).pop("blocked_reported", None)
            if session and word == "blocked":
                find_launch(current, session)["blocked_reported"] = {"since": since[session], "signature": signature[session]}
        update(state_path, note, caller)
    if session is None:
        return {"outcome": "working", "session": sessions[0]} if len(sessions) == 1 else \
            {"outcome": "working", "sessions": sessions}
    launch = launches[session]
    saved = result_path(state["root"], session)
    marker = run_marker(state["root"], session)
    fresh, finished = ended(session)
    if word == "blocked":
        outcome = "blocked"
    elif finished:
        outcome = "done"
    elif word == "idle":
        outcome = "handback"
    elif word == "failed":
        outcome = "failed"
    else:
        outcome = "stopped"
    if marker and not launch.get("ticket") and marker.get("run"):
        ticket = marker["run"]

        def change(current):
            found = find_launch(current, session)
            moved = current["remediations"].pop(found["session"], 0)
            if moved:
                current["remediations"][ticket] = current["remediations"].get(ticket, 0) + moved
            found["ticket"] = ticket
        update(state_path, change, caller)
    return {"session": session, "settled": True, "agent_state": word, "outcome": outcome,
            "result": str(saved) if fresh else None, "run_marker": marker,
            "recording": recording(marker),
            **({"again": again, "attach": "claude attach " + launch["id"]} if outcome == "blocked" else {})}


def blocked_signature(found):
    """What a blocked entry is blocked on; a change is a new block, reported again."""
    found = found or {}
    return json.dumps([found.get("state"), found.get("status"), found.get("waitingFor")], sort_keys=True)


def reported_block(launch, since):
    """The signature `wait` last reported this launch blocked on, since its latest launch or resume."""
    reported = launch.get("blocked_reported") or {}
    return reported.get("signature") if reported.get("since") == since else None


def epic_goal(root, config, found):
    """`knowledge.py epic-goal` of an epic just read, with its brief as it is on origin."""
    import card
    import knowledge
    import ticket_model
    branches, rules, bundle = (card.dictionary(config.get(name)) for name in ("git", "convergence", "knowledge"))
    branch, folder = branches.get("prTargetBranch") or branches.get("baseBranch"), (bundle.get("dir") or "knowledge") + "/epic/"
    require(branch, "the settings name no `git.baseBranch`: run /notion-dev:setup")

    def git(*args):
        ok, out, error = card.git(list(args), root)
        require(ok, "the epic's brief on origin/%s could not be read: %s" % (branch, error))
        return out
    git("fetch", "origin", branch)
    ref, prefix = "origin/" + branch, folder + found["epic"]["key"] + "-"
    brief = next((name for name in git("-c", "core.quotePath=false", "ls-tree", "-r", "--name-only", ref, "--", folder).splitlines()
                  if name.startswith(prefix) and name.endswith(".md")), None)
    given = {"window": rules.get("rateWindow"), "threshold": rules.get("rateThreshold"), "budget": rules.get("briefBudget"),
             "retrieve_budget": bundle.get("retrieveBudget"), "retrieve_share": rules.get("briefRetrieveShare")}
    return knowledge.epic_goal(git("show", ref + ":" + brief) if brief else "", ticket_model.goal_lines(found["body"]), found, found["log"],
                               **{name: value for name, value in given.items() if value is not None})


def compatible(project, epic):
    """`--parallel`: the epic's tickets that may be started, as `parallel.batches` with the project's
    hotFiles and maxConcurrent, why the others may not,
    and why none may when the epic itself is in the way. A ticket that was begun here goes first; one that needs
    the owner is in `needs_owner`, and then there are no batches. Nothing runs beside a ticket that a live session
    or another machine works on, unless both name their files and share none. An epic whose goal is met, or that
    has to be planned again first, begins nothing new: `goal` holds the recommendation of `epic-goal`."""
    import ticket_model
    from route import begun_in
    from ticket_store import Refused, Store
    from workflow import primary
    root, epic = primary(project), epic.strip().upper()
    config = lanes.load_config(root)
    settings, store = parallel.settings(config), Store(project)
    found = store.epic(epic)
    board, closed = store.board, ticket_model.closed_to_work(store.board, epic)
    goal = {} if closed else epic_goal(root, config, found)
    ended = {"close": "the goal of %s is met: `tickets close-epic %s --open-tickets keep|drop` closes it" % (epic, epic),
             "rescope": "%s has to be planned again before its next ticket (references/scope.md, Selection)" % epic}.get(goal.get("recommendation"), "")
    files = {row["key"]: {"surface": ticket_model.surface(store.by_number[row["number"]]["body"])}
             for row in ticket_model.in_order(board, epic)}        # read now: `begun_in` reads single tickets again
    begun, passed, elsewhere, asked = [], {}, [], []
    for row, answer in [] if closed else begun_in(store, epic, "build", True):
        if answer["work"] == "elsewhere":
            elsewhere.append(row)
            passed[row["key"]] = answer["why"]
        elif answer["action"] in ("skip", "refuse"):
            asked.append({"key": row["key"], "why": answer["why"], "on_yes": answer.get("on_yes", [])})
        else:
            begun.append(row["key"])
    for row in ticket_model.together(board, epic, begun, passed)[0]:
        beside = next((other["key"] for other in elsewhere
                       if not parallel.compatible(files[row["key"]], files[other["key"]], settings["hot_files"])), "")
        if beside:
            passed[row["key"]] = "%s is being worked on, and the two may touch the same files (see their `## Surface`)" % beside
    asking = {row["key"] for row in asked}
    found, skipped = ticket_model.together(board, epic, [key for key in begun if key not in passed], passed)
    if ended:       # what was begun is still finished
        found = [row for row in found if row["key"] in begun]
    tickets = [{"key": row["key"], "waits_for": [] if row["key"] in begun else [b["key"] for b in row["waits_for"] if b["open"]],
                **files[row["key"]]} for row in found]
    return {"batches": [] if asked else parallel.batches(tickets, settings["hot_files"], settings["max_concurrent"]),
            "max_concurrent": settings["max_concurrent"], "skipped": [row for row in skipped if row["key"] not in asking],
            "needs_owner": asked, "reason": closed or ended,
            "goal": {"recommendation": goal["recommendation"], "rehome": [row["key"] for row in goal["rehome"]],
                     "notes": goal["errors"] + goal["rescope_pending"] + goal["release"]["warnings"]} if goal else None}


def workspace(project, ticket):
    """§A5.6 from git itself: the ticket's worktree and branch are gone, the primary is clean on its base."""
    from workflow import primary
    from runtime import git
    root = primary(project)
    prefix = "ticket/" + ticket + "-"
    branches = git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()
    trees, current = [], {}
    for line in git(root, "worktree", "list", "--porcelain").splitlines() + [""]:
        if line.startswith("worktree "):
            current = {"path": line[9:]}
        elif line.startswith("branch "):
            current["branch"] = line[len("branch refs/heads/"):]
        elif not line and current:
            trees.append(current)
            current = {}
    owned = lambda name: name == "ticket/" + ticket or name.startswith(prefix)
    config_path = root / ".claude/notion-dev.config.json"
    config = read_json(config_path) if config_path.is_file() else {}
    bases = [b for b in (config.get("git", {}).get(k) for k in ("prTargetBranch", "baseBranch")) if b]
    status = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all", "-z"],
                                     encoding="utf-8")
    dirty = [row for row in status.split("\0") if row and row[3:] not in EXEMPT]
    return {"worktree_gone": not any(owned(t.get("branch", "")) for t in trees[1:]),
            "branch_gone": not any(owned(b) for b in branches),
            "primary_on_base": bool(bases) and git(root, "branch", "--show-current") in bases,
            "primary_clean": not dirty}


# ---------------------------------------------------------------- phase chain

PHASE_PROMPT = "/notion-dev:work {key} --non-interactive --phase {phase}"
BUILD_QUESTION = ("A review of this ticket's PR disputes a choice this build made. Answer only this, as the "
                  "Escalation section of notion-dev's references/review-phase.md says: {questions}")
REVIEW_ANSWER = ("The build session answers your question, as the Escalation section of notion-dev's "
                 "references/review-phase.md says: {answer}")


def split_review(config):
    """`phases.splitReview`, default true: a product build ends at the open PR."""
    return (config.get("phases") or {}).get("splitReview", True) is not False


def next_phase(state, result, config=None):
    """What follows a phase session's result: the next phase to launch, or why there is none.

    Decided from the result's `phase` and `outcome` (spec §5.5), never from the lane alone:
    an internal build already reviewed and merged (it ends `phase: review`), and so has a
    product build under `phases.splitReview: false`. `action` names what the coordinator does:
    `launch` the next phase; `escalate` a question for the build session; `ask-owner` for
    owner questions and approvals; `blocked` on an external cause; `resume` the same session
    (stopped, failed, or a result that does not show the phase finished: never advanced);
    `judge` a resolved run by the standard; `end` when nothing was selected or the epic is done.
    """
    config = lanes.load_config(state["root"]) if config is None else config

    def reply(action, phase=None, prompt=None, role=None, **extra):
        return dict(phase=phase, prompt=prompt, role=role, action=action, escalate=action == "escalate", **extra)

    items = lambda key: [q for q in result.get(key) or [] if isinstance(q, dict)]
    to_build = [q.get("text") for q in items("questions") if q.get("to") == "build"]
    if to_build:
        return reply("escalate", questions=to_build)
    to_owner = [q.get("text") for q in items("questions") if q.get("to") == "owner"]
    approvals = items("approvals_needed")
    if to_owner or approvals:
        cause = "; ".join(["owner question: " + str(q) for q in to_owner] +
                          ["approval needed: " + str(a.get("phrase")) + " (" + str(a.get("reason")) + ")"
                           for a in approvals])
        return reply("ask-owner", questions=to_owner, approvals=approvals, cause=cause)
    outcome, phase, lane = result.get("outcome"), result.get("phase"), result.get("lane")
    pr, merged = result.get("pr"), result.get("merge_sha")
    if outcome == "blocked":
        causes = [str(b.get("cause")) for b in items("blocked")] or [result.get("notes") or "no cause given"]
        return reply("blocked", cause="blocked: " + "; ".join(causes))
    if outcome in ("none-selected", "epic-complete"):
        return reply("end", reason=outcome)
    if outcome == "resolved":
        return reply("judge")
    if outcome != "phase-done":
        return reply("resume", reason="outcome " + str(outcome) + ": continue this phase, never the next")
    if pr is None:
        return reply("resume", reason="phase-done without a PR number")
    if not result.get("ticket"):
        return reply("resume", reason="phase-done without a ticket key")
    then = lambda phase, role: reply("launch", phase, PHASE_PROMPT.format(key=result["ticket"], phase=phase), role)
    record = lambda: then("record", "record")
    if phase == "build":
        if lane != "internal" and split_review(config):
            return then("review", "review-product")
        if merged:
            return record()
        return reply("resume", reason="this build reviews and merges in its own session (lane " + str(lane) +
                     ", splitReview " + str(split_review(config)).lower() + ") but reports no merge_sha")
    if phase == "review":
        return record() if merged else reply("resume", reason="review phase-done without a merge_sha")
    return reply("resume", reason="phase-done for phase " + str(phase))


def fresh_result(state, launch):
    """The launch's result path when it was written since the latest launch or resume, else None."""
    saved = result_path(state["root"], launch["session"])
    since = launch.get("since") or launch["launched"]
    return saved if saved.is_file() and saved.stat().st_mtime >= epoch(since) - 1 else None


def phase_after(state_path, session):
    """`next_phase` for a launch, from its own fresh, valid result; anything less is a resume.

    No result since the latest launch or resume, an unreadable one, or one whose `problems`
    are not empty means the phase did not finish: the same session continues it (Review
    Focus 1), bounded by REMEDIATION_BOUND through `remediate`.
    """
    state = read_json(state_path)
    own(state)
    launch = find_launch(state, session)
    tier = lambda model, effort: {"model": model, "effort": effort}
    base = {"session": session, "ticket": launch.get("ticket"), "pr": None,
            "session_tier": tier(launch.get("model"), launch.get("effort")),
            "remediation_tier": tier(*next_tier(launch)) if next_tier(launch) else None}
    resume_it = lambda reason: dict(base, phase=None, prompt=None, role=None, action="resume", escalate=False,
                                    reason=reason)
    if fresh_result(state, launch) is None:
        return resume_it("no result since its latest launch or resume")
    try:
        view = result_view(state["root"], session)
    except Invalid as error:
        return resume_it(str(error))
    if view["problems"]:
        return resume_it("result problems: " + "; ".join(view["problems"]))
    def change(current):                # the ticket it built and how it ended, for held_for_escalation
        found = find_launch(current, session)
        found["outcome"] = view.get("outcome")
        if view.get("ticket") and not found.get("ticket"):
            found["ticket"] = view["ticket"]
    update(state_path, change)
    view = dict(view, ticket=view.get("ticket") or launch.get("ticket"))
    return dict(next_phase(state, view), session=session, ticket=view["ticket"],
                pr=view.get("pr"), session_tier=base["session_tier"], remediation_tier=base["remediation_tier"])


def mtime_ns(path):
    return path.stat().st_mtime_ns if path.is_file() else None


def escalate(state_path, review_session, build_session, seconds=540, interval=15):
    """Send a review session's question to the build session that made the choice, then the answer back.

    Spec §5.5: a finding that disputes a design choice resumes the build session by id for
    that question only. Repeatable, like `wait`: one call resumes the build with the
    question and waits one slice; a call while it works waits again; once it has written its
    answer (its result's `notes`) the build is stopped (still listed) and the review session is
    resumed with the answer. A build that settles without a new result is reported, not
    guessed at: the coordinator treats it by §4 and calls again.
    """
    state = read_json(state_path)
    own(state)
    review, build = find_launch(state, review_session), find_launch(state, build_session)
    require(review.get("kind") == "phase" and review.get("phase") == "review",
            review_session + " is not a review-phase session")
    require(build.get("kind") == "phase" and build.get("phase") == "build",
            build_session + " is not a build-phase session")
    require(review.get("ticket") and review.get("ticket") == build.get("ticket"),
            "the review and build sessions are not phases of the same ticket")
    root, ticket = state["root"], review["ticket"]
    pending = next((e for e in review.get("escalations", []) if e.get("answer") is None), None)
    if pending is None:
        asked_in = mtime_ns(result_path(root, review_session))
        questions = []
        if asked_in is not None and not any(e.get("review_result") == asked_in for e in review.get("escalations", [])):
            data = result_read(root, review_session)
            questions = [q.get("text") for q in data.get("questions") or []
                         if isinstance(q, dict) and q.get("to") == "build"]
        require(questions, "no question for the build session in " + review_session +
                "'s result since its last escalation")
        require(state.get("escalations", {}).get(ticket, 0) < ESCALATION_BOUND,
                "escalation bound reached for " + ticket + " (" + str(ESCALATION_BOUND) +
                " per ticket); take the dispute to the user")
        pending = {"build": build_session, "questions": questions, "review_result": asked_in,
                   "build_result": mtime_ns(result_path(root, build_session)), "asked": stamp(),
                   "answer": None, "answered": None}
        resume(root, build_session, BUILD_QUESTION.format(questions=" | ".join(questions)),
               build.get("model"), build.get("effort"))

        def asked(current):
            counts = current.setdefault("escalations", {})
            require(counts.get(ticket, 0) < ESCALATION_BOUND, "escalation bound reached for " + ticket)
            counts[ticket] = counts.get(ticket, 0) + 1
            find_launch(current, build_session).update(since=pending["asked"], retired=False)
            find_launch(current, review_session).setdefault("escalations", []).append(pending)
        update(state_path, asked)
    waited = wait(state_path, build_session, seconds, interval)
    report = {"stage": "build", "session": build_session, "outcome": waited["outcome"]}
    if waited["outcome"] == "working":
        return report
    answered = mtime_ns(result_path(root, build_session)) != pending["build_result"]
    if waited["outcome"] != "done" or not answered:
        return dict(report, outcome="handback" if waited["outcome"] == "done" else waited["outcome"])
    answer = (result_read(root, build_session).get("notes") or "").strip()
    require(answer, "the build session's new result carries no answer in `notes`; remediate it to answer "
            "the question there")
    if short_entry(build["id"]):
        stop(build["id"])                       # stopped, never removed: held for escalation
    since = stamp()
    resume(root, review_session, REVIEW_ANSWER.format(answer=answer), review.get("model"), review.get("effort"))

    def told(current):
        launch = find_launch(current, review_session)
        entry = next(e for e in launch["escalations"] if e.get("answer") is None)
        entry.update(answer=answer, answered=since)
        launch.update(since=since, verdict=None, retired=False)
        find_launch(current, build_session)["retired"] = True
    update(state_path, told)
    return {"stage": "review", "session": review_session, "outcome": "resumed", "answer": answer}


# ---------------------------------------------------------------- approval relay

NOT_TYPED = ("<command-", "<local-command-", "<task-notification")   # user rows the owner did not type as text


def user_answer(transcript, session, expect, asked_at):
    """The latest parent user row of `session`, typed after `asked_at`, reading exactly `expect`;
    with `expect` None, the FIRST such row with any text: the owner's answer to the question,
    never a later message.

    The same row rules as host_capture.user_approval: never an assistant, sidechain, meta,
    compact-summary or tool-result row. An AskUserQuestion answer is a tool result, so the
    coordinator asks in plain text and the user types the answer.
    """
    from host_capture import timestamp
    found = None
    with Path(transcript).open("rb") as stream:
        for raw in stream:
            if not raw.endswith(b"\n"):
                break
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if (row.get("type") != "user" or row.get("sessionId") != session or row.get("isSidechain")
                    or row.get("isMeta") or row.get("isCompactSummary") or row.get("toolUseResult") is not None):
                continue
            message = row.get("message", {})
            content = message.get("content")
            if isinstance(content, list):
                if not all(isinstance(c, dict) and c.get("type") == "text" for c in content):
                    continue
                content = "\n".join(c.get("text", "") for c in content)
            if message.get("role") != "user" or not isinstance(content, str) or not content.strip():
                continue
            if content.lstrip().startswith(NOT_TYPED):      # a slash command's echo or a task notification
                continue
            if expect is not None and content.strip() != expect.strip():
                continue
            try:
                when = timestamp(row["timestamp"])
            except (KeyError, TypeError, ValueError):
                continue
            if when >= asked_at and isinstance(row.get("uuid"), str) and row["uuid"]:
                found = {"uuid": row["uuid"], "text": content.strip(), "at": row["timestamp"]}
                if expect is None:
                    break
    return found


def relay(state_path, session, phrase, transcript, coordinator_session, asked_at, question=None):
    """Send the user's own reply into the owning session (§A6a): an approval phrase or an answer.

    With `phrase`, the approval: the phrase lands as a user message in the ticket's own session,
    which is what its approval capture requires. Only a phrase the user typed, verbatim, is ever
    sent: the answer is matched against the phrase itself, so nothing the user did not type can
    cross into the ticket. With `question` (one of the session's `questions[to=owner]`), the
    user's next message after `asked_at`, verbatim, is the answer. Either way the row it came from
    is recorded. A relay is not a remediation and does not spend the bound.
    """
    require((phrase is None) != (question is None), "relay sends either an approval --phrase or the answer to a "
            "--question, never both")
    state = read_json(state_path)
    require(not state.get("non_interactive"), "a --non-interactive coordinator never relays an approval or a "
            "question; stop with the cause and the session to attach to")
    require(coordinator_session and coordinator_session == state.get("session"),
            "the answer must come from this coordinator's own session (" + str(state.get("session")) + ")")
    own(state, coordinator_session)
    require(transcript and Path(transcript).is_file(), "the coordinator's transcript is unavailable "
            "($NOTION_DEV_TRANSCRIPT); a relay needs the user's answer as a transcript row")
    launch = find_launch(state, session)
    if question is not None:
        asked = [q.get("text") for q in result_read(state["root"], session).get("questions") or []
                 if isinstance(q, dict) and q.get("to") == "owner"]
        require(question in asked, "the session's result asks the owner no such question; relay only a "
                "question it asked")
    answer = user_answer(transcript, coordinator_session, phrase, asked_at)
    require(answer, "no matching user answer typed after the question; relay only what the user typed, never a "
            "composed approval")
    sent = phrase if question is None else answer["text"]
    since = stamp()
    resume(state["root"], session, sent, launch.get("model"), launch.get("effort"))

    def change(current):
        find_launch(current, session)["since"] = since
        find_launch(current, session)["relays"].append(
            {"phrase": phrase, "question": question, "user_message": answer["uuid"], "user_text": answer["text"],
             "answered": answer["at"], "at": stamp()})
    update(state_path, change, coordinator_session)
    return {"session": session, "relayed": sent, "user_message": answer["uuid"]}


def emit(result):
    print(json.dumps(result, ensure_ascii=False))
    return 0


def main():
    session = os.environ.get("NOTION_DEV_SESSION_ID", "")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("agents", help="the CLI's background-session list")
    commands.add_parser("now", help="epoch seconds, for relay --asked-at")
    p = commands.add_parser("start"); p.add_argument("--project", default="."); p.add_argument("--epic", required=True)
    p.add_argument("--session", default=session); p.add_argument("--non-interactive", action="store_true")
    p = commands.add_parser("launch"); p.add_argument("--state", required=True); p.add_argument("--prompt", required=True)
    p.add_argument("--kind", required=True, choices=sorted(KINDS)); p.add_argument("--ticket"); p.add_argument("--parent")
    p.add_argument("--fact", help="new-info: the accepted fact this launch routes")
    p.add_argument("--phase", choices=PHASES, help="phase: which phase of the ticket this session runs")
    p.add_argument("--role", choices=sorted(roles.DEFAULTS), help="the role that picks --model and --effort")
    p = commands.add_parser("next-phase"); p.add_argument("--state", required=True); p.add_argument("--session", required=True)
    p = commands.add_parser("escalate"); p.add_argument("--state", required=True)
    p.add_argument("--from", dest="source", required=True, help="the review session asking")
    p.add_argument("--to", dest="target", required=True, help="the build session that made the choice")
    p.add_argument("--seconds", type=int, default=540); p.add_argument("--interval", type=int, default=15)
    p = commands.add_parser("wait"); p.add_argument("--state", required=True)
    p.add_argument("--session", action="append", required=True, help="repeat to wait on several (--parallel)")
    p.add_argument("--seconds", type=int, default=540); p.add_argument("--interval", type=int, default=15)
    p = commands.add_parser("result-view"); p.add_argument("--project", default="."); p.add_argument("--session", required=True)
    p = commands.add_parser("compatible", help="--parallel: the tickets that may run together, in batches")
    p.add_argument("--project", default="."); p.add_argument("--epic", required=True)
    p = commands.add_parser("workspace"); p.add_argument("--project", default="."); p.add_argument("--ticket", required=True)
    p = commands.add_parser("remediate"); p.add_argument("--state", required=True); p.add_argument("--session", required=True)
    p.add_argument("--relay", action="store_true", help="not a failure: keep the session's model tier")
    p.add_argument("--prompt", required=True)
    p = commands.add_parser("relay"); p.add_argument("--state", required=True); p.add_argument("--session", required=True)
    p.add_argument("--phrase"); p.add_argument("--question", help="one of the session's questions to the owner")
    p.add_argument("--asked-at", type=float, required=True)
    p.add_argument("--transcript", default=os.environ.get("NOTION_DEV_TRANSCRIPT", ""))
    p.add_argument("--coordinator-session", default=session)
    p = commands.add_parser("judge"); p.add_argument("--state", required=True); p.add_argument("--session", required=True)
    p.add_argument("--verdict", required=True, choices=sorted(VERDICTS)); p.add_argument("--note", default="")
    p.add_argument("--fact", help="record a decision on this handed-off fact instead of the launch's verdict")
    p.add_argument("--run", help="with --fact and --verdict accepted: the fact's run: line, launched later")
    p = commands.add_parser("retire"); p.add_argument("--state", required=True); p.add_argument("--session", required=True)
    p = commands.add_parser("finish"); p.add_argument("--state", required=True)
    p.add_argument("--status", required=True, choices=["complete", "stopped"]); p.add_argument("--cause")
    args = parser.parse_args()
    if args.command == "agents":
        return emit({"agents": agents()})
    if args.command == "now":
        return emit({"epoch": time.time()})
    if args.command == "start":
        return emit(start(args.project, args.epic, args.session, args.non_interactive))
    if args.command == "launch":
        return emit(record_launch(args.state, args.kind, args.prompt, args.ticket, args.parent, args.fact,
                                  args.phase, args.role))
    if args.command == "next-phase":
        return emit(phase_after(args.state, args.session))
    if args.command in ("escalate", "wait"):
        result = escalate(args.state, args.source, args.target, args.seconds, args.interval) \
            if args.command == "escalate" else wait(args.state, args.session, args.seconds, args.interval)
        emit(result)
        return 1 if result["outcome"] == "working" else 0
    if args.command == "compatible":
        return emit(compatible(args.project, args.epic))
    if args.command == "result-view":
        return emit(result_view(args.project, args.session))
    if args.command == "workspace":
        return emit(workspace(args.project, args.ticket))
    if args.command == "remediate":
        return emit(remediate(args.state, args.session, args.prompt, args.relay))
    if args.command == "relay":
        return emit(relay(args.state, args.session, args.phrase, args.transcript,
                          args.coordinator_session, args.asked_at, args.question))
    if args.command == "judge":
        return emit(judge(args.state, args.session, args.verdict, args.note, args.fact, args.run))
    if args.command == "retire":
        return emit(retire(args.state, args.session))
    return emit(finish(args.state, args.status, args.cause))


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        sys.exit(2)
