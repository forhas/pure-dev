#!/usr/bin/env python3
"""Small workflow operations. No credentials or merge authority.

Run with knowledge.python. A run's ticket changes go through its journal (`record-run`, `ticket-pr`).
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from migrate import require_current
from runtime import RETIRED, RETIRED_SCHEMAS, Runtime, Invalid, atomic_json, git, read_json, require, state_lock, supported


RECORD_PAYLOAD_VERSION = 3
CHILD_SEPARATOR = ":child:"


def record_kind(operation, kinds):
    if operation in kinds:
        return kinds[operation]
    parent, separator, name = operation.rpartition(CHILD_SEPARATOR)
    if separator and parent in kinds and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", name):
        return kinds[parent]
    return None  # Unknown/legacy ids remain required; never guess ancestry.


def save_record_payload(path, kind, data, version=RECORD_PAYLOAD_VERSION):
    payload = {"record_payload_version": version, "kind": kind, "data": data}
    if path.exists():
        require(read_json(path) == payload,
                "record payload changed or legacy payload: reconcile before an explicit operation revision")
    else:
        atomic_json(path, payload)


def child_payload_path(directory, operation):
    return directory / ("child-" + hashlib.sha256(operation.encode("utf-8")).hexdigest() + ".json")


def json_input(path):
    """A real UTF-8 file or stdin works with native Windows Python; /dev/fd does not."""
    if path == "-":
        return json.load(sys.stdin)
    require(not str(path).startswith(("/dev/fd/", "/proc/")), "use a real JSON file or --payload - with stdin, not process substitution")
    return read_json(path)


def evidence_view(snapshot, directory, canonical_review=None):
    """One content-addressed full archive and one complete provider-facing value.

    Only a structured review has canonical recording facts that replace narrative.
    Unknown fields are retained, never silently summarized/cut.
    """
    raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode("utf-8")
    identity = hashlib.sha256(raw).hexdigest()
    path = directory / "evidence" / (identity + ".json")
    if not path.exists(): atomic_json(path, snapshot)
    require(read_json(path) == snapshot, "frozen evidence archive changed")
    data = snapshot
    if canonical_review is not None and data == canonical_review:
        data = {k: v for k, v in data.items() if k != "report"}
    return identity, {"archive": str(path), "archive_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "data": data}


def primary(project):
    lines = git(project, "worktree", "list", "--porcelain").splitlines()
    require(lines and lines[0].startswith("worktree "), "primary worktree unavailable")
    return Path(lines[0][9:]).resolve()


def spec_config(worktree):
    """The `specSources` settings of the worktree's committed config, or None.

    One tolerant file read, no git and no import: absent, unreadable or keyless means not opted in.
    """
    try:
        config = json.loads((Path(worktree) / ".claude/notion-dev.config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(config, dict) or not config.get("specSources"): return None
    from specs import sources
    return {"sources": sources(config), "python": (config.get("knowledge") or {}).get("python") or "python3"}    # the schema default


def same_path(a, b):
    """Windows paths compare case-insensitively; resolve() alone does not fold case."""
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def windows_path(path):
    """A drive letter (C:\\ or C:/) or a UNC/device prefix (\\\\server\\share, \\\\?\\C:\\)."""
    return re.match(r"[A-Za-z]:[\\/]|\\\\", str(path)) is not None


def on_windows():
    return os.name == "nt"


def other_system(path):
    """"Windows" or "WSL" when this is a path of the other system of a shared checkout, else "". What is no
    absolute path of either, such as a damaged record holds, belongs to neither."""
    if not isinstance(path, str): return ""
    if on_windows(): return "WSL" if re.match(r"/(?!/)", path) else ""
    return "Windows" if windows_path(path) else ""


def require_same_platform(path, ticket):
    """A worktree's git links name the platform that created it.

    `git worktree add` from Git for Windows writes `gitdir: C:/...`; from WSL it writes
    `/mnt/c/...`. Neither git can follow the other's link, so a run claimed on one side
    cannot be resumed on the other even though both see the same checkout.
    """
    require(not other_system(path), "run " + ticket + " was claimed from " + other_system(path).replace("WSL", "WSL/Linux") +
            " and its worktree's git links only resolve there; resume it from that platform")


def local_dir(root):
    path = root / ".claude/notion-dev"
    path.mkdir(parents=True, exist_ok=True)
    ignore = path / ".gitignore"
    if not ignore.exists():
        try:
            with ignore.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write("*\n")
        except FileExistsError:
            pass                              # another session created it just now
    return path


def now():
    return datetime.now(timezone.utc).isoformat()


PUSH_WAIT_SECONDS = 30      # a recording pushes within seconds of its commit; less than a claim waits for its lock


def push_pause():
    time.sleep(2)


def unpushed(root, config, patient=True):
    """`never_on_origin`, with patience for another run's recording that is between its commit and its push:
    it holds the primary lock of knowledge.py. Without one, a second look, as it can have ended just now."""
    lock, until, free = local_dir(Path(root)) / "locks/primary", time.monotonic() + PUSH_WAIT_SECONDS, False
    while True:
        said = never_on_origin(root, config)
        if not said or not patient or free or time.monotonic() >= until: return said
        free = not lock.is_dir()
        push_pause()


def never_on_origin(root, config):
    """What to do about commits that `origin` does not have on the branch tickets are merged into, or "".
    The merge of a ticket would part the two, and the recording after it stops there."""
    settings = config.get("git") or {}
    branch = settings.get("prTargetBranch") or settings.get("baseBranch")
    here, there = "refs/heads/" + str(branch), "refs/remotes/origin/" + str(branch)
    if not branch or not exists(root, here) or not exists(root, there): return ""
    ahead, behind = (int(git(root, "rev-list", "--count", span)) for span in (there + ".." + here, here + ".." + there))
    if not ahead: return ""
    at = '`git -C "%s" ' % Path(root).as_posix()
    return "%s has %s never pushed, so the result of a ticket could not be recorded after its merge. Push first: %s%spush origin %s`" % (
        branch, "1 commit that was" if ahead == 1 else "%d commits that were" % ahead,
        at + "pull --rebase origin " + branch + "`, then " if behind else "", at, branch)


def preflight(project, session, non_interactive=False):
    root = primary(project)
    directory = local_dir(root)
    invocation = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
    marker = directory / "runs" / ("preflight-" + re.sub(r"[^A-Za-z0-9._-]", "_", session or "unowned") + "-" + invocation + ".json")
    body = {"run": "preflight", "session": invocation, "phase": "preflight", "heartbeat": now(),
            "state": "running", "non_interactive": non_interactive,
            "claude_session": session, "cause": None, "flow": "lean"}
    atomic_json(marker, body)
    try:
        config = read_json(root / ".claude/notion-dev.config.json")
        require_current(config)
        from ticket_store import NOT_SET_UP
        require(isinstance(config, dict) and (config.get("tickets") or {}).get("repo"), NOT_SET_UP)
        status = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all", "-z"], encoding="utf-8")
        exempt = {".claude/notion-dev.config.json", ".mcp.json", ".claude/settings.local.json"}
        dirty = [row for row in status.split("\0") if row and row[3:] not in exempt]
        require(not dirty, "primary checkout is dirty; preserve changes and ask the user: " + repr(dirty))
        bases = [b for b in (config.get("git", {}).get(k) for k in ("prTargetBranch", "baseBranch")) if b]
        if bases:
            current = git(root, "branch", "--show-current")
            # Every session on this machine shares the primary; a branch left there shows
            # up in every other tab. A locked notion-dev writer moves it only briefly.
            require(current in bases, "primary checkout is on " + (current or "a detached HEAD") +
                    ", not " + " or ".join(dict.fromkeys(bases)) + "; another session, a locked "
                    "notion-dev writer or a person moved it -- ask the user, never switch it back yourself")
        return {"root": str(root), "marker": str(marker), "invocation": invocation,
                "config": str(root / ".claude/notion-dev.config.json"),
                "runtime": str(directory / "runtime" / invocation / "state.json"),
                "preexisting_status": status, "unpushed": unpushed(root, config, not non_interactive),
                **({"stop_protection": bool(session)} if non_interactive else {})}
    except Exception as error:
        body.update(state="stopped", cause=str(error), heartbeat=now())
        atomic_json(marker, body)
        raise


def legacy_runs(project):
    """Run markers this release cannot resume: a non-lean flow, or a runtime with a retired schema.

    Read-only, for the client move-over: only unfinished (running or stopped) runs are
    listed, since each still needs an older notion-dev to finish. Unreadable files are skipped.
    Only ticket run markers (`<KEY>-<id>.json`) are judged: a `preflight-*` marker and
    an epic run's `coordinator-*` marker share the directory, carry no `flow`, and are not
    ticket runs, so a missing `flow` means a pre-0.36 run only on a ticket marker.
    """
    runs = primary(project) / ".claude/notion-dev/runs"
    found = []
    for path in sorted(runs.glob("*.json")) if runs.is_dir() else []:
        if path.stem.startswith(("preflight-", "coordinator-")) or not re.fullmatch(r"[A-Za-z0-9_-]+-[0-9]+", path.stem):
            continue
        try:
            marker = read_json(path)
        except (OSError, ValueError):
            continue
        if not isinstance(marker, dict) or marker.get("state") not in {"running", "stopped"}:
            continue
        legacy = marker.get("flow") != "lean"
        if not legacy and marker.get("runtime_state"):
            try:
                legacy = read_json(marker["runtime_state"]).get("schema") in RETIRED_SCHEMAS
            except (OSError, ValueError, AttributeError):
                pass
        if legacy:
            found.append(str(path))
    return {"runs": found}


def marker_update(path, session, phase, state="running", cause=None):
    path = Path(path).resolve()
    require(state in {"running", "stopped", "complete"}, "invalid marker state")
    with state_lock(path.with_suffix(".claim.lock"), 5):
        marker = read_json(path)
        require(marker.get("claude_session") == session, "marker belongs to another host session")
        require(marker.get("state") != "complete", "terminal marker: resume-pr is required for explicit recovery")
        require(phase != "complete" or state == "complete", "phase-only completion is invalid; use workflow.py complete")
        require(state != "complete" or not marker.get("runtime_state"), "use workflow.py complete to validate a ticket's terminal transition")
        marker.update(phase=phase, state=state, cause=cause, heartbeat=now())
        atomic_json(path, marker)
    return marker


NOT_HERE = " Work on the other machine that was not committed or not pushed is not here."


def exists(root, ref):
    return subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "--quiet", ref], capture_output=True).returncode == 0


def holds(root, commit, other):
    """Whether `commit` has everything that `other` has."""
    return subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", other, commit], capture_output=True).returncode == 0


def pushed_branches(root, ticket, base):
    """[(branch, commit, whether the base has it)] of the ticket on the remote, newest first. Moves no ref."""
    found = {}
    for line in git(root, "ls-remote", "--heads", "origin", *("refs/heads/" + name for name in (
            base, "ticket/" + ticket, "ticket/" + ticket + "-*"))).splitlines():
        commit, ref = line.split("\t", 1)
        found[ref[len("refs/heads/"):]] = commit
    names = [name for name in found if name != base]
    if not names: return []
    git(root, "fetch", "--no-tags", "--refmap=", "origin", *("refs/heads/" + name for name in found))
    names.sort(key=lambda name: (int(git(root, "show", "-s", "--format=%ct", found[name])), name), reverse=True)
    return [(name, found[name], base in found and holds(root, found[base], found[name])) for name in names]


def never_pushed(root, ticket, base, pushed):
    """The ticket's local branches with commits that neither the base nor `pushed` has."""
    there = list(pushed) + (["refs/remotes/origin/" + base] if exists(root, "refs/remotes/origin/" + base) else [])
    names = git(root, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/ticket/" + ticket, "refs/heads/ticket/" + ticket + "-*").splitlines()
    return [name for name in names if git(root, "rev-list", "--max-count=1", "refs/heads/" + name, "--not", *there)]


def keep_local(root, branch, commit):
    """Stop where going on from `commit` would leave work behind that is on this machine only."""
    if not exists(root, "refs/heads/" + branch): return
    place = None
    for line in git(root, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "): place = line[9:]
        require(line != "branch refs/heads/" + branch, branch + " is checked out in " + str(place) + ": go on there")
    require(holds(root, commit, "refs/heads/" + branch),
            "the local branch " + branch + " has commits that were never pushed: push or rename it first")


def catch_up_worktree(worktree, branch, pushed, commit):
    """A resumed worktree gets the commits pushed elsewhere, when nothing here is in their way."""
    if not pushed: return "There is no pushed branch of this ticket, so it goes on from this worktree." + NOT_HERE
    if holds(worktree, "HEAD", commit): return "This worktree has all that was pushed to " + pushed + "." + NOT_HERE
    if pushed == branch and holds(worktree, commit, "HEAD"):
        try:
            git(worktree, "merge", "--ff-only", commit)
            return "Went on from the last pushed commit " + commit[:9] + " of " + pushed + "." + NOT_HERE
        except subprocess.CalledProcessError: pass
    return (pushed + " has commits that are not in this worktree (up to " + commit[:9] + "), and work here is in their way: "
            "nothing was changed, bring them together first." + NOT_HERE)


def release_claim(project, ticket):
    """Give the ticket's claim back. One sentence; never an error, since what the caller did stands."""
    from ticket_store import Store
    try:
        return Store(project).release(ticket).message
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return ("The claim of %s may still be on GitHub: %s Run this command again, or, while the ticket is open, "
                "`tickets move %s ready`." % (ticket, str(error).rstrip(". ") + ".", ticket))


def is_mine(store, claim):
    return bool(claim) and (claim["machine"], claim["checkout"]) == (store.me["machine"], store.me["checkout"])


def lost_claim(store, ticket):
    """After a take-over that failed: a sentence on the claim it replaced, "" if this call replaced none."""
    former = (store.first[2] if store.first else {}).get(ticket)
    if not former or is_mine(store, former) or not (store.landed or store.landed is None and store.claims_stale): return ""
    return (" The claim of " + former["machine"] + (" is gone" if store.landed else " may be gone") +
            ": this take-over replaced it. Claim the ticket again, here or there.")


def former_run(marker, runtime_path):
    """The marker of the ticket's run here, or None. A finished one gives way to a new run: its runtime stays."""
    old = read_json(marker) if marker.exists() else None
    if old and old.get("state") in ("complete", "dismissed"):
        former = old.get("runtime_state")
        if not isinstance(former, str) or Path(former).resolve() != Path(runtime_path).resolve():
            return None
    return old


def claim(project, preflight_marker, ticket, title, runtime_path, resume=False, take_over=False):
    """One claim on GitHub, then the worktree, under a process-death-safe lock. A ticket that may not be
    taken gives `passed: False`, before any Git change."""
    from card import NOT_MERGED
    from github import Unavailable
    from ticket_store import Refused, Store
    root = primary(project)
    directory = local_dir(root)
    config = read_json(root / ".claude/notion-dev.config.json")
    key = config["project"]["key"]
    require(re.fullmatch(r"[A-Za-z0-9_-]+", key) and re.fullmatch(re.escape(key) + r"-[0-9]+", ticket),
            "ticket must match the configured project key and numeric id")
    number = ticket[len(key) + 1:]
    prefix = config.get("worktree", {}).get("prefix", "{name}-{key}-{id}").format(name=config["project"]["name"], key=key, id=number)
    require(prefix not in {"", ".", ".."} and not any(c in prefix for c in "/\\:\x00"), "unsafe worktree prefix")
    worktree = root.parent / (root.name + "-worktrees") / prefix
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].rstrip("-") or "ticket"
    branch = "ticket/" + ticket + "-" + slug
    marker = directory / "runs" / (ticket + ".json")
    preflight_marker = Path(preflight_marker).resolve()
    require(preflight_marker.parent == marker.parent and preflight_marker.name.startswith("preflight-"),
            "preflight marker must belong to this primary checkout")
    pending = read_json(preflight_marker)
    require(pending.get("state") == "running", "preflight has already stopped")
    # Another session's claim speaks to GitHub and makes a worktree while it holds the lock.
    with state_lock(marker.with_suffix(".claim.lock"), 60):
        old = former_run(marker, runtime_path)
        if old:
            owner = old.get("claude_session")
            if not resume and old.get("state") == "running" and (not owner or owner != pending.get("claude_session")):
                return {"passed": False, "claimed_elsewhere": True,
                        "reason": "another session on this machine works on " + ticket + " in " + str(old.get("worktree"))}
            require(resume, "existing run; use explicit resume, never replace its runtime")
            require(old.get("flow") == "lean", "the " + str(old.get("flow") or "pre-0.36") + " build flow was " + RETIRED)
            require(old.get("state") != "running" or old.get("session") == pending["session"],
                    "run is owned by a live or unconfirmed session; obtain explicit takeover and stop its workers first")
            runtime_path = old["runtime_state"]
            require(not Runtime(runtime_path).summary()["end_to_end"]["unaccounted_workers"],
                    "resolve outstanding workers before taking over the run")
            require_same_platform(old["worktree"], ticket)
            worktree, branch = Path(old["worktree"]), old["branch"]
        # A retired runtime is refused by `summary` above (resume) or `ready` below (new claim).
        identity = read_json(runtime_path)
        require(identity["ticket"] == ticket, "runtime belongs to another ticket")
        require(not old or pending.get("claude_session"),
                "a takeover needs the actual host session in preflight --session")
        # A resume is a takeover: the ticket may have been read by an earlier owner (read again after).
        require(Runtime(runtime_path).ready(takeover=bool(old))["passed"], "requirements/readiness must pass before claiming")
        submodules, citations, start, pushed, commit, alone = "", None, "", "", "", []
        if old:
            require(worktree.exists() and git(worktree, "branch", "--show-current") == branch,
                    "resume worktree missing or on another branch; `/notion-dev:work " + ticket + "` finds the pull request if there is one")
        else:
            ahead = pending.get("non_interactive") and unpushed(root, config)
            if ahead: return {"passed": False, "reason": ahead}
            require(not worktree.exists(), "existing unowned worktree %s%s; inspect rather than overwrite" % (
                worktree, " (%s)" % NOT_MERGED if marker.exists() and read_json(marker).get("merged") is False else ""))
        # The branch the PR will actually target, which is what the implementation
        # must be written and tested against. Every other consumer in this plugin
        # already reads it this way -- `run-ticket.md`, `epic-doc`,
        # `knowledge` -- and the legacy flow states the reason outright: with the
        # two differing, `baseBranch` alone "would misstate the PR's contents". The
        # lean flow has no unconditional pre-implementation sync to catch it later.
        base = config["git"].get("prTargetBranch") or config["git"]["baseBranch"]
        store = Store(root)
        try:
            if not old: store.may_claim(ticket, take_over)
            found = pushed_branches(root, ticket, base) if take_over or not old else []
            if old: pushed, commit = found[0][:2] if found else ("", "")
            else:
                # In the base, or squash-merged: then its commits are not there, but its pull request ended at or after them.
                merged = {}
                for name, last, in_base in found:
                    if in_base or any(head == last or holds(root, head, last) for head in store.merged_heads(name, base)): merged[name] = last
                    else:
                        pushed, commit = name, last
                        break
                if pushed:
                    keep_local(root, pushed, commit)
                    branch = pushed
                else:
                    require(not exists(root, "refs/heads/" + branch) or branch in merged and holds(root, merged[branch], "refs/heads/" + branch),
                            "the local branch " + branch + " already exists: rename it, or push it to go on from it")
                    # Beside a merged branch of that name: commits pushed onto it would mix with the merged ones.
                    plain, count = branch, 1
                    while branch in merged or count > 1 and exists(root, "refs/heads/" + branch):
                        count += 1
                        branch = plain + "-" + str(count)
                alone = [name for name in never_pushed(root, ticket, base, [last for _, last, _ in found]) if name != branch
                         and not any(holds(root, head, "refs/heads/" + name) for head in store.merged_heads(name, base))]
            claimed = store.claim(ticket, identity["run"], take_over).message
        except Refused as error:
            held = store.claims.get(ticket)
            return {"passed": False, "reason": str(error) + lost_claim(store, ticket),
                    "claimed_elsewhere": bool(held) and not is_mine(store, held)}
        except Unavailable as error:
            raise Unavailable(str(error) + lost_claim(store, ticket), error.until) from error
        if not old:
            here = exists(root, "refs/heads/" + branch)
            before = git(root, "rev-parse", "refs/heads/" + branch) if here else ""
            try:
                git(root, "fetch", "origin")
                if pushed and here:
                    git(root, "worktree", "add", str(worktree), branch)
                    git(worktree, "merge", "--ff-only", commit)
                elif pushed: git(root, "worktree", "add", "--no-track", str(worktree), commit, "-b", branch)
                else: git(root, "worktree", "add", str(worktree), "origin/" + base, "-b", branch)
                if pushed: start = "Went on from the last pushed commit " + commit[:9] + " of " + pushed + "." + NOT_HERE
                elif merged: start = "What was pushed to " + ", ".join(merged) + " is already merged, so it starts from origin/" + base + "." + (NOT_HERE if take_over else "")
                elif take_over: start = "There is no pushed branch of " + ticket + ", so it starts from origin/" + base + "." + NOT_HERE
                if alone: start = (start + " Commits of " + ticket + " that were never pushed are here on " + ", ".join(alone) + ".").strip()
                submodules = init_submodules(worktree)
                specs = spec_config(worktree)
                if specs:    # opt-in only: a bad citation stops here, before anything is built
                    from specs import digests
                    from specs import Uninitialised
                    text = Path(identity["requirements"]["source"]).read_text(encoding="utf-8")
                    try:
                        citations = digests(specs["sources"], text, worktree, specs["python"])
                    except Uninitialised as error:    # init_submodules is never fatal; review still checks
                        submodules = "%s%scited spec IDs were not checked: %s" % (submodules, "; " if submodules else "", error)
            except Exception as error:
                # Nothing points at these yet (no marker), so a retry would refuse them as unowned.
                left = undo_worktree(root, worktree, branch, before)
                if (store.claims.get(ticket) or {}).get("sha") in store.own:
                    said = release_claim(root, ticket)
                    if "may still be on GitHub" in said: left.append(said)
                gone = lost_claim(store, ticket).strip()
                if gone: left.append(gone)
                why = getattr(error, "stderr", "")
                if not left and not why: raise
                raise Invalid(" ".join([str(error) + (": " + why.strip() if why else "")] + left)) from error
        elif take_over: start = catch_up_worktree(worktree, branch, pushed, commit)
        body = {**pending, "run": ticket, "session": identity["run"], "worktree": str(worktree), "branch": branch,
                "phase": "implementation", "heartbeat": now(), "runtime_state": str(runtime_path)}
        with Runtime(runtime_path).transaction() as state:
            state["host_session"] = pending.get("claude_session") or state.get("host_session")
            state.pop("ticket_refresh", None)
            state.pop("record_recovery", None)
            if citations is not None: state["spec_citations"] = citations
        atomic_json(marker, body)
        preflight_marker.unlink()
    result = {"marker": str(marker), "worktree": str(worktree), "branch": branch,
              "runtime": str(runtime_path), "resumed": bool(old), "claim": claimed}
    if start: result["start"] = start
    if submodules: result["submodules"] = submodules
    return result


def undo_worktree(root, worktree, branch, before):
    """Take back what a failed claim made. `before` is the branch's commit if it was here already."""
    left = []
    def quietly(*args):
        try: git(root, *args)
        except (OSError, subprocess.SubprocessError) as error:
            left.append("Still to undo: git " + " ".join(args) + " (" + (getattr(error, "stderr", "") or str(error)).strip() + ").")
    if worktree.exists(): quietly("worktree", "remove", "--force", str(worktree))
    if before:
        if git(root, "rev-parse", "refs/heads/" + branch) != before: quietly("branch", "-f", branch, before)
    elif exists(root, "refs/heads/" + branch): quietly("branch", "-D", branch)
    return left


def init_submodules(worktree):
    """A fresh worktree has empty submodule directories; populate them, bounded and never fatal.

    Returns "" when there is nothing to do or it worked, else a warning the run must report so
    the user can initialise them from local clones instead of the network.
    """
    if not (Path(worktree) / ".gitmodules").exists(): return ""
    try:
        done = subprocess.run(["git", "-C", str(worktree), "submodule", "update", "--init", "--recursive"],
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=120,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.TimeoutExpired):
        return "submodules not initialised in the worktree; initialise them before building"
    return "" if done.returncode == 0 else "submodules not initialised in the worktree; initialise them before building"


def remove_worktree(project, worktree):
    """Delete a ticket worktree only from outside it, forcing only what git refuses when clean.

    A session moved into the worktree (EnterWorktree) still has it as its working
    directory until ExitWorktree. Removing it from there strands the shell: measured on
    Linux, it falls back to $HOME. Windows is unmeasured; the directory is likely in use.
    """
    root = primary(project)
    target = Path(worktree)
    require(not same_path(target, root), "refusing to remove the primary checkout")
    listed = [line[9:] for line in git(root, "worktree", "list", "--porcelain").splitlines()
              if line.startswith("worktree ")]
    require(any(same_path(target, path) for path in listed),
            "not a registered worktree of this repository: " + str(target))
    try:
        here = Path.cwd()
    except OSError:
        here = None
    require(here is not None, "this shell's working directory no longer exists; ExitWorktree (keep) first")
    inside = same_path(here, target) or any(same_path(parent, target) for parent in here.resolve().parents)
    require(not inside, "this session is inside the worktree it is removing; call ExitWorktree with "
            "action keep (or run from the primary checkout) first, then rerun")
    dirty = git(target, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none")
    require(not dirty, "worktree has uncommitted work; preserve it, never force-remove: " + dirty)
    # git refuses any worktree holding a populated submodule, clean or not. The status above
    # already proved this one clean, submodule content included, so only that case forces.
    populated = [re.match(r".[0-9a-f]+ (.+?)(?: \(.*\))?$", line).group(1)
                 for line in git(target, "submodule", "status", "--recursive").splitlines()
                 if line and not line.startswith("-")]
    # --force also deletes ignored files inside those submodules (a local .env, say), which a
    # plain removal would never reach; leave that call to the user.
    ignored = [path + ": " + row for path in populated
               for row in git(target / path, "status", "--porcelain", "--ignored", "--untracked-files=all").splitlines()]
    require(not ignored, "a submodule holds ignored files that removal would delete; preserve them, never force-remove: "
            + "; ".join(ignored))
    git(root, "worktree", "remove", *(["--force"] if populated else []), str(target))
    container, container_removed = target.parent, False
    if container.name == root.name + "-worktrees":
        try:
            container.rmdir()
            container_removed = True
        except OSError:
            pass  # another ticket's worktree is still there
    return {"removed": str(target), "container_removed": container_removed}


def resume_pr(project, preflight_marker, ticket, runtime_path, worktree, branch, merged=False, take_over=False):
    """Bind the ticket's pull request to its original invocation, including post-cleanup recovery.

    `merged` is looked up on GitHub, never taken from the caller. A run here has the pull request of its own
    branch only, and a merged one only if the merge came after its start. A ticket held elsewhere gives
    `passed: False`; an open pull request takes the claim nobody has. A running foreign owner is never stolen.
    """
    from route import began, latest, pulls
    from ticket_store import Refused, Store
    root = primary(project)
    recorded = {}
    marker = local_dir(root) / "runs" / (ticket + ".json")
    require(re.fullmatch(r"[A-Za-z0-9_-]+-[0-9]+", ticket), "invalid ticket key")
    pending_path = Path(preflight_marker).resolve()
    require(pending_path.parent == marker.parent and pending_path.name.startswith("preflight-"),
            "preflight marker must belong to this primary checkout")
    pending = read_json(pending_path)
    require(pending.get("state") == "running", "preflight has already stopped")
    runtime_path = Path(runtime_path).resolve()
    identity = supported(read_json(runtime_path))
    require(identity["ticket"] == ticket, "runtime ticket/schema mismatch")
    require(pending.get("claude_session"), "recovery needs the actual host session in preflight --session")
    with state_lock(marker.with_suffix(".claim.lock"), 60):
        old = former_run(marker, runtime_path)
        if old:
            require(old.get("flow") == "lean" and Path(old["runtime_state"]).resolve() == runtime_path,
                    "resume must retain the original lean runtime")
            if old.get("worktree") and not merged:
                require_same_platform(old["worktree"], ticket)
            same_host = bool(pending.get("claude_session")) and old.get("claude_session") == pending["claude_session"]
            require(old.get("state") != "running" or same_host,
                    "another session owns this run; resolve ownership before resume")
        require(not Runtime(runtime_path).summary()["end_to_end"]["unaccounted_workers"],
                "resolve outstanding workers before resuming")
        if old and old.get("branch") not in (None, branch):
            return {"passed": False, "reason": "the run of %s here works on branch %s, not on %s" % (ticket, old["branch"], branch)}
        if merged:
            found = pulls(root, ticket, branch)
            still, request = latest(found, "OPEN"), latest(found, "MERGED", began(identity) if old else "")
            if still or not request:
                return {"passed": False, "reason": "%s has no merged pull request of this run from the branch %s%s" % (
                    ticket, branch, ": #%d is still open" % still["number"] if still else "")}
            recorded = {"pr": request["number"], "merge_sha": (request.get("mergeCommit") or {}).get("oid")}
        worktree = Path(worktree).resolve()
        if not merged:
            require(worktree != root and worktree.is_dir(), "OPEN PR requires its own worktree")
            require(git(worktree, "branch", "--show-current") == branch, "PR worktree branch mismatch")
            # Each phase is a new host session; a ticket read by an earlier owner is expected here.
            require(Runtime(runtime_path).ready(takeover=True)["passed"], "requirements/readiness must pass before review")
        store = Store(root)
        try:
            (store.claim_record if merged else store.claim)(ticket, identity["run"], take_over)
        except Refused as error:
            elsewhere = bool(store.claims.get(ticket)) and not is_mine(store, store.claims[ticket])
            return {"passed": False, "claimed_elsewhere": elsewhere, "reason": str(error) + (
                " `/notion-dev:work %s` offers that." % ticket if elsewhere else "")}
        body = {**pending, "run": ticket, "session": identity["run"], "runtime_state": str(runtime_path),
                "worktree": str(worktree), "branch": branch, "phase": "record" if merged else "review"}
        with Runtime(runtime_path).transaction() as state:
            state.pop("completed", None)  # Explicit verified PR recovery; budgets/journal unchanged.
            state["host_session"] = pending.get("claude_session") or None
            state.pop("ticket_refresh", None)
            state["record_recovery"] = merged
        atomic_json(marker, body)
        pending_path.unlink()
    return {"marker": str(marker), "runtime": str(runtime_path), "worktree": str(worktree), "branch": branch, **recorded}


def verify_config(state, project, worktree, depends=(), outputs=()):
    root = primary(project)
    config = read_json(root / ".claude/notion-dev.config.json")
    steps = config.get("verify", {}).get("steps", [])
    require(isinstance(steps, list) and all(isinstance(s, dict) and isinstance(s.get("cmd"), str)
            and s["cmd"].strip() and isinstance(s.get("name"), str) for s in steps),
            "verify.steps must contain name/cmd objects")
    require(steps, "no verification configured; establish task-appropriate checks before completion")
    extra = {}
    for entry in outputs:
        name, sep, path = entry.partition("=")
        require(sep and path and name in {s["name"] for s in steps}, "output must be STEP=PATH for a configured step")
        extra.setdefault(name, []).append(path)
    runtime = Runtime(state)
    receipts = []
    for step in steps:
        command = step["cmd"]
        paths = step.get("outputs", [])
        require(isinstance(paths, list) and all(isinstance(p, str) and p for p in paths), "step outputs must be path strings")
        receipt = runtime.verify(worktree, command, reuse=True, depends=depends, outputs=paths + extra.get(step["name"], []))
        receipts.append({"name": step["name"], **{k: receipt.get(k, []) for k in ("verification", "exit_code", "duration_seconds", "log", "reused", "changed_during_verification", "outputs", "output_errors")}})
        if receipt["exit_code"] != 0 or receipt["changed_during_verification"] or receipt.get("output_errors"):
            return {"passed": False, "receipts": receipts}
    return {"passed": True, "receipts": receipts}


def resume_view(state, worktree=None):
    """Read-only handoff: references and unresolved state, not another conversation.

    No ownership, authority, budget or journal mutation. The runtime remains the
    canonical archive; this view must be regenerated after adopting its ownership.
    """
    from runtime import digest, revision, findings_accounted
    identity = supported(read_json(state))
    workers = list(identity["workers"].values())
    reviews = [w for w in workers if w["role"] == "completeness"]
    latest = next((w for w in reversed(reviews) if not w["terminated"]), None)
    inventory = identity.get("requirements") or {}
    source = identity.get("ticket_source") or {}
    directory = Path(state).resolve().parent
    return {"runtime": str(Path(state).resolve()), "runtime_sha256": digest(state),
            "run": identity["run"], "ticket": identity["ticket"], "schema": identity["schema"],
            "stage": identity.get("stage"), "lane": identity.get("lane"), "completed": identity.get("completed", False),
            "revision": revision(worktree) if worktree else None,
            "requirements": {"count": len(inventory.get("items", [])), "source": inventory.get("source"),
                             "url": source.get("url"),
                             "source_sha256": inventory.get("source_sha256"),
                             "instruction": "Read the full current ticket and inventory before review/implementation; never infer AC from this index."},
            "context": str(directory / "context.md") if (directory / "context.md").exists() else None,
            "review": ({"worker": latest["id"], "accepted": bool(latest.get("accepted")),
                        "findings_accounted": findings_accounted(latest), "packet": latest["packet"],
                        "revision": latest["revision"], "instruction": "Use result-view and its complete pages for unresolved findings; preserve dispositions."} if latest else None),
            "attempts": {"full": sum(not w.get("previous") for w in reviews),
                         "delta": sum(bool(w.get("previous")) for w in reviews),
                         "authorized_corrections": sum(bool(r.get("authority")) for r in identity.get("review_allowances", []))},
            "outstanding_workers": [w["id"] for w in workers if not w["terminated"] and not w.get("accepted")],
            "record_plan": str(directory / "record/plan.json") if (directory / "record/plan.json").exists() else None,
            "record_outcomes": {v["operation"]: v["outcome"] for v in identity.get("record_journal", [])},
            "approval_transfer": False,
            "instruction": "Reuse this invocation, not its conversation. Resolve workers/ownership, then use claim --resume or resume-pr. Then read the ticket again with runtime.py ticket under the new host session. Do not copy approval phrases or reset budgets. After verified merge use record-next, not a new review."}


def review_prepare(state, project, worktree, files, previous=None, depends=(), outputs=(), remove_inputs=(), inputs_file=None, corrections=None):
    """One final-revision verification boundary, shared by full and delta reviews."""
    from runtime import revision, digest
    require(revision(worktree)["clean"], "commit preparation/corrections before review verification")
    Runtime(state).check_review_budget(previous, worktree, remove_inputs)
    if inputs_file:
        from review_inputs import validate
        managed = validate(state, worktree, inputs_file, live=True)
        require(not set(files) & set(managed) and not set(remove_inputs) & set(managed), "cannot override managed review inputs")
        if previous:
            prior = read_json(state)["workers"][previous]["files"]
            old_sources = set(read_json(prior["review_inputs"]["path"])["sources"]) if "review_inputs" in prior else set()
            require(old_sources <= set(managed) | set(remove_inputs), "refresh or explicitly remove previous typed sources; never inherit stale ones")
        files = {**files, **managed}
    else:
        identity = read_json(state)
        require(not identity.get("review_inputs"), "bound review inputs require --inputs; do not fall back to stale files")
        # Caller-supplied diff/PR files would skip the merge gate's live-PR freshness check.
        raise Invalid("reviews require typed --inputs from review-inputs")
    correction_preflight = None
    if previous:
        from corrections import batch
        checked = batch(state, previous, worktree, inputs_file, corrections)
        if not checked["passed"]: return {**checked, "action": "complete-correction-batch"}
        if corrections:
            # Author preflight is not authoritative review input. Inheriting this
            # worksheet would bind the next allowance to the previous worksheet and
            # falsely expand/invalidate scope on every correction round.
            correction_preflight = {k: checked[k] for k in ("checklist", "sha256", "binding")}
    verified = verify_config(state, project, worktree, depends, outputs)
    if not verified["passed"]: return verified
    keys = [r["verification"] for r in verified["receipts"]]
    manifest = Path(state).resolve().parent / "verification-evidence" / ("review-" + hashlib.sha256(json.dumps(keys).encode()).hexdigest() + ".json")
    data = {"verifications": keys, "receipts": [{k: v for k, v in r.items() if k != "reused"} for r in verified["receipts"]]}
    if manifest.exists():
        # `reused` describes this call, not the evidence itself.
        require(read_json(manifest) == data, "verification manifest changed")
    else: atomic_json(manifest, data)
    inputs = dict(files)
    require("verification_receipts" not in inputs, "verification_receipts is runtime-owned")
    if previous:
        identity = read_json(state)
        prior = identity["workers"][previous]
        receipts = {r["log"]: r for r in identity.get("verifications", [])}
        fresh = {receipts[r["log"]]["command_sha256"]: r["log"] for r in verified["receipts"]}
        for name, source in prior["files"].items():
            old = receipts.get(source["path"])
            if name not in inputs and name not in remove_inputs and old and old["command_sha256"] in fresh:
                inputs[name] = fresh[old["command_sha256"]]
    inputs["verification_receipts"] = str(manifest)
    result = Runtime(state).prepare("completeness", inputs, worktree, previous=previous, remove_inputs=remove_inputs)
    return {"passed": True, **result, "verification": str(manifest), "verification_sha256": digest(manifest),
            "correction_preflight": correction_preflight}


def places(project):
    """Asks the Board, once and only if needed: raises for a key that is no ticket, and says whether an epic takes one
    more, counting those it was asked about before. A frozen payload could not be corrected."""
    from ticket_store import Refused, Store
    board, asked = [], Counter()
    def ask(keys=(), epic=""):
        if not (keys or epic): return True
        if not board:
            store = Store(project); store.load()
            board.append(store)
        board[0].check(keys)
        try: board[0].check(epic=epic, more=asked[epic] + 1)
        except Refused: return False
        asked[epic] += 1
        return True
    return ask


def record_plan(state, facts_file, review_worker=None):
    """Prepare immutable payloads; execute with provider tools, then journal readback."""
    facts = json_input(facts_file)
    identity = supported(read_json(state))
    source = identity.get("ticket_source")
    if source:
        # A takeover clears refresh receipts but not this binding; never write from it.
        require(source["session"] == identity.get("host_session"),
                "ticket source predates this host session; run runtime.py ticket again before recording")
    reviews = [w for w in identity["workers"].values() if w["role"] == "completeness" and not w["terminated"]]
    require(not any(k in facts for k in ("requirements", "review", "verification")),
            "worker-bound recording derives requirements/review/verification; do not copy them into facts")
    if not reviews and not review_worker and identity.get("record_recovery"):
        # Verified MERGED recovery may have no runtime history. Do not invent
        # an accepted verdict, or require a pre-merge worker after the merge.
        facts.update(requirements=identity.get("requirements") or {"status": "unknown"},
                     review={"status": "unknown", "evidence": "No accepted runtime review survives; merge does not establish coverage."},
                     release_obligations=["Unknown: independent review evidence unavailable; verify release readiness explicitly."])
    else:
        require(reviews and reviews[-1]["id"] == review_worker and reviews[-1].get("accepted"),
                "record-plan requires the final accepted --review-worker, not a consume envelope")
        accepted = reviews[-1]
        facts.update(requirements=accepted["requirements"], review=accepted["result"])
    facts["verification"] = {"receipts": identity.get("verifications", []),
                             "status": "recorded" if identity.get("verifications") else "unknown"}
    required = ("ticket", "ticket_url", "pr_url", "merge_sha", "base", "merged_at", "strategy", "requirements", "verification", "review")
    require(all(facts.get(k) for k in required), "record facts are incomplete")
    require(re.fullmatch(r"[0-9a-f]{40}", facts["merge_sha"]), "full verified merge SHA required")
    output = Path(state).resolve().parent / "record"
    output.mkdir(exist_ok=True)
    pool = {}
    reviews = [w for w in identity["workers"].values() if w["role"] == "completeness" and w.get("accepted") and not w["terminated"]]
    canonical = reviews[-1]["result"] if reviews else None
    for name in ("requirements", "verification", "review"):
        key, view = evidence_view(facts[name], output, canonical)
        pool[key] = view
        facts[name] = {"evidence_id": key}
    if reviews:
        accepted = reviews[-1]["result"].get("recording")
        require(accepted is not None, "accepted review lacks canonical recording facts; preserve legacy recovery explicitly")
        facts["knowledge_delta"] = accepted["technical_delta"]
        facts["accepted_claim_corrections"] = accepted["claim_corrections"]
        facts["release_obligations"] = accepted["release_obligations"]
    from ticket_model import KEY
    epic, followups = facts.get("epic") or None, facts.get("followups") or []
    require(epic is None or re.fullmatch(KEY, str(epic)), "epic is the epic's key, or null")
    if followups:       # made here, so that a gap shows before anything is written
        from lanes import load_config
        from recording import followup_body
        require(facts.get("project_root"), "follow-ups need project_root: its config says where they go")
        convergence = load_config(facts["project_root"]).get("convergence", {})
        origin = {"ticket": facts["ticket"], "epic": epic, "pr_url": facts["pr_url"]}
        # What a plan decided stays, whatever GitHub says by the time it is made again.
        frozen = output / "epic-record.json"
        decided = read_json(frozen)["data"].get("followups", []) if frozen.exists() else []
        if len(decided) == len(followups):
            followups = [followup_body(packet, convergence, origin, lambda _: bool(made["epic"]))
                         for packet, made in zip(followups, decided)]
        else:
            place = places((identity.get("ticket_source") or {}).get("project") or facts["project_root"])
            packets, followups = followups, []
            for packet in packets:
                followups.append(followup_body(packet, convergence, origin, lambda epic: place(epic=epic)))
                place(keys=packet.get("waits_for", []) + ([packet["lands_with"]] if packet.get("lands_with") else []))
    payloads = {
        "ticket-status": {"status": "implemented"},
        "ticket-resolution": {k: facts[k] for k in required if k != "ticket"},
        "epic-record": {"ticket": facts["ticket"], "epic": epic, "pr_url": facts["pr_url"], "merged_at": facts["merged_at"],
                        "title": bound_title(state), "followups": followups,
                        "done": [entry["fact"] if isinstance(entry, dict) else entry for entry in facts.get("knowledge_delta", [])] if reviews else []},
        "cleanup": {"merge_sha": facts["merge_sha"], "worktree": facts.get("worktree"), "branch": facts.get("branch"), "base": facts["base"]},
        "knowledge-delta": {"merge_sha": facts["merge_sha"], "facts": facts.get("knowledge_delta", [])},
        "post-merge-hooks": {"merge_sha": facts["merge_sha"], "hooks": facts.get("hooks", [])},
        "epic-brief": {"epic": facts.get("epic"), "ticket": facts["ticket"], "pr_url": facts["pr_url"], "merge_sha": facts["merge_sha"]},
    }
    payloads["ticket-resolution"].update(evidence=pool, release_obligations=facts.get("release_obligations", []),
                                          accepted_claim_corrections=facts.get("accepted_claim_corrections", []))
    payloads["knowledge-delta"].update(accepted_claim_corrections=facts.get("accepted_claim_corrections", []),
                                         release_obligations=facts.get("release_obligations", []))
    targets = {"epic-record": facts.get("epic_url") or facts.get("epic") or "none:epic",
               "epic-brief": facts.get("brief_path") or facts.get("epic_url") or facts.get("epic") or "none:epic",
               "cleanup": facts.get("worktree") or "none:worktree",
               "knowledge-delta": facts.get("knowledge_dir") or "none:knowledge",
               "post-merge-hooks": facts.get("project_root") or "none:hooks"}
    runtime = Runtime(state)
    operations = []
    for name, payload in payloads.items():
        path = output / (name + ".json")
        save_record_payload(path, name, payload)
        operation = facts["ticket"] + ":" + facts["merge_sha"] + ":" + name
        check = runtime.record_check(operation, targets.get(name, facts["ticket_url"]), path)
        operations.append({**check, "kind": name, "payload": str(path),
                           "requires_children": name in {"ticket-status", "ticket-resolution"}
                           or (name == "epic-record" and bool(followups or epic))
                           or (name == "post-merge-hooks" and bool(facts.get("hooks")))})
    atomic_json(output / "plan.json", operations)
    return {"plan": str(output / "plan.json"), "operations": operations}


BUILT = {"ticket-status", "ticket-resolution", "epic-record"}     # record-build declares their ticket changes


def record_view(state, name, field=None):
    """Complete scoped evidence, selected mechanically from the frozen parent pool."""
    plan = read_json(Path(state).resolve().parent / "record/plan.json")
    operation = next(p["operation"] for p in plan if p["kind"] == "ticket-resolution")
    data = record_input(state, operation, field=name)["data"][name]
    if isinstance(data, dict) and set(data) == {"evidence_id"}:
        pool = record_input(state, operation, field="evidence")["data"]["evidence"]
        data = pool[data["evidence_id"]]["data"]
    if field is not None:
        require(isinstance(data, dict) and field in data, "unknown evidence field")
        data = data[field]
    return {"operation": operation, "section": name, "field": field, "data": data}


def record_next(state, begin=False):
    """One pending operation, in the existing plan order; no new scheduler/state. A refused ticket change holds
    up its own parent only, and is named at the end."""
    plan, refused = read_json(Path(state).resolve().parent / "record/plan.json"), []
    for parent in plan:
        current = record_input(state, parent["operation"])
        if current["action"] == "skip": continue
        if parent.get("requires_children"):
            binding = read_json(state).get("record_child_sets", {}).get(parent["operation"])
            if not binding:
                scoped = current["data"]
                if parent["kind"] == "ticket-resolution":
                    # The builder consumes the full canonical evidence in code. The host
                    # needs facts/obligations, not a dumped archive pool or opaque IDs.
                    scoped = {k: v for k, v in scoped.items() if k not in {"evidence", "review", "requirements", "verification"}}
                    review = record_view(state, "review")["data"]
                    scoped["recording"] = (review.get("recording") if isinstance(review, dict) else None) or {
                        "status": "unknown", "instruction": "Use record-view --name review for the complete legacy evidence; do not infer coverage."}
                return {"operation": parent["operation"], "target": parent["target"], "action": "plan-children",
                        "kind": parent["kind"], "data": scoped,
                        "builder": "record-build" if parent["kind"] in BUILT else None,
                        "instruction": "Run the builder it names. Other kinds declare the COMPLETE write set with record-children. record-view retrieves specific additional evidence; never dump/truncate the archive pool."}
            require(hashlib.sha256(Path(binding["path"]).read_bytes()).hexdigest() == binding["sha256"], "child write set changed")
            held = len(refused)
            for child in read_json(binding["path"]):
                operation = parent["operation"] + CHILD_SEPARATOR + child["name"]
                pending = record_input(state, operation)
                if pending["action"] == "refused":
                    refused.append({k: pending[k] for k in ("operation", "target", "reason")})
                    break
                if pending["action"] != "skip":
                    # record-run begins these itself, never here.
                    local = "local_command" in pending["data"] or is_ticket_call(operation, pending["data"])
                    return {**record_input(state, operation, begin=begin and not local),
                            "executor": "record-run" if local else "host"}
            if len(refused) > held: continue
            return {"operation": parent["operation"], "action": "confirm-children",
                    "provider_id": "confirmed-child-set:" + binding["sha256"]}
        return record_input(state, parent["operation"], begin=begin)
    if refused:
        return {"action": "refused", "operations": refused,
                "instruction": "Report each reason and that this change is not on the ticket. record-run --operation makes "
                               "it once its cause is gone. If that never happens, the owner ends the run with dismiss-run."}
    return {"action": "complete", "instruction": "Run record-summary and validated completion."}


def record_build(state, parent):
    """Freeze the ticket changes of a planned parent, made from the canonical facts."""
    from recording import epic_writes, ticket_writes
    current = record_input(state, parent)
    require(current["action"] == "execute", "builder only plans new writes; reconcile existing attempts")
    directory = Path(state).resolve().parent / "record"
    kind = next((p["kind"] for p in read_json(directory / "plan.json") if p["operation"] == parent), None)
    require(kind in BUILT, "common builder handles ticket writes; other complete write sets use record-children")
    source, inventory, review = "", None, None
    if kind == "ticket-resolution":
        inventory, review = (record_view(state, name)["data"] for name in ("requirements", "review"))
        if review.get("recording"): source = Path(inventory["source"]).read_text(encoding="utf-8")
    if kind == "epic-record":
        writes, missing = epic_writes(current["data"], current["target"]), []
        require(writes, "there is nothing to record on an epic")
    else: writes, missing = ticket_writes(kind, read_json(state)["ticket"], current["target"], current["data"], source, inventory, review)
    path = directory / (kind + "-writes.json")
    if path.exists(): require(read_json(path) == writes, "builder intent changed; reconcile existing plan")
    else: atomic_json(path, writes)
    return {**record_children(state, parent, path), "writes": str(path), "criteria_without_a_box": missing,
            "instruction": "record-next returns each change; record-run makes it."}


def changed_lines(worktree, base, config=None):
    """Filing criterion 3's size: added+deleted lines, minus paths the project declares generated."""
    from scope import is_generated
    globs = read_json(config).get("convergence", {}).get("generatedPaths", []) if config else []
    out = subprocess.run(["git", "-C", str(worktree), "diff", "--numstat", "-z", "--no-renames", base + "...HEAD"],
                         capture_output=True, encoding="utf-8", errors="surrogateescape", check=True).stdout
    # `-z` paths are raw bytes: decode reversibly so a non-UTF-8 name is still counted, and
    # escape it only when reported, where strict UTF-8 output would otherwise fail.
    counted, excluded = 0, {}
    for line in out.split("\0"):
        if not line: continue
        added, deleted, path = line.split("\t", 2)
        n = 0 if added == "-" else int(added) + int(deleted)  # binary files carry no line count
        if is_generated(path, globs):
            excluded[path.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")] = n
        else: counted += n
    return {"changed_lines": counted, "excluded_generated": excluded, "generated_paths": globs}


PR_BODY_BUDGET = 3000


def pr_body_path(state):
    """The run's frozen PR body, beside its runtime: the build renders it, review's gate reads it."""
    return Path(state).resolve().parent / "pr-body.md"


def render_pr_body(facts_file, output=None, config=None, state=None):
    from recording import pr_body
    require((output is None) != (state is None), "pr-body takes exactly one of --output and --state")
    convergence = read_json(config).get("convergence", {}) if config else {}
    body = pr_body(json_input(facts_file), convergence.get("figureUnits", ()))
    budget = convergence.get("prBodyBudget", PR_BODY_BUDGET)
    target = Path(output) if state is None else pr_body_path(state)
    if state is not None:                 # script-owned: a correction replaces it, the gate compares live
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=str(target.parent), prefix=".pr-body-")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream: stream.write(body)
        os.replace(temporary, str(target))
    # Never overwrite a hand-edited body by accident; corrections use a new file.
    elif target.exists(): require(target.read_text(encoding="utf-8") == body, "PR output exists with different content; use a new output path")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8", newline="\n") as stream: stream.write(body)
    result = {"body": str(target.resolve()), "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
              "characters": len(body), "budget": budget,
              "instruction": "Review actual facts and mandatory disclosures. Rendering is not verification. Freeze this exact body as pr_body; do not append a review-history narrative."}
    if len(body) > budget:
        result["warning"] = ("body is %d characters, over the %d budget: move reasoning and rejected "
                             "alternatives to the knowledge capture and cite artifacts instead" % (len(body), budget))
    return result


TICKET_OPS = ("create", "comment", "tick", "move", "accept", "close_epic")


def is_ticket_call(operation, data):
    return CHILD_SEPARATOR in operation and "ticket_call" in (data or {})


def marker_id(operation):
    """The journal's id as the id in a comment's hidden marker; one that does not fit there becomes its hash."""
    from ticket_model import IDENT
    return operation if re.fullmatch(IDENT, operation) else hashlib.sha256(operation.encode("utf-8")).hexdigest()


def ticket_call(state, operation, call):
    """(op, args) for the store. Checked before it is frozen: a wrong call could never be made nor changed."""
    import inspect
    from ticket_model import KEY
    from ticket_store import KINDS, MOVES, TYPES, VERDICTS, Store
    require(isinstance(call, dict) and set(call) == {"op", "args"} and isinstance(call["args"], dict),
            "ticket_call needs op and an args object")
    op, args = call["op"], dict(call["args"])
    require(op in TICKET_OPS, "there is no ticket_call op %s: use %s" % (json.dumps(op), ", ".join(TICKET_OPS)))
    ours = {"create": {"once": marker_id(operation), "leave_gone": True}, "comment": {"ident": marker_id(operation)},
            "move": {"leave_closed": True}, "tick": {"leave_changed": True}}.get(op, {})
    for named, value in ours.items():
        require(named not in args, op + ": the journal gives " + named)
        args[named] = value
    try:
        inspect.signature(getattr(Store, op)).bind(None, **args)
    except TypeError as error:
        raise Invalid("ticket_call %s: %s" % (op, error))
    for name, value in args.items():
        if name in {"to_decide", "leave_closed", "leave_changed", "leave_gone"}: fits = isinstance(value, bool)
        elif name == "waits_for": fits = isinstance(value, list) and all(isinstance(key, str) for key in value)
        elif name == "verdicts": fits = isinstance(value, dict) and all(v in VERDICTS for v in value.values())
        else: fits = isinstance(value, str) and value in {"kind": KINDS, "to": MOVES, "type": TYPES + ("epic",)}.get(name, (value,))
        require(fits, "ticket_call %s: %s does not fit" % (op, name))
    if op == "accept" or op == "move" and args["to"] == "ready":        # `ready` accepts too
        key = args["key"].strip().upper()
        require(re.fullmatch(KEY, key) and key != read_json(state)["ticket"].upper(),
                "a run never accepts the ticket it works on, and names another one by its key")
        require(args.get("seen", "").strip(), op + " needs `seen`, the text_sha of the text to accept")
    return op, args


def with_made(state, operation, text):
    """`{{follow-up-1}}` as a link to the ticket that the change of that name, of the same parent, made."""
    from ticket_model import KEY
    latest = {e["operation"]: e for e in read_json(state)["record_journal"]}
    def link(found):
        made = latest.get(operation.split(CHILD_SEPARATOR)[0] + CHILD_SEPARATOR + found.group(1))
        if made is None: return found.group()
        require(made["outcome"] == "confirmed", "make %s first: this text names its ticket" % found.group(1))
        return "[%s](%s)" % (re.search(KEY, made["provider_id"]).group(), made["provider_id"].split()[-1])
    return re.sub(r"\{\{(follow-up-[0-9]+)\}\}", link, text)


def change_ticket(state, operation, target, sha, op, args):
    """One journaled ticket change. The store finds what is already done, so running it again is safe and
    is what settles a lost reply."""
    from github import Unavailable
    from ticket_store import Refused, Store
    state = Path(state).resolve()
    runtime = Runtime(state)
    def entries(data): return [e for e in data["record_journal"] if e["operation"] == operation]
    def refused(reason): return {"operation": operation, "passed": False, "reason": reason,
                                 "instruction": "Report it. Run it again only after its cause is gone."}
    known = len(entries(read_json(state)))
    # One at a time: two that create the same ticket at once could both miss the other's.
    with state_lock(state.with_suffix(".tickets.lock"), 60):
        data = read_json(state)
        before = entries(data)[-1]
        if before["outcome"] == "confirmed":
            return {"operation": operation, "action": "skip", "receipt": before["provider_id"]}
        if before["outcome"] == "failed" and len(entries(data)) > known:    # refused while this one waited
            return refused(before["provider_id"])
        began = before["outcome"] in {"planned", "failed"}
        if began: runtime.record_op(operation, target, "attempted", data_sha256=sha)
        store = None
        try:
            store = Store((data.get("ticket_source") or {}).get("project") or state.parent)
            receipt = made_change(store, op, args)
        except Refused as error:
            runtime.record_op(operation, target, "failed", str(error), sha)
            return refused(str(error))
        except Unavailable as error:
            if getattr(store, "made", False):
                runtime.record_op(operation, target, "unknown-outcome", str(error), sha)
            elif began:
                runtime.record_op(operation, target, before["outcome"], before["provider_id"], sha, unsent=True)
            raise
        runtime.record_op(operation, target, "confirmed", receipt, sha)
        return {"operation": operation, "passed": True, "receipt": receipt}


def made_change(store, op, args):
    """The receipt: what the ticket is now, and its address."""
    done, same = getattr(store, op)(**args), "No change: "
    return ("" if store.made or done.message.startswith(same) else same) + done.message + " " + done.tickets[0]["url"]


def ticket_pr(state, url):
    """The run's one `pr` comment names its pull request. A new address is a new journal operation, because
    a confirmed one is final, but it changes the same comment."""
    require(re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/pull/[0-9]+", url), "--url takes the pull request's address on GitHub")
    runtime = Runtime(state)
    with runtime.transaction() as data: pass
    comment, sha = data["ticket"] + ":" + data["run"] + ":pr", hashlib.sha256(url.encode("utf-8")).hexdigest()
    latest = {e["operation"]: e for e in data["record_journal"] if e["operation"].startswith(comment + ":")}
    former = list(latest)
    if former and latest[former[-1]]["data_sha256"] == sha: operation = former.pop()
    else:
        operation = comment + ":" + str(len(former) + 1)
        runtime.record_op(operation, data["ticket"], "planned", data_sha256=sha)
    result = change_ticket(state, operation, data["ticket"], sha, "comment", {
        "key": data["ticket"], "kind": "pr", "ident": marker_id(comment), "text": "Pull request: " + url})
    for old in former if result.get("passed", True) else ():
        if latest[old]["outcome"] != "confirmed":
            runtime.record_op(old, data["ticket"], "confirmed", "replaced by " + url, latest[old]["data_sha256"])
    return result


def record_run(state, operation):
    """Make a planned ticket change, or run a local hook, after durable begin. No shell interpolation."""
    current = record_input(state, operation)
    if current["action"] != "skip" and is_ticket_call(operation, current["data"]):
        op, args = ticket_call(state, operation, current["data"]["ticket_call"])
        if op == "comment": args["text"] = with_made(state, operation, args["text"])
        return change_ticket(state, operation, current["target"], current["data_sha256"], op, args)
    if current["action"] != "execute": return current
    plan = read_json(Path(state).resolve().parent / "record/plan.json")
    kinds = {p["operation"]: p["kind"] for p in plan}
    require(operation not in kinds and record_kind(operation, kinds) == "post-merge-hooks",
            "record-run is only for declared local hook children")
    command = current["data"].get("local_command")
    require(isinstance(command, dict) and isinstance(command.get("argv"), list) and command["argv"]
            and all(isinstance(v, str) and v for v in command["argv"])
            and isinstance(command.get("cwd"), str) and Path(command["cwd"]).is_dir(),
            "local hook requires argv strings and an existing cwd; Claude skills use the host instead")
    log = child_payload_path(Path(state).resolve().parent / "record", operation + ":execution").with_suffix(".log")
    # A concurrent dispatcher that began first leaves this begin at reconcile: never launch.
    require(record_input(state, operation, begin=True)["action"] == "execute",
            "another dispatcher began this hook; reconcile it instead of launching")
    try:
        with log.open("wb") as output:
            proc = subprocess.run(command["argv"], cwd=command["cwd"], stdout=output,
                                  stderr=subprocess.STDOUT, timeout=900,
                                  env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        receipt = {"operation": operation, "exit_code": proc.returncode, "log": str(log),
                   "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest()}
        if proc.returncode:
            record_outcome(state, operation, "unknown-outcome", "local hook failed; inspect effects before retry")
        else:
            record_outcome(state, operation, "confirmed", "local-exit-0:" + receipt["log_sha256"])
        return {**receipt, "passed": proc.returncode == 0}
    except BaseException:
        record_outcome(state, operation, "unknown-outcome", "local execution interrupted; reconcile before retry")
        raise


def record_observed(state, operation, receipt):
    """Do not invent a historical begin for an effect discovered after dispatch."""
    current = record_input(state, operation)
    # After begin, an effect must bind to its actual host receipt; an "unjournaled"
    # observation there would let confirmation skip that check.
    require(current["action"] == "execute", "record-observed is only for an effect found before begin")
    require(isinstance(receipt, str) and receipt.strip(), "observed effect requires readback evidence")
    rt = Runtime(state)
    entry = rt.record_op(operation, current["target"], "unknown-outcome",
                         "unjournaled effect; reconcile: " + receipt, current["data_sha256"])
    # Provenance, not the caller-settable provider_id text, marks this reconciliation.
    with rt.transaction() as data:
        data.setdefault("unjournaled_observations", {})[operation] = entry
    return entry


def record_receipt(state, operation, transcript, session, call_id=None):
    """Bind a host-mediated attempt to its real tool exchange, not a guessed ID.

    A successful tool transport is not proof that a provider write had its intended
    effect. The host still checks the response/readback before record-outcome.
    """
    from host_capture import exchange, timestamp, latest_call, calls_since
    current = record_input(state, operation)
    require(current["action"] == "reconcile", "begin the operation before host dispatch")
    identity = read_json(state)
    require(identity.get("host_session") == session, "foreign host session")
    expected = current["data"].get("host_call")
    require(isinstance(expected, dict) and set(expected) == {"name", "input"}, "planned host_call missing")
    attempts = [e for e in read_json(state)["record_journal"] if e["operation"] == operation and e["outcome"] == "attempted"]
    # Two identical writes after one begin may both have taken effect; never keep only one.
    candidates = calls_since(transcript, session, expected["name"], expected["input"], attempts[-1]["wall"]) if attempts else []
    # An explicit call ID is not trusted to rule out an observed post-begin write.
    if attempts and (len(candidates) != 1 or (call_id and call_id not in candidates)):
        # A delivered error response stays retryable; an undelivered result is still
        # possible side-effect evidence and keeps the no-replay quarantine.
        def failed(candidate):
            try:
                exchange(transcript, session, candidate)
                return False
            except ValueError as error:
                return "failed host tool response" in str(error)
        possible = [c for c in calls_since(transcript, session, expected["name"], None, attempts[-1]["wall"])
                    if not failed(c)]
        if possible:
            with Runtime(state).transaction() as data:
                data.setdefault("record_discrepancies", {}).setdefault(operation, {
                    "call_ids": possible, "reason": "ambiguous or different host calls after begin; no replay"})
    require(len(candidates) <= 1,
            "multiple matching host calls after begin; reconcile, never select one")
    call_id = call_id or latest_call(transcript, session, expected["name"], expected["input"])
    observed = exchange(transcript, session, call_id)
    call = observed["call"]["item"]
    actual = {"name": call.get("name"), "input": call.get("input")}
    if actual != expected and attempts and timestamp(observed["call"]["timestamp"]) >= attempts[-1]["wall"]:
        # A differing successful host exchange is possible side-effect evidence,
        # never permission to relabel failed and retry the frozen create.
        with Runtime(state).transaction() as data:
            data.setdefault("record_discrepancies", {}).setdefault(operation, {
                "call_id": call_id, "reason": "actual host arguments differ; reconcile without replay"})
    require(actual == expected, "host tool/arguments differ from the frozen operation; report it, never undo or repeat it")
    rt = Runtime(state)
    with rt.transaction() as data:
        require(data.get("host_session") == session, "foreign host session")
        entries = [e for e in data["record_journal"] if e["operation"] == operation]
        require(entries[-1]["outcome"] in {"attempted", "unknown-outcome"}, "operation changed during receipt capture")
        attempts = [e for e in entries if e["outcome"] == "attempted"]
        require(attempts and timestamp(observed["call"]["timestamp"]) >= attempts[-1]["wall"],
                "provider call predates durable begin; it cannot confirm this attempt, never retroactively begin")
        require(timestamp(observed["result"]["timestamp"]) <= rt.clock.stamp()["wall"], "future host receipt")
        receipts = data.setdefault("host_operation_receipts", {})
        require(not any(r["call_id"] == call_id and key != operation for key, r in receipts.items()), "host call already belongs to another operation")
        binding = {"call_id": call_id, "data_sha256": current["data_sha256"],
                   "attempt": attempts[-1],
                   "result_sha256": observed["result"]["sha256"], "call_sha256": observed["call"]["sha256"]}
        saved = child_payload_path(Path(state).resolve().parent / "record", operation + ":host-receipt")
        atomic_json(saved, observed)
        receipts[operation] = {**binding, "path": str(saved), "sha256": hashlib.sha256(saved.read_bytes()).hexdigest()}
    return {"operation": operation, "action": "verify-effect", "receipt": str(saved),
            "instruction": "Inspect provider response or read back its actual effect before confirming. Tool transport success is not write success."}


def record_child(state, parent, name, target, payload_file):
    """One level of stable, explicitly registered child operations per planned parent."""
    directory = Path(state).resolve().parent / "record"
    plan = read_json(directory / "plan.json")
    kinds = {op["operation"]: op["kind"] for op in plan}
    require(parent in kinds, "child parent must be a planned operation")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", name), "invalid child name")
    operation = parent + CHILD_SEPARATOR + name
    path = child_payload_path(directory, operation)
    data = json_input(payload_file)
    require(isinstance(data, dict), "child payload must be a self-contained object, not a live file reference")
    if "ticket_call" in data: ticket_call(state, operation, data["ticket_call"])
    version = read_json(next(p["payload"] for p in plan if p["operation"] == parent))["record_payload_version"]
    save_record_payload(path, kinds[parent], data, version)
    check = Runtime(state).record_check(operation, target, path)
    return {**check, "payload": str(path), "parent": parent, "kind": kinds[parent]}


def record_children(state, parent, manifest_file):
    """Freeze the complete provider-write set BEFORE any child dispatch.

    A caller may declare one atomic batch, or separately recoverable writes. Unknown
    outcomes then stop only the affected child, not replay a completed sibling.
    """
    writes = json_input(manifest_file)
    # Compact host-tool recipes use the exact input object the host already needs.
    # Normalize into the original protocol before freezing; no second journal or API.
    if isinstance(writes, list):
        normalized = []
        for write in writes:
            if isinstance(write, dict) and "tool" in write:
                require(set(write) == {"name", "target", "tool", "input"},
                        "host recipe requires name/target/tool/input, not mixed payload formats")
                write = {"name": write["name"], "target": write["target"],
                         "data": {"host_call": {"name": write["tool"], "input": write["input"]}}}
            normalized.append(write)
        writes = normalized
    require(isinstance(writes, list) and writes and all(isinstance(w, dict) and
            all(k in w for k in ("name", "target", "data")) for w in writes), "writes must list name/target/data objects")
    require(all(isinstance(w["name"], str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", w["name"])
                and isinstance(w["target"], str) and w["target"].strip() and isinstance(w["data"], dict)
                for w in writes), "each write requires a valid child name, actual target and self-contained data")
    require(len({w["name"] for w in writes}) == len(writes), "duplicate child name")
    supported(read_json(state))
    for write in writes:
        body = write["data"]
        require(len({"host_call", "local_command", "ticket_call"} & set(body)) == 1,
                "declare exactly one ticket_call, host_call or local_command per write")
        if "ticket_call" in body: ticket_call(state, parent + CHILD_SEPARATOR + write["name"], body["ticket_call"])
        elif "host_call" in body:
            call = body["host_call"]
            require(isinstance(call, dict) and set(call) == {"name", "input"}
                    and isinstance(call["name"], str) and call["name"].strip() and isinstance(call["input"], dict),
                    "host_call needs exact tool name and input object")
        else:
            command = body["local_command"]
            require(isinstance(command, dict) and isinstance(command.get("argv"), list) and command["argv"]
                    and all(isinstance(v, str) and v for v in command["argv"])
                    and isinstance(command.get("cwd"), str) and Path(command["cwd"]).is_dir(),
                    "local_command needs argv strings and an existing cwd before freezing its write set")
    directory = Path(state).resolve().parent / "record"
    plan = read_json(directory / "plan.json")
    require(any(p["operation"] == parent for p in plan), "unknown parent operation")
    if any("local_command" in w["data"] for w in writes):
        require(any(p["operation"] == parent and p["kind"] == "post-merge-hooks" for p in plan),
                "local_command is only supported for configured post-merge hook children")
    manifest = child_payload_path(directory, parent + ":manifest")
    if manifest.exists(): require(read_json(manifest) == writes, "child write set changed; reconcile explicitly")
    else:
        require(record_input(state, parent)["action"] == "execute", "declare children before parent execution")
        atomic_json(manifest, writes)
    binding = {"path": str(manifest), "sha256": hashlib.sha256(manifest.read_bytes()).hexdigest()}
    with Runtime(state).transaction() as data:
        old = data.setdefault("record_child_sets", {}).get(parent)
        require(old is None or old == binding, "declared child write set changed")
        data["record_child_sets"][parent] = binding
    children = []
    for write in writes:
        source = child_payload_path(directory, parent + ":input:" + write["name"])
        atomic_json(source, write["data"])
        children.append(record_child(state, parent, write["name"], write["target"], source))
    return {"parent": parent, "children": children}


def record_input(state, operation, begin=False, field=None):
    """Read/hash ONCE, then return those exact bytes as data for the authorized host.

    The provider must consume this result, not reopen original evidence paths. A
    source file changing after planning therefore cannot change the provider input.
    """
    require(not (begin and field is not None), "--field is inspection-only; --begin returns the full operation input")
    directory = Path(state).resolve().parent / "record"
    plan = read_json(directory / "plan.json")
    parents = {op["operation"]: op for op in plan}
    kind = record_kind(operation, {key: op["kind"] for key, op in parents.items()})
    require(kind is not None, "unknown recording operation")
    path = directory / (kind + ".json") if operation in parents else child_payload_path(directory, operation)
    raw = path.read_bytes()
    payload_hash = hashlib.sha256(raw).hexdigest()
    payload = json.loads(raw.decode("utf-8"))
    require(isinstance(payload, dict) and payload.get("record_payload_version") == RECORD_PAYLOAD_VERSION and payload.get("kind") == kind
            and isinstance(payload.get("data"), dict), "legacy/invalid payload; reconcile before recording")
    if operation in parents:
        require(parents[operation]["data_sha256"] == payload_hash, "planned payload changed")
    rt = Runtime(state)
    with rt.transaction() as data:
        entries = [entry for entry in data["record_journal"] if entry["operation"] == operation]
        require(entries, "record operation must be planned first")
        latest = entries[-1]
        require(latest.get("data_sha256") == payload_hash, "journal payload changed")
        if operation in parents:
            require(latest["target"] == parents[operation]["target"], "planned target changed")
    content = payload["data"]
    # `evidence` is an ordinary provider field in arbitrary child payloads.
    # Only our parent ticket-resolution owns the archive-pool shape.
    pool = content.get("evidence", {}) if (operation in parents and kind == "ticket-resolution") else {}
    for view in pool.values():
        require(hashlib.sha256(Path(view["archive"]).read_bytes()).hexdigest() == view["archive_sha256"],
                "frozen evidence archive changed")
    if field is not None:
        require(field in content, "requested payload field does not exist")
        content = {field: content[field]}
    action = ("skip" if latest["outcome"] == "confirmed" else "reconcile"
              if latest["outcome"] in {"attempted", "unknown-outcome"} else "execute")
    if action != "skip" and operation in data.get("record_discrepancies", {}): action = "reconcile"
    if action != "skip" and is_ticket_call(operation, payload["data"]):
        require(not begin, "record-run begins and makes a ticket change")
        # Unknown is no obstacle: the store finds what is done. A refusal is never tried again by itself.
        action = "refused" if latest["outcome"] == "failed" else "execute"
    if begin and action == "execute":
        if operation in parents and parents[operation].get("requires_children"):
            manifest = child_payload_path(directory, operation + ":manifest")
            require(manifest.exists(), "plan independently recoverable writes with record-children before execution")
            return {"operation": operation, "action": "children", "children": [
                operation + CHILD_SEPARATOR + w["name"] for w in read_json(manifest)]}
        # record_op rechecks the latest journal state under its own lock, so a
        # concurrent begin cannot dispatch the same provider mutation twice.
        rt.record_op(operation, latest["target"], "attempted", data_sha256=payload_hash)
    return {"operation": operation, "action": action, "target": latest["target"],
            "data_sha256": payload_hash, "data": content if action != "skip" or field is not None else None,
            **({"reason": latest["provider_id"]} if action == "refused" else {})}


def record_outcome(state, operation, outcome, provider_id=None):
    require(outcome in {"confirmed", "failed", "unknown-outcome"}, "invalid recording outcome")
    current = record_input(state, operation)
    require(not is_ticket_call(operation, current["data"]), "record-run records the outcome of a ticket change")
    require(outcome != "confirmed" or (isinstance(provider_id, str) and provider_id.strip()),
            "confirmation requires an actual response/readback receipt")
    directory = Path(state).resolve().parent / "record"
    plan = read_json(directory / "plan.json")
    parent = next((p for p in plan if p["operation"] == operation), None)
    identity = read_json(state)
    if outcome == "confirmed" and current["action"] != "skip":
        require(operation not in identity.get("record_discrepancies", {}),
                "known host discrepancy: report it, it cannot be confirmed")
    if outcome == "confirmed" and current["action"] != "skip" and not parent:
        if "host_call" in current["data"]:
            receipt = identity.get("host_operation_receipts", {}).get(operation)
            entries = [e for e in identity["record_journal"] if e["operation"] == operation]
            attempts = [e for e in entries if e["outcome"] == "attempted"]
            reconciled = (entries[-1]["outcome"] == "unknown-outcome"
                          and identity.get("unjournaled_observations", {}).get(operation) == entries[-1])
            require(reconciled or (receipt and receipt["data_sha256"] == current["data_sha256"]
                    and attempts and receipt.get("attempt") == attempts[-1]
                    and hashlib.sha256(Path(receipt["path"]).read_bytes()).hexdigest() == receipt["sha256"]),
                    "capture the actual host receipt or explicitly reconcile an unjournaled effect")
    require(outcome != "confirmed" or current["action"] != "execute" or (parent and parent.get("requires_children")),
            "begin the operation before confirming its provider effect")
    if outcome == "confirmed" and parent and parent.get("requires_children"):
        manifest = child_payload_path(directory, operation + ":manifest")
        require(manifest.exists(), "required child write plan missing")
        binding = read_json(state).get("record_child_sets", {}).get(operation)
        require(binding and hashlib.sha256(manifest.read_bytes()).hexdigest() == binding["sha256"], "child write set changed")
        for write in read_json(manifest):
            require(record_input(state, operation + CHILD_SEPARATOR + write["name"])["action"] == "skip",
                    "confirm parent only after every declared write is confirmed")
    return Runtime(state).record_op(operation, current["target"], outcome, provider_id, current["data_sha256"])


# Named best-effort by `references/record.md`; every other operation is required.
BEST_EFFORT_RECORD = frozenset({"knowledge-delta", "epic-brief"})


def record_summary(state):
    path = Path(state).resolve()
    with Runtime(path).transaction() as data:
        result = recorded(path, data)
    atomic_json(path.parent / "record-result.json", result)
    return result


def all_recorded(state):
    """Whether nothing of a run's recording is left, best-effort operations included. It only reads."""
    path = Path(state).resolve()
    try:
        return not recorded(path, read_json(path))["unresolved"]
    except (OSError, ValueError, LookupError, TypeError, AttributeError):      # Invalid is a ValueError: nothing planned, or not all of it
        return False


def recorded(path, data):
    from ticket_store import NOT_TICKED
    plan = read_json(path.parent / "record/plan.json")
    require(isinstance(plan, list) and plan, "record operation plan missing")
    latest = {entry["operation"]: entry for entry in data["record_journal"]}
    child_sets = data.get("record_child_sets", {})
    outcomes = {}
    for operation in plan:
        receipt = latest.get(operation["operation"], {})
        require(receipt.get("target") == operation["target"]
                and receipt.get("data_sha256") == operation["data_sha256"], "record receipt identity mismatch")
        outcomes[operation["kind"]] = receipt.get("outcome", "unknown-outcome") + (
            ": " + str(receipt["provider_id"]) if receipt.get("provider_id") else "")
    fields = {"EPIC-REPORT": outcomes["epic-record"], "TICKET-RECORD":
              outcomes["ticket-status"] + "; " + outcomes["ticket-resolution"],
              "CLEANUP": outcomes["cleanup"], "CLEANUP-STEPS": outcomes["cleanup"],
              "HOOKS": outcomes["post-merge-hooks"], "EPIC-DOC-RECORD": outcomes["epic-brief"],
              "EPIC-DOC-NEXT": outcomes["epic-brief"], "ISSUES": "see unresolved operations"}
    left = [e["provider_id"] for k, e in latest.items() if CHILD_SEPARATOR in k and e["outcome"] == "confirmed"
            and NOT_TICKED in str(e.get("provider_id"))]
    fields["TICKET-RECORD"] += "".join("; " + receipt for receipt in left)
    # `references/record.md`: "Only fully reconciled REQUIRED record operations permit
    # `OUTCOME: resolved`; best-effort knowledge/brief failures remain explicit in their
    # outcome fields, never hidden by that label." Counting every operation uniformly made
    # a persistent optional-hook failure exit 1 forever, blocking the ticket and the
    # epic's loop over work the contract calls best-effort. Visible, not blocking --
    # both halves matter, so they stay in `unresolved` and in ISSUES and only lose their
    # vote on `passed`. Only explicitly named parents and their well-formed children
    # inherit policy; unknown identities remain REQUIRED.
    kinds = {operation["operation"]: operation["kind"] for operation in plan}
    unresolved = sorted(k for k, entry in latest.items() if entry["outcome"] != "confirmed")
    for operation in plan:
        if not operation.get("requires_children"): continue
        binding = child_sets.get(operation["operation"])
        complete = bool(binding and Path(binding["path"]).is_file()
                        and hashlib.sha256(Path(binding["path"]).read_bytes()).hexdigest() == binding["sha256"])
        if complete:
            complete = all(latest.get(operation["operation"] + CHILD_SEPARATOR + w["name"], {}).get("outcome") == "confirmed"
                           for w in read_json(binding["path"]))
        if not complete and operation["operation"] not in unresolved:
            unresolved.append(operation["operation"])
    blocking = [k for k in unresolved if record_kind(k, kinds) not in BEST_EFFORT_RECORD]
    fields["ISSUES"] = ", ".join(unresolved) if unresolved else "none"
    return {"record": fields, "passed": not blocking, "unresolved": unresolved,
            "blocking_unresolved": blocking,
            "best_effort_unresolved": [k for k in unresolved if k not in blocking],
            "report": "RECORD:\n" + "\n".join(k + ": " + v for k, v in fields.items())}


def fact_route(state, worker, own_epic, interactive, output):
    """Turn an accepted fact-check into the routing decision, and bind it to this run.

    The decision is computed here from the checker's verdicts, never by the parent, and
    its digest is recorded so `route-view` refuses a route file anyone edited afterwards.
    """
    from facts import EPIC_KEY, decide
    from runtime import digest
    require(EPIC_KEY.match(own_epic) or own_epic == "none", "--own-epic is the ticket's epic key, or none")
    path = Path(state).resolve()
    output = Path(output).resolve()
    rt = Runtime(path)
    with rt.transaction() as data:
        checked = rt.worker(data, worker)
        require(checked["role"] == "fact-check", "fact-route takes a fact-check worker")
        require(checked.get("accepted") and not checked["terminated"],
                "accept the fact-check result before routing; an unaccepted check routes nothing")
        require([w["id"] for w in data["workers"].values() if w["role"] == "fact-check" and w.get("accepted")] == [worker],
                "route only from the run's one accepted fact-check")
        decision = decide(checked["facts"], checked["result"], own_epic, interactive)
        route = {"version": 1, "state": str(path), "ticket": data["ticket"], "worker": worker,
                 "own_epic": own_epic, "interactive": interactive, **decision}
        previous = data.get("fact_route")
        if previous:
            # Only an exact replay is answered, and it rewrites nothing: a second call with a
            # different --own-epic or interaction mode would otherwise re-decide checked facts.
            require(previous["worker"] == worker and Path(previous["path"]) == output
                    and output.is_file() and digest(output) == previous["sha256"] and read_json(output) == route,
                    "this run already routed its facts; one route per run")
            return {"passed": True, "route": str(output), "routed": len(decision["routed"]),
                    "handed_off": len(decision["handed_off"])}
        atomic_json(output, route)
        data["fact_route"] = {"path": str(output), "sha256": digest(output), "worker": worker}
        rt.event(data, "fact_route_decided", worker=worker, routed=len(decision["routed"]),
                 handed_off=len(decision["handed_off"]))
    return {"passed": True, "route": str(output), "routed": len(decision["routed"]),
            "handed_off": len(decision["handed_off"])}


def route_view(route_path):
    """What /notion-dev:new-info --route may apply: exactly the recorded, unedited route."""
    from runtime import digest
    route_path = Path(route_path).resolve()
    route = read_json(route_path)
    require(isinstance(route, dict) and route.get("version") == 1 and route.get("state"),
            "not a fact route")
    with Runtime(Path(route["state"])).transaction() as data:
        bound = data.get("fact_route")
        require(bound and Path(bound["path"]) == route_path and bound["worker"] == route.get("worker"),
                "this route was not decided by fact-route for its run")
        require(bound["sha256"] == digest(route_path), "the route file changed after fact-route decided it")
    return {"passed": True, "ticket": route["ticket"], "interactive": route["interactive"],
            "routed": route["routed"], "handed_off": route["handed_off"]}


def handoff_check(state, worktree, base=None):
    """The build phase's checked handoff: `context.md` beside the runtime against the PR diff."""
    import handoff
    config = read_json(primary(worktree) / ".claude/notion-dev.config.json")
    def resolves(ref):
        return subprocess.run(["git", "-C", str(worktree), "rev-parse", "--verify", "--quiet", ref + "^{commit}"],
                              capture_output=True).returncode == 0
    if base:
        require(resolves(base), "handoff-check: --base " + base + " does not resolve in " + str(worktree))
    else:
        name = config.get("git", {}).get("prTargetBranch") or config.get("git", {}).get("baseBranch")
        require(name, "git.baseBranch missing from the config; pass --base")
        tried = ["origin/" + name, name]
        base = next((ref for ref in tried if resolves(ref)), None)
        require(base, "handoff-check: neither " + " nor ".join(tried) + " resolves in " + str(worktree)
                + "; fetch the base or pass --base <ref>")
    raw = subprocess.check_output(["git", "-C", str(worktree), "diff", "--name-only", "--no-renames", "-z", base + "...HEAD"])
    names = [n for n in raw.decode("utf-8", "backslashreplace").split("\0") if n]
    globs = config.get("convergence", {}).get("generatedPaths", [])
    return handoff.check(Path(state).resolve().parent / "context.md", names, globs)


def lane_store(state, lane):
    """Persist the run's lane in its runtime; a recorded lane only ever moves toward product."""
    rt = Runtime(state)
    with rt.transaction() as data:
        recorded = data.get("lane")
        lane = "product" if "product" in (recorded, lane) else lane
        if recorded != lane:
            data["lane"] = lane
            rt.event(data, "lane_recorded", lane=lane, previous=recorded)
    return lane


def bound_title(state):
    """The ticket's title as this run read it, so that nobody has to put it on a command line."""
    source = (read_json(state).get("ticket_source") or {}).get("source") if Path(state).is_file() else None
    return Path(source).read_text(encoding="utf-8").partition("\n")[0][2:] if source and Path(source).is_file() else ""


def ticket_type(project, ticket):
    from ticket_store import Store
    return Store(project).show(ticket)["ticket"]["type"]


def lane(project, ticket_type, paths=(), override=None, state=None):
    import lanes
    result = lanes.classify(lanes.load_config(project), ticket_type, paths, override)
    if state:
        result["lane"] = lane_store(state, result["lane"])
    return result


def lane_recheck(project, base, head, given=None, state=None):
    import lanes
    recorded = read_json(state).get("lane") if state else None
    require(given or recorded, "no lane to re-check: pass --lane or a --state whose intake recorded one")
    current = "product" if "product" in (given, recorded) else (given or recorded)
    result = lanes.recheck(project, base, head, current)
    if state:
        result["lane"] = lane_store(state, result["lane"])
    return result


def dismiss_run(project, ticket, pr, reason):
    """Take a finished run off the list of unfinished ones, on the owner's word that nothing is left.

    It neither completes the run nor claims that its results were recorded: `complete` alone does
    that. The PR's merge is read here, live. The worktree goes only when it holds nothing the merged
    PR did not have; `remove_worktree` refuses uncommitted work. `pr` 0: the run has no merged PR of its own.
    Then the rule of `align.clearable` is asked here, and the worktree stays."""
    import align
    import card                                  # card imports this module lazily, never at load
    root = primary(project)
    require(re.fullmatch(r"[A-Za-z0-9_-]+-[0-9]+", ticket), "invalid ticket key")
    marker_path = local_dir(root) / "runs" / (ticket + ".json")
    require(marker_path.is_file(), "no run of " + ticket)
    found = {}
    if pr:
        found = gh_values(root, ["pr", "view", str(pr), "--json", "state,headRefOid,headRefName"], time.monotonic() + 30)[0]
        require(found.get("state") == "MERGED", "PR #%s is not merged" % pr)
    elif read_json(marker_path).get("state") != "dismissed":
        own = align.clearable(root, ticket)["pr"]
        require(not own, "PR #%s of this run is merged: name it" % own)
    with state_lock(marker_path.with_suffix(".claim.lock"), 5):
        marker = read_json(marker_path)
        # Again for a dismissed run: the claim may still be on GitHub.
        require(marker.get("state") in {"running", "stopped", "dismissed"}, "the run is already " + str(marker.get("state")))
        require(not card.is_live(marker, datetime.now(timezone.utc)), "the run is live in another session")
        require(not pr or marker.get("branch") == found.get("headRefName"), "PR #%s is not the pull request of this run" % pr)
        worktree = marker.get("worktree")
        there = isinstance(worktree, str) and bool(worktree) and Path(worktree).is_dir()
        head = exists(worktree, "HEAD") and git(worktree, "rev-parse", "HEAD") if there else None
        merged = bool(pr) and (not there or head == found.get("headRefOid"))      # commits beside the merge are not merged
        if marker["state"] != "dismissed" or merged and marker.get("merged") is False:
            marker.update(state="dismissed", cause=reason, dismissed_at=now(), merged=merged)
            atomic_json(marker_path, marker)
    result = {"marker": str(marker_path), "state": "dismissed", "worktree_removed": False, "worktree_kept": ""}
    if there:
        try:
            require(pr, "the run has no merged PR")
            require(merged, "it holds commits the merged PR does not")
            remove_worktree(root, worktree)
            result["worktree_removed"] = True
        except (Invalid, OSError, subprocess.SubprocessError) as error:
            result["worktree_kept"] = "%s: %s (branch %s)" % (error, worktree, marker.get("branch"))
    result["claim"] = release_claim(root, ticket)
    return result


def complete(state, marker_path, session):
    """Validate recording/ownership once, then set phase AND terminal state together."""
    path = Path(state).resolve()
    marker_path = Path(marker_path).resolve()
    snapshot = read_json(path)["record_journal"]
    summary = record_summary(path)
    require(summary["passed"], "required recording outcomes remain unresolved")
    with state_lock(marker_path.with_suffix(".claim.lock"), 5):
        marker = read_json(marker_path)
        require(marker.get("claude_session") == session and
                Path(marker.get("runtime_state", "")).resolve() == path, "completion marker/runtime ownership mismatch")
        require(marker.get("state") in {"running", "complete"}, "resume a stopped run before completion")
        lock = marker_path.parent.parent / "locks/primary"
        if lock.exists():
            owner = (lock / "owner").read_text(encoding="utf-8") if (lock / "owner").is_file() else ""
            owners = re.findall(r"^run: (.+)$", owner, re.M)
            require(len(owners) == 1 and owners[0] not in {marker.get("session"), marker.get("run")},
                    "release the owned primary writer lock before completion; unknown lock ownership requires reconciliation")
        rt = Runtime(path)
        with rt.transaction() as data:
            require(marker.get("session") == data["run"] and marker.get("run") == data["ticket"], "completion invocation mismatch")
            require(data["record_journal"] == snapshot, "recording changed during completion; check again")
            require(not any(not w["terminated"] and not w.get("accepted") for w in data["workers"].values()),
                    "workers remain outstanding; completion is not cancellation")
            if not data.get("completed") and data.get("stage"):
                rt.event(data, "stage_ended")
            data["completed"] = True
            data["stage"] = "complete"
            marker.update(phase="complete", state="complete", heartbeat=now(), cause=None)
            rt.event(data, "run_completed")
        # If this second atomic write fails, Stop still sees running. Retrying complete
        # repairs only the marker, never repeats provider work. Never the inverse order.
        atomic_json(marker_path, marker)
    return {"passed": True, "phase": "complete", "state": "complete", "record": summary,
            "claim": release_claim(marker_path.parents[3], marker["run"])}


# ---------------------------------------------------------------- script waits (spec §5.5, waiting)

AWAIT_POLL_SECONDS = 30     # provider polling interval, inside the script
AWAIT_MAX_SECONDS = 540     # one call stays inside the Bash tool's 600 s limit
AWAIT_MARGIN_SECONDS = 30   # every read and retry of a call ends by `--seconds` + this (570 s < 600 s)
AWAIT_READ_ATTEMPTS = 3     # a failed gh read is retried, never counted as "no change" or green
AWAIT_RETRY_SECONDS = 5
TRIGGERS = {"@codex review"}  # the request itself is not a response to it
# Codex says in one comment that it has started, and edits its answer into the same comment.
# Its security review can run on after the code review is done, so only the code review counts.
CODEX_STATE = re.compile(r"<!-- codex-review-state:v1 (\{.*?\}) -->")
CODE_REVIEW_RUNS = re.compile(r"\*\*Code Review\*\*\s*\|[^|\w]*Running\b")
CI_GREEN = {"success", "skipped", "neutral"}
SEEN_KINDS = ("reviews", "issue_comments", "review_comments")


def gh_command():
    """`gh`, or the test fake named by $NOTION_DEV_GH_FAKE run under this interpreter."""
    fake = os.environ.get("NOTION_DEV_GH_FAKE")
    if fake:
        return [sys.executable, fake]
    found = shutil.which("gh")
    require(found, "gh is not on PATH")
    return [found]


def gh_values(project, args, budget_end):
    """Every JSON value one `gh` call prints (a paginated list prints one array per page). Its
    timeout is the time left in the call's budget; a failed or unparsable read raises, never []."""
    left = budget_end - time.monotonic()
    require(left > 0, "no time left for gh " + " ".join(args[:3]))
    done = subprocess.run(gh_command() + list(args), cwd=str(project), capture_output=True,
                          encoding="utf-8", errors="replace", timeout=min(60, left))
    require(done.returncode == 0, "gh " + " ".join(args[:3]) + " failed (exit " + str(done.returncode) + "): " +
            (done.stderr or "").strip()[-200:])
    values, text, index, decoder = [], done.stdout, 0, json.JSONDecoder()
    while True:
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text):
            return values
        try:
            value, index = decoder.raw_decode(text, index)
        except ValueError:
            raise Invalid("gh " + " ".join(args[:3]) + " printed something other than JSON")
        values.append(value)


def gh_list(project, endpoint, budget_end):
    items = []
    for page in gh_values(project, ["api", "--paginate", endpoint], budget_end):
        require(isinstance(page, list), "gh api " + endpoint + " did not print a JSON list")
        items.extend(item for item in page if isinstance(item, dict))
    return items


def utc_time(value):
    parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def await_poll(seconds, read, finished):
    """`read(budget_end)` every 30 s until `finished(value)` or `seconds` pass; one value either way.

    Each read is retried a bounded number of times, and every read, retry and sleep is clamped to
    the call's budget, so the whole call ends within `seconds` + AWAIT_MARGIN_SECONDS, under the
    Bash tool's 600 s. A read that still fails raises: never mistaken for no change or for green.
    """
    require(0 <= seconds <= AWAIT_MAX_SECONDS, "--seconds must be 0-" + str(AWAIT_MAX_SECONDS) +
            " so one call fits the Bash tool's 600 s limit")
    began = time.monotonic()
    deadline = began + seconds
    budget_end = deadline + AWAIT_MARGIN_SECONDS
    while True:
        for attempt in range(1, AWAIT_READ_ATTEMPTS + 1):
            try:
                value = read(budget_end)
                break
            except (Invalid, OSError, subprocess.SubprocessError) as error:
                left = budget_end - time.monotonic()
                if attempt == AWAIT_READ_ATTEMPTS or left <= 0:
                    raise Invalid("gh read failed " + str(attempt) + " time(s) (a failed read is never 'no change' "
                                  "or green): " + str(error))
                time.sleep(min(AWAIT_RETRY_SECONDS, left))
        left = deadline - time.monotonic()
        if finished(value, time.monotonic() - began) or left <= 0:
            return value
        time.sleep(min(AWAIT_POLL_SECONDS, left))


def review_items(project, pr, budget_end):
    base = "repos/{owner}/{repo}/"
    return {"reviews": gh_list(project, base + "pulls/" + str(pr) + "/reviews?per_page=100", budget_end),
            "issue_comments": gh_list(project, base + "issues/" + str(pr) + "/comments?per_page=100", budget_end),
            "review_comments": gh_list(project, base + "pulls/" + str(pr) + "/comments?per_page=100", budget_end)}


def seen_path(project, pr):
    """The fixed snapshot path, `<primary>/.claude/notion-dev/review-seen-<pr>.json`: no shell
    variable survives from the snapshot's Bash call to the wait's."""
    return local_dir(primary(project)) / ("review-seen-" + str(int(pr)) + ".json")


def started(body):
    """Whether this is Codex's comment while its code review still runs."""
    state = CODEX_STATE.search(body)
    try:
        return json.loads(state.group(1))["code_review"]["status"] == "running"
    except (AttributeError, KeyError, TypeError, ValueError):
        return bool(CODE_REVIEW_RUNS.search(body))       # without the hidden state: its row in the table


def edit_of(item):
    """What changes when a review or a comment is edited: its time, or its text where GitHub gives no time."""
    return item.get("updated_at") or hashlib.sha256(str(item.get("body") or "").encode("utf-8")).hexdigest()


def review_seen(project, pr, output=None):
    """Every review and comment on the PR now, with its last edit: `await-review`'s snapshot."""
    output = output or seen_path(project, pr)
    items = review_items(project, pr, time.monotonic() + AWAIT_MAX_SECONDS)
    seen = {kind: sorted({i.get("id") for i in items[kind] if i.get("id") is not None}, key=str) for kind in SEEN_KINDS}
    edits = {kind: {str(i["id"]): edit_of(i) for i in items[kind] if i.get("id") is not None} for kind in SEEN_KINDS}
    atomic_json(Path(output), dict(seen, edits=edits))
    return {"seen": str(output), **{kind: len(ids) for kind, ids in seen.items()}}


def await_review(project, pr, since=None, seconds=AWAIT_MAX_SECONDS, seen_file=None):
    """Block until the PR has a review or comment the caller has not seen, polling gh every 30 s,
    at most `seconds`; one result either way.

    New means: an id missing from `seen_file` (the `review-seen` snapshot taken before the
    trigger) or edited since, and, with `since`, made or edited at or after it (inclusive: one-second
    stamps). Codex's comment that it has started is no answer yet: alone it gives `running`. The
    snapshot is what re-arms the wait: an earlier unrelated comment is in it, so it never wakes
    the caller again. The trigger comment itself never counts.
    """
    if not seen_file and seen_path(project, pr).is_file():
        seen_file = seen_path(project, pr)
    require(since or seen_file, "await-review needs the review-seen snapshot (run review-seen --pr " + str(pr) +
            " before the trigger) or --since")
    seen, edits = {kind: set() for kind in SEEN_KINDS}, {}
    if seen_file:
        try:
            data = read_json(Path(seen_file))
        except (OSError, ValueError):
            raise Invalid("--seen-file " + str(seen_file) + " is not a review-seen snapshot")
        require(isinstance(data, dict) and all(isinstance(data.get(k, []), list) for k in SEEN_KINDS),
                "--seen-file " + str(seen_file) + " is not a review-seen snapshot")
        seen = {kind: set(data.get(kind, [])) for kind in SEEN_KINDS}
        edits = data.get("edits") if isinstance(data.get("edits"), dict) else {}     # {}: a snapshot of an older version
    if since:
        try:
            since = utc_time(since)
        except ValueError:
            raise Invalid("--since must be an ISO 8601 time, such as 2026-12-06T10:00:00Z")

    def after(value):
        if not since:
            return True
        try:
            return isinstance(value, str) and utc_time(value) >= since
        except ValueError:
            return True                     # an unreadable stamp wakes the caller rather than hiding a response

    def read(budget_end):
        items = review_items(project, pr, budget_end)

        def fresh(kind, stamp):
            told = edits.get(kind) or {}
            edited = lambda i: str(i.get("id")) in told and told[str(i["id"])] != edit_of(i)
            return [i for i in items[kind] if (i.get("id") not in seen[kind] or edited(i)) and after(i.get("updated_at") or i.get(stamp))]
        reviews = fresh("reviews", "submitted_at")
        issue = [c for c in fresh("issue_comments", "created_at") if str(c.get("body") or "").strip() not in TRIGGERS]
        running = [c for c in issue if started(str(c.get("body") or ""))]
        issue = [c for c in issue if c not in running]
        inline = fresh("review_comments", "created_at")
        changed = bool(reviews or issue or inline)
        return dict({"changed": changed, "reviews": len(reviews), "comments": len(issue) + len(inline)},
                    **({"running": True} if running and not changed else {}))
    return await_poll(seconds, read, lambda value, _: value["changed"])


EVENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def path_filter(block):
    """(`paths` | `paths-ignore`, regexes) from the lines under `push:`, or None when there is no
    filter or it is not read with certainty: only literal globs with `*` and `**` are evaluated."""
    keys = [i for i, line in enumerate(block) if re.match(r"\s+paths(-ignore)?\s*:", line)]
    if len(keys) != 1:
        return None
    head = block[keys[0]]
    name, _, value = head.strip().partition(":")
    value = value.strip()
    if value:
        if not (value.startswith("[") and value.endswith("]")):
            return None
        items = [v.strip() for v in value[1:-1].split(",")]
    else:
        items = []
        indent = len(head) - len(head.lstrip())
        for line in block[keys[0] + 1:]:
            if not line.strip():
                continue
            found = re.match(r"^\s*-\s+(.+)$", line)
            if found and len(line) - len(line.lstrip()) >= indent:
                items.append(found.group(1).strip())
                continue
            if len(line) - len(line.lstrip()) > indent:
                return None
            break
    globs = []
    for item in items:
        quoted = re.fullmatch(r'\'([^\']*)\'|"([^"\\\\]*)"', item)
        glob = (quoted.group(1) or quoted.group(2) or "") if quoted else item
        # YAML reads an unquoted leading `*` as an alias, so it must be quoted.
        if not re.fullmatch(r"[A-Za-z0-9._/*-]+", glob) or (not quoted and glob.startswith("*")) or "***" in glob:
            return None
        parts = re.split(r"(\*\*|\*)", glob)
        # `**/` also matches no directory under `paths` (the wider reading); `paths-ignore` reads it
        # literally (the narrower). Both err towards "CI may run".
        globs.append("".join(".*" if p == "**" else "[^/]*" if p == "*" else re.escape(p) for p in parts))
    return (name.strip(), globs) if globs else None


def filtered_out(block, changed):
    """Whether push's path filter certainly excludes every one of `changed`. GitHub reads only the
    first 300 files of a diff, so a longer one is never decided here."""
    found = path_filter(block) if changed and len(changed) <= 300 else None
    if found is None:
        return False
    name, globs = found
    if name == "paths":
        globs = [g.replace(".*/", "(?:.*/)?") for g in globs]
    hits = [any(re.fullmatch(g, path) for g in globs) for path in changed]
    return not any(hits) if name == "paths" else all(hits)


def triggers_on_push(text, changed=None):
    """Whether a workflow file may run on `push` of the `changed` files (None: unknown). Fail closed:
    anything not read with certainty (no top-level `on:`, an expression, an empty block, an unfamiliar
    shape, a path filter `path_filter` cannot read) counts as push."""
    # A whole-line comment, at any indent, is blank: it never ends the `on:` block it sits in.
    lines = ["" if re.match(r"^\s*#", line) else re.sub(r"\s+#.*$", "", line.rstrip()) for line in text.splitlines()]
    top = [i for i, line in enumerate(lines) if re.match(r"""^(on|"on"|'on'|true)\s*:""", line)]
    if len(top) != 1:
        return True
    value = lines[top[0]].split(":", 1)[1].strip()
    if value:
        inner = value[1:-1] if value.startswith("[") and value.endswith("]") else value
        events = [e.strip().strip("'\"") for e in inner.split(",")]
        return not all(EVENT.match(e) for e in events) or "push" in events
    events, body = [], []
    for line in lines[top[0] + 1:]:
        if not line.strip():
            continue
        if not line[0].isspace():
            break
        found = re.match(r"^(\s+)(?:-\s*)?['\"]?([^'\":\s]+)['\"]?\s*(:.*)?$", line)
        if found is None:
            return True
        events.append((len(found.group(1)), found.group(2)))
        body.append(line)
    if not events:
        return True
    depth = min(indent for indent, _ in events)
    names = [name for indent, name in events if indent == depth]
    if not all(EVENT.match(n) for n in names):
        return True
    if "push" not in names:
        return False
    starts = [i for i, (indent, _) in enumerate(events) if indent == depth]
    first = starts[names.index("push")]
    end = next((i for i in starts if i > first), len(body))
    # `push: {…}` and `push: *alias` carry their filter where this reader does not look.
    return bool(body[first].split(":", 1)[-1].strip()) or not filtered_out(body[first + 1:end], changed)


def git_within(project, args, budget_end, cap=30):
    """One git call whose timeout is the time left in the caller's budget (at most `cap`)."""
    left = budget_end - time.monotonic()
    require(left > 0, "no time left for git " + " ".join(args[:2]))
    return subprocess.run(["git", "-C", str(project), *args], capture_output=True, stdin=subprocess.DEVNULL,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=min(cap, left))


def ref_commit(project, ref, budget_end):
    """The commit `ref` names here, fetching it from origin first (best effort); None when it is
    not available locally. A branch prefers its `origin/` copy, the tree the push ran on."""
    run = lambda *args: git_within(project, list(args), budget_end)
    try:
        run("fetch", "--quiet", "origin", ref)
    except (Invalid, OSError, subprocess.SubprocessError):
        pass
    for name in ([ref] if re.fullmatch(r"[0-9a-fA-F]{7,40}", ref) else ["origin/" + ref, ref]):
        try:
            found = run("rev-parse", "--verify", "--quiet", name + "^{commit}")
        except (Invalid, OSError, subprocess.SubprocessError):
            continue
        if found.returncode == 0 and found.stdout.strip():
            return found.stdout.decode("utf-8", "replace").strip()
    return None


def branch_head(project, branch, budget_end):
    """The sha origin's `branch` points at now (`git ls-remote`). A failed or empty read raises:
    `gh run list --branch` is history, so an older green run must never stand in for the head."""
    done = git_within(project, ["ls-remote", "origin", "refs/heads/" + branch], budget_end)
    require(done.returncode == 0, "git ls-remote origin " + branch + " failed: " +
            done.stderr.decode("utf-8", "replace").strip()[-200:])
    words = done.stdout.decode("utf-8", "replace").split()
    require(words and re.fullmatch(r"[0-9a-f]{40,64}", words[0]), "origin has no branch " + branch)
    return words[0]


def pushed_files(project, commit, budget_end):
    """What `commit` changed against its first parent, renames as both paths; None when unreadable."""
    try:
        done = git_within(project, ["diff", "--name-only", "--no-renames", "-z", commit + "^1", commit], budget_end)
    except (Invalid, OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return [n for n in done.stdout.decode("utf-8", "replace").split("\0") if n]


def one_commit_merges(project):
    """Whether a merged PR reaches the base as one commit whose first-parent diff is the whole push:
    `git.mergeStrategy` squash or merge, never rebase. An unreadable config answers no."""
    try:
        config = read_json(primary(project) / ".claude/notion-dev.config.json")
        return config.get("git", {}).get("mergeStrategy", "squash") in ("squash", "merge")
    except (Invalid, OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False


def push_ci_configured(project, ref, budget_end=None, merge_commit=False):
    """Whether any workflow in `.github/workflows/` AT `ref` may run on push (`triggers_on_push`).

    Path filters apply only when the caller says `ref` is the `merge_commit`, and only when
    `one_commit_merges`: a branch head or a rebase merge may end a push of several commits, so one
    commit's diff cannot decide them.

    The CI that runs is the ref's, not the primary checkout's working tree: a ticket can add the
    first push workflow. A ref not available locally, or any unreadable file, counts as configured.
    """
    budget_end = time.monotonic() + AWAIT_MAX_SECONDS if budget_end is None else budget_end
    commit = ref_commit(project, ref, budget_end)
    if commit is None:
        return True
    try:
        listed = git_within(project, ["ls-tree", "-r", "--name-only", "-z", commit, "--", ".github/workflows"], budget_end)
    except (Invalid, OSError, subprocess.SubprocessError):
        return True
    if listed.returncode != 0:
        return True
    names = [n for n in listed.stdout.decode("utf-8", "replace").split("\0")
             if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", n)]
    changed = pushed_files(project, commit, budget_end) if merge_commit and one_commit_merges(project) else None
    for name in sorted(names):
        try:
            shown = git_within(project, ["show", commit + ":" + name], budget_end)
        except (Invalid, OSError, subprocess.SubprocessError):
            return True
        if shown.returncode != 0 or triggers_on_push(shown.stdout.decode("utf-8", "replace"), changed):
            return True
    return False


def await_ci(project, ref, seconds=AWAIT_MAX_SECONDS):
    """Block until the workflow runs of `ref` (a commit sha, or the head origin reports for a branch) settle,
    polling gh every 30 s, at most `seconds`; one result either way.

    `state`: `failure` as soon as any run concluded otherwise than success/skipped/neutral/cancelled;
    `success` once every run did; `superseded` once every run settled and each non-green one was
    `cancelled` (re-check the branch's newest head instead); `pending` while any runs, or while none is listed yet in a
    repository with a push workflow; `none` only when no run is listed and the ref's own tree has
    no workflow that runs on push (`push_ci_configured`), never because time passed. A failed read
    is retried, then raises: never green.
    """
    require(ref and not str(ref).startswith("-"), "--ref names a commit sha or a branch")
    by_commit = re.fullmatch(r"[0-9a-fA-F]{7,40}", ref) is not None
    fields = "databaseId,name,status,conclusion,headSha"

    def read(budget_end):
        if "head" not in known:                     # a branch: its head now, read once per call
            known["head"] = ref if by_commit else branch_head(project, ref, budget_end)
        head = known["head"]
        values = gh_values(project, ["run", "list", "--commit", head, "--json", fields, "--limit", "100"], budget_end)
        require(len(values) == 1 and isinstance(values[0], list), "gh run list did not print a JSON list")
        runs = [r for r in values[0] if isinstance(r, dict) and str(r.get("headSha", "")).startswith(head.lower())]
        failed = [r.get("name") for r in runs if r.get("status") == "completed" and r.get("conclusion") not in CI_GREEN]
        pending = [r.get("name") for r in runs if r.get("status") != "completed"]
        if not runs:
            if "configured" not in known:           # read once per call, inside its budget
                known["configured"] = push_ci_configured(project, head, budget_end, merge_commit=by_commit)
            state = "pending" if known["configured"] else "none"
        else:
            # `cancelled` alone means a later push superseded the run (cancel-in-progress), not red.
            real = [r for r in runs if r.get("status") == "completed"
                    and r.get("conclusion") not in CI_GREEN | {"cancelled"}]
            state = "failure" if real else "pending" if pending else "superseded" if failed else "success"
        return {"state": state, "runs": len(runs), "failed": failed, "pending": pending}
    known = {}
    return await_poll(seconds, read, lambda value, _: value["state"] != "pending")


def merge_turn_op(op, project, session, ticket=None, seconds=0):
    import merge_turn
    if op == "take":
        require(0 <= seconds <= merge_turn.MAX_WAIT, "--seconds must be 0-" + str(merge_turn.MAX_WAIT))
        return merge_turn.take(project, session, ticket, seconds)
    if op == "confirm":
        return merge_turn.confirm(project, session)
    if op == "release":
        return merge_turn.release(project, session)
    return merge_turn.status(project)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("preflight"); p.add_argument("--project", default=".")
    p.add_argument("--session", default=os.environ.get("NOTION_DEV_SESSION_ID", "")); p.add_argument("--non-interactive", action="store_true")
    p.add_argument("--flow", help="retired in 2.0.0: any value is refused before a marker is written")
    p = commands.add_parser("route", help="where /notion-dev:work goes on with a ticket, an epic or a pull request")
    p.add_argument("--project", default="."); p.add_argument("--target", default="", help="default: the current branch's ticket")
    p.add_argument("--phase", choices=("all", "build", "review", "record"), default="all")
    p.add_argument("--all", action="store_true"); p.add_argument("--parallel", action="store_true")
    p.add_argument("--unattended", action="store_true", help="nobody is there to ask: skip what the owner would have to decide")
    p.add_argument("--session", default=os.environ.get("NOTION_DEV_SESSION_ID", ""))
    p = commands.add_parser("legacy-runs", help="unfinished runs only an older notion-dev can resume")
    p.add_argument("--project", required=True)
    p = commands.add_parser("marker"); p.add_argument("--path", required=True); p.add_argument("--phase", required=True)
    p.add_argument("--session", default=os.environ.get("NOTION_DEV_SESSION_ID", "")); p.add_argument("--status", default="running"); p.add_argument("--cause")
    p = commands.add_parser("claim"); p.add_argument("--project", required=True); p.add_argument("--preflight", required=True)
    p.add_argument("--ticket", required=True); p.add_argument("--state", required=True); p.add_argument("--resume", action="store_true")
    p.add_argument("--title", help="default: the title the run read with the ticket")
    p.add_argument("--take-over", action="store_true", help="also when another machine has the ticket: go on from its last pushed commit")
    p = commands.add_parser("resume-pr"); p.add_argument("--project", required=True); p.add_argument("--preflight", required=True)
    p.add_argument("--ticket", required=True); p.add_argument("--state", required=True)
    p.add_argument("--worktree", required=True); p.add_argument("--branch", required=True)
    p.add_argument("--merged", action="store_true", help="record a pull request that GitHub says is merged")
    p.add_argument("--take-over", action="store_true", help="also when another machine has the ticket")
    p = commands.add_parser("verify"); p.add_argument("--project", required=True); p.add_argument("--state", required=True)
    p.add_argument("--worktree", required=True); p.add_argument("--depends", action="append", default=[])
    p.add_argument("--output", action="append", default=[], help="STEP=PATH generated evidence to archive")
    p = commands.add_parser("review-prepare"); p.add_argument("--project", required=True); p.add_argument("--state", required=True)
    p.add_argument("--remove-input", action="append", default=[])
    p.add_argument("--worktree", required=True); p.add_argument("--previous")
    p.add_argument("--file", action="append", default=[]); p.add_argument("--depends", action="append", default=[])
    p.add_argument("--output", action="append", default=[])
    p.add_argument("--inputs", help="workflow review-inputs manifest")
    p.add_argument("--corrections", help="completed current correction-batch worksheet")
    p = commands.add_parser("correction-batch"); p.add_argument("--state", required=True)
    p.add_argument("--previous", required=True); p.add_argument("--worktree", required=True)
    p.add_argument("--inputs", required=True); p.add_argument("--checklist")
    p = commands.add_parser("await-worker"); p.add_argument("--state", required=True)
    p.add_argument("--worker", required=True); p.add_argument("--seconds", type=float, default=60)
    p = commands.add_parser("mutation-baseline"); p.add_argument("--worktree", required=True)
    p = commands.add_parser("knowledge-commit"); p.add_argument("--project", required=True)
    p.add_argument("--branch", required=True); p.add_argument("--run", required=True); p.add_argument("--message", required=True)
    p.add_argument("--recorded", action="append", default=[], help="merge sha or ticket this commit records; repeatable")
    p.add_argument("--epic-root", help="warn when this commit pushes a document out of the epic root's retrieve")
    p = commands.add_parser("guide"); p.add_argument("--stage", required=True,
        choices=("intake", "dispatch", "review", "merge", "record"))
    p = commands.add_parser("dismiss-run", help="take a stopped run with nothing left to finish off the unfinished list")
    p.add_argument("--project", required=True); p.add_argument("--ticket", required=True)
    p.add_argument("--pr", required=True, type=int, help="0: it has none of its own")
    p.add_argument("--reason", required=True)
    p = commands.add_parser("remove-worktree"); p.add_argument("--project", required=True); p.add_argument("--worktree", required=True)
    p = commands.add_parser("resume-view"); p.add_argument("--state", required=True); p.add_argument("--worktree")
    p = commands.add_parser("review-inputs"); p.add_argument("--state", required=True); p.add_argument("--worktree", required=True)
    p.add_argument("--pr", required=True)
    p = commands.add_parser("review-check"); p.add_argument("--state", required=True); p.add_argument("--worktree", required=True); p.add_argument("--worker", required=True)
    p = commands.add_parser("pr-body"); p.add_argument("--facts", required=True); p.add_argument("--output"); p.add_argument("--state"); p.add_argument("--config")
    p = commands.add_parser("failure-modes", help="the project's failure-mode classes for a design review")
    p.add_argument("--config", required=True); p.add_argument("--project", required=True)
    p = commands.add_parser("changed-lines", help="changed lines against a base, excluding declared generated paths")
    p.add_argument("--worktree", required=True); p.add_argument("--base", required=True); p.add_argument("--config")
    p = commands.add_parser("fold-scan", help="open siblings whose own text declares they fold into this ticket")
    p.add_argument("--ticket", required=True); p.add_argument("--pages", required=True, help="JSON [{key, text}] of the fetched candidates")
    p = commands.add_parser("record-build"); p.add_argument("--state", required=True); p.add_argument("--parent", required=True)
    p = commands.add_parser("ticket-pr", help="name the run's pull request on its ticket")
    p.add_argument("--state", required=True); p.add_argument("--url", required=True)
    p = commands.add_parser("record-plan"); p.add_argument("--state", required=True); p.add_argument("--facts", required=True)
    p.add_argument("--review-worker")
    p = commands.add_parser("record-view"); p.add_argument("--state", required=True); p.add_argument("--name", required=True); p.add_argument("--field")
    p = commands.add_parser("record-next"); p.add_argument("--state", required=True); p.add_argument("--begin", action="store_true")
    p = commands.add_parser("record-run"); p.add_argument("--state", required=True); p.add_argument("--operation", required=True)
    p = commands.add_parser("record-observed"); p.add_argument("--state", required=True); p.add_argument("--operation", required=True); p.add_argument("--receipt", required=True)
    p = commands.add_parser("record-receipt"); p.add_argument("--state", required=True); p.add_argument("--operation", required=True)
    p.add_argument("--transcript", default=os.environ.get("NOTION_DEV_TRANSCRIPT")); p.add_argument("--call-id")
    p.add_argument("--session", default=os.environ.get("NOTION_DEV_SESSION_ID", ""))
    p = commands.add_parser("record-child"); p.add_argument("--state", required=True); p.add_argument("--parent", required=True)
    p.add_argument("--name", required=True); p.add_argument("--target", required=True); p.add_argument("--payload", required=True)
    p = commands.add_parser("record-input"); p.add_argument("--state", required=True); p.add_argument("--operation", required=True)
    p.add_argument("--begin", action="store_true"); p.add_argument("--field")
    p = commands.add_parser("record-children"); p.add_argument("--state", required=True); p.add_argument("--parent", required=True)
    p.add_argument("--writes", required=True)
    p = commands.add_parser("record-outcome"); p.add_argument("--state", required=True); p.add_argument("--operation", required=True)
    p.add_argument("--outcome", required=True, choices=("confirmed", "failed", "unknown-outcome")); p.add_argument("--provider-id")
    p = commands.add_parser("fact-route"); p.add_argument("--state", required=True); p.add_argument("--worker", required=True)
    p.add_argument("--own-epic", required=True); p.add_argument("--output", required=True); p.add_argument("--non-interactive", action="store_true")
    p = commands.add_parser("route-view"); p.add_argument("--route", required=True)
    p = commands.add_parser("result-write", help="persist the command's JSON result (schema 1) for the epic's coordinator")
    p.add_argument("--project", required=True); p.add_argument("--from", dest="source", required=True)
    p.add_argument("--session", default=os.environ.get("NOTION_DEV_SESSION_ID", ""))
    p = commands.add_parser("lane", help="classify a ticket into the product or internal lane")
    p.add_argument("--project", required=True); p.add_argument("--path", action="append", default=[])
    kind = p.add_mutually_exclusive_group(required=True)
    kind.add_argument("--ticket", help="its type is read from GitHub"); kind.add_argument("--type")
    p.add_argument("--lane", choices=("product", "internal")); p.add_argument("--state", help="record the lane in this runtime")
    p = commands.add_parser("lane-recheck", help="re-check the recorded lane against the actual diff")
    p.add_argument("--project", required=True); p.add_argument("--base", required=True); p.add_argument("--head", required=True)
    p.add_argument("--lane", choices=("product", "internal")); p.add_argument("--state", help="read and update the runtime's recorded lane")
    p = commands.add_parser("handoff-check", help="the build phase's context.md names its decisions and the diff")
    p.add_argument("--state", required=True); p.add_argument("--worktree", required=True); p.add_argument("--base")
    p = commands.add_parser("complete"); p.add_argument("--state", required=True); p.add_argument("--marker", required=True)
    p.add_argument("--session", default=os.environ.get("NOTION_DEV_SESSION_ID", ""))
    p = commands.add_parser("record-summary"); p.add_argument("--state", required=True)
    p = commands.add_parser("await-review", help="block until the PR has a review or comment not seen yet; one JSON line")
    p.add_argument("--project", default="."); p.add_argument("--pr", type=int, required=True)
    p.add_argument("--seen-file", help="default: review-seen's fixed path, when it exists"); p.add_argument("--since")
    p.add_argument("--seconds", type=int, default=AWAIT_MAX_SECONDS)
    p = commands.add_parser("review-seen", help="snapshot the ids of every review and comment on the PR")
    p.add_argument("--project", default="."); p.add_argument("--pr", type=int, required=True)
    p.add_argument("--output", help="default: <primary>/.claude/notion-dev/review-seen-<pr>.json")
    p = commands.add_parser("await-ci", help="block until the workflow runs of a commit or branch settle; one JSON line")
    p.add_argument("--project", default="."); p.add_argument("--ref", required=True)
    p.add_argument("--seconds", type=int, default=AWAIT_MAX_SECONDS)
    p = commands.add_parser("catch-up", help="merges on the base no record step saw, with their applies_to re-check")
    p.add_argument("--project", default="."); p.add_argument("--base")
    p = commands.add_parser("merge-turn", help="one merge at a time per primary checkout")
    p.add_argument("op", choices=("take", "confirm", "release", "status")); p.add_argument("--project", default=".")
    p.add_argument("--session", default=os.environ.get("NOTION_DEV_SESSION_ID", "")); p.add_argument("--ticket")
    p.add_argument("--seconds", type=int, default=540, help="take: how long to wait for a held turn")
    args = parser.parse_args()
    if args.command == "preflight":
        require(args.flow is None, "--flow " + str(args.flow) + ": the build-flow override was " + RETIRED)
        result = preflight(args.project, args.session, args.non_interactive)
    elif args.command == "route":
        from route import route
        result = route(args.project, args.target, args.phase, args.all, args.parallel, args.unattended, args.session)
    elif args.command == "legacy-runs": result = legacy_runs(args.project)
    elif args.command == "marker": result = marker_update(args.path, args.session, args.phase, args.status, args.cause)
    elif args.command == "claim": result = claim(args.project, args.preflight, args.ticket, args.title or bound_title(args.state), args.state, args.resume, args.take_over)
    elif args.command == "resume-pr": result = resume_pr(args.project, args.preflight, args.ticket, args.state, args.worktree, args.branch, args.merged, args.take_over)
    elif args.command == "verify": result = verify_config(args.state, args.project, args.worktree, args.depends, args.output)
    elif args.command == "dismiss-run": result = dismiss_run(args.project, args.ticket, args.pr, args.reason)
    elif args.command == "remove-worktree": result = remove_worktree(args.project, args.worktree)
    elif args.command == "resume-view": result = resume_view(args.state, args.worktree)
    elif args.command == "review-inputs":
        from review_inputs import prepare
        result = prepare(args.state, args.worktree, args.pr, spec_config(args.worktree))
    elif args.command == "review-check":
        from review_inputs import check
        result = check(args.state, args.worktree, args.worker)
    elif args.command == "review-prepare":
        files = {}
        for item in args.file:
            key, sep, path = item.partition("=")
            require(sep and key and path and key not in files, "--file requires unique name=path")
            files[key] = path
        result = review_prepare(args.state, args.project, args.worktree, files, args.previous, args.depends, args.output, args.remove_input, args.inputs, args.corrections)
    elif args.command == "correction-batch":
        from corrections import batch
        result = batch(args.state, args.previous, args.worktree, args.inputs, args.checklist)
    elif args.command == "await-worker":
        from execution import await_worker
        result = await_worker(args.state, args.worker, args.seconds)
    elif args.command == "mutation-baseline":
        from execution import mutation_baseline
        result = mutation_baseline(args.worktree)
    elif args.command == "knowledge-commit":
        from execution import knowledge_commit
        result = knowledge_commit(args.project, args.branch, args.run, args.message, args.recorded, args.epic_root)
    elif args.command == "guide":
        from execution import guide
        print(guide(args.stage))
        return 0
    elif args.command == "pr-body": result = render_pr_body(args.facts, args.output, args.config, args.state)
    elif args.command == "failure-modes":
        from scope import failure_mode_classes
        classes, source = failure_mode_classes(read_json(args.config).get("convergence", {}), args.project)
        result = {"classes": classes, "source": source, "instruction":
                  "The design-review brief enumerates each class; the outcome plan covers it or defers it explicitly "
                  "(a deferral is filed with blocks_goal: no only when it does not block the epic goal)."}
    elif args.command == "changed-lines": result = changed_lines(args.worktree, args.base, args.config)
    elif args.command == "fold-scan":
        from scope import fold_declarations
        found = fold_declarations(args.ticket, json_input(args.pages))
        result = {"declared": found, "coverage": "supplied pages only", "instruction":
                  "Validate live ownership, dependencies and current intent. 'before' is a prerequisite, not a merge. "
                  "Resolve conflicting declarations; 'with' proposes a merge-into, never authorizes it. "
                  "Before implementation obtain scoped user approval, consolidate full requirements into the target, "
                  "then capture/inventory/review it normally. Otherwise record why not or stop; unattended is not authority. "
                  "No automatic closure or complete-discovery claim; see references/scope.md."}
    elif args.command == "record-build": result = record_build(args.state, args.parent)
    elif args.command == "ticket-pr": result = ticket_pr(args.state, args.url)
    elif args.command == "record-plan": result = record_plan(args.state, args.facts, args.review_worker)
    elif args.command == "record-view": result = record_view(args.state, args.name, args.field)
    elif args.command == "record-next": result = record_next(args.state, args.begin)
    elif args.command == "record-run": result = record_run(args.state, args.operation)
    elif args.command == "record-observed": result = record_observed(args.state, args.operation, args.receipt)
    elif args.command == "record-receipt": result = record_receipt(args.state, args.operation, args.transcript, args.session, args.call_id)
    elif args.command == "record-child": result = record_child(args.state, args.parent, args.name, args.target, args.payload)
    elif args.command == "record-children": result = record_children(args.state, args.parent, args.writes)
    elif args.command == "record-outcome": result = record_outcome(args.state, args.operation, args.outcome, args.provider_id)
    elif args.command == "complete": result = complete(args.state, args.marker, args.session)
    elif args.command == "result-write":
        import result as results       # a local named `result` holds each command's output below
        raw = sys.stdin.read() if args.source == "-" else Path(args.source).read_bytes()
        result = {"result": str(results.write(args.project, args.session, results.parse(raw)))}
    elif args.command == "fact-route":
        result = fact_route(args.state, args.worker, args.own_epic, not args.non_interactive, args.output)
    elif args.command == "catch-up":
        import catchup
        result = catchup.catch_up(args.project, args.base)
    elif args.command == "lane": result = lane(args.project, args.type or ticket_type(args.project, args.ticket), args.path, args.lane, args.state)
    elif args.command == "lane-recheck": result = lane_recheck(args.project, args.base, args.head, args.lane, args.state)
    elif args.command == "handoff-check": result = handoff_check(args.state, args.worktree, args.base)
    elif args.command == "route-view": result = route_view(args.route)
    elif args.command == "record-input": result = record_input(args.state, args.operation, args.begin, args.field)
    elif args.command == "await-review":
        result = await_review(args.project, args.pr, args.since, args.seconds, args.seen_file)
        print(json.dumps(result))
        return 0 if result["changed"] else 1
    elif args.command == "await-ci":
        result = await_ci(args.project, args.ref, args.seconds)
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result["state"] == "pending" else 0
    elif args.command == "review-seen": result = review_seen(args.project, args.pr, args.output)
    elif args.command == "merge-turn":
        result = merge_turn_op(args.op, args.project, args.session, args.ticket, args.seconds)
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result.get("held") is False else 0
    else: result = record_summary(args.state)
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result.get("passed") is False else 0


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        sys.exit(2)
