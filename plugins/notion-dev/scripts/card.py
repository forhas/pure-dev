#!/usr/bin/env python3
"""The project card: what is in flight, planned, open and new in one checkout (card JSON v1).

  card.py --root <main checkout> --since <ISO time of the last look>
  card.py publish --root <main checkout>

Standard library only, read-only, offline except for `git fetch` and the configured source
commands (`publish` alone writes: the `card-provider.json` pointer `cs` finds this script by).
Without a subcommand, prints one JSON object (shape: schema/card.v1.schema.json, checked by `validate`) and
exits 0; a section that fails becomes one `warn` line. The `cs` window renders it at look time,
so nothing has to be maintained. Output is UTF-8 and LF on every platform.
"""
import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

def git(args, cwd, timeout=60):
    """(ok, stdout, stderr); never prompts, UTF-8 whatever the platform's code page."""
    try:
        done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"})
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, "", str(error)
    return done.returncode == 0, done.stdout.strip(), done.stderr.strip()


def main_root(cwd, timeout=60):
    """The primary checkout's root, also from inside a ticket worktree (one common dir)."""
    ok, out, _ = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd, timeout=timeout)
    return Path(out).parent if ok and out else None


def config(root):
    try:
        value = json.loads((Path(root) / ".claude" / "notion-dev.config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


LIVE_MINUTES = 120        # the stop guard's and /notion-dev:ticket's heartbeat window
TICKET_MARKER = re.compile(r"[A-Za-z0-9_-]+-[0-9]+")
TICKET_BRANCH = r"refs/heads/ticket/({key}-[0-9]+)(?:-|$)"     # `workflow.claim`'s branch shape
ANY_KEY = r"[A-Za-z0-9_-]+?"
GIT_FAST = 5              # a local git read that takes longer is skipped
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
        if marker and marker.get("state") in ("complete", "dismissed"):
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


# ---------------------------------------------------------------- card

FETCH_SECONDS = 10
SOURCE_SECONDS = 15
STALE_DAYS = 7
SOURCE_LINES = 3
MAX_LINES = 30
TEXT_LIMIT = 240
REASON_LIMIT = 400            # a failure reason can carry the command that fixes it
TAGS = ("fact", "stale", "warn")
ACTIONS = [{"label": "Talk it through", "prompt": "/notion-dev:status"}]
RESOLVED = ("merged", "delivered", "done", "dropped")
KEY_IN_TEXT = re.compile(r"[A-Z][A-Z0-9]{1,9}-\d+")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
# `next_phase` composes these causes; a coordinator ended on one is waiting for the owner.
WAIT_CAUSES = ("approval needed: ", "owner question: ")


def clean(text, limit=TEXT_LIMIT):
    """One printable line: source and brief text is data, never terminal control."""
    text = CONTROL.sub(" ", str(text)).rstrip()
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


def line(text, tag="fact", ref=None, limit=TEXT_LIMIT):
    out = {"text": clean(text, limit), "tag": tag}
    if ref:
        out["ref"] = clean(ref)
    return out


def section(title, lines, note=None):
    if not lines:
        return None
    out = {"title": title, "lines": lines}
    if note:
        out["note"] = note
    return out


def capped(lines, limit=MAX_LINES):
    if len(lines) <= limit:
        return lines
    return lines[:limit] + [line("+%d more" % (len(lines) - limit))]


def parse_iso(stamp):
    """An aware datetime from an ISO stamp (`Z` or an offset; none means UTC), else None."""
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def dictionary(value):
    return value if isinstance(value, dict) else {}


def kill_tree(process):
    """The child and everything it started: a surviving grandchild keeps running past its cap."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=5)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    process.kill()
    process.wait()


def run_capped(argv, cwd, timeout):
    """(exit code, or None on timeout; stdout; stderr). Output goes to files, never to pipes a
    grandchild could hold open past the cap."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "PYTHONUTF8": "1"}
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(argv, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                   env=env, start_new_session=os.name != "nt")
        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            kill_tree(process)
            code = None
        out.seek(0)
        err.seek(0)
        return code, out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")


def in_flight(root, now):
    lines = []
    for item in inflight(root, now)["items"]:
        parts = [item["label"]]
        if item.get("phase"):
            parts.append(str(item["phase"]))
        if item.get("age_days") is not None:
            parts.append("%dd ago" % item["age_days"])
        text = " \u00b7 ".join(parts)
        if item.get("resume"):
            text += " \u2014 " + item["resume"]
        if item.get("note"):
            text += " \u2014 " + item["note"]
        age = item.get("age_days", 0)
        old = item["kind"] == "leftover-worktree" or (item.get("resume") and (age is None or age >= STALE_DAYS))
        lines.append(line(text, "stale" if old else "fact", item.get("ticket") or item.get("epic")))
    return section("In flight", lines)


def waiting(root, now):
    """Epic runs that ended on an approval or an owner question. Ticket run markers carry only a
    free-text `cause`, so nothing is read into it."""
    lines = []
    runs = Path(root) / ".claude" / "notion-dev" / "runs"
    for item in inflight(root, now)["items"]:
        if item["kind"] != "epic-run" or not item.get("resume"):
            continue
        marker = read_object(runs / ("coordinator-" + item["epic"] + ".json")) or {}
        state = read_object(marker["state_path"]) if isinstance(marker.get("state_path"), str) else None
        cause = (state or {}).get("cause")
        if isinstance(cause, str) and any(prefix in cause for prefix in WAIT_CAUSES):
            lines.append(line(item["label"] + " \u2014 " + cause, "warn", item["epic"]))
    return section("Waiting", lines)


def brief_rows(path):
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").split("\n")


def closed_brief(rows):
    header = next((r for r in rows if r.startswith("Epic: ") and "Status: " in r), "")
    return "Status: closed" in header


def open_epic(path):
    """Whether a brief covers its epic's children; an unreadable one does (`epics` warns about it)."""
    try:
        return not closed_brief(brief_rows(path))
    except (OSError, ValueError):
        return True


def brief_lines(root, path):
    """The card lines of one epic brief; [] when the epic is closed; ValueError when unreadable."""
    rows = brief_rows(path)
    if closed_brief(rows):
        return []
    start = next((i for i, r in enumerate(rows) if r.rstrip() == "## Next"), None)
    if start is None:
        raise ValueError("no `## Next` heading")
    logical = []
    for row in rows[start + 1:]:
        if row.startswith("## "):
            break
        if row[:1] in (" ", "\t") and logical and row.strip():
            logical[-1] += " " + row.strip()
        elif row.strip():
            logical.append(row.strip())
    if not logical:
        raise ValueError("`## Next` is empty")
    first = next((r for r in logical if r.startswith("1. ")), None)
    claimed = [r for r in logical if r.startswith(("In progress: ", "Blocked: "))]
    if first:
        shown = ["next: " + first[3:].replace("**", "")] + claimed
    else:                                   # `epic complete`, the goal-met form, or all claimed
        shown = ([] if logical[0] in claimed else [logical[0]]) + claimed
    key = epic_key(path)
    title = next((r[2:].strip() for r in rows if r.startswith("# ")), key)
    title = title.replace("[%s]" % key, "").strip()
    rel = path.relative_to(root).as_posix()
    ok, date, _ = git(["log", "-1", "--format=%cs", "--", rel], root, timeout=GIT_FAST)
    head = "%s %s (brief %s)" % (key, title, date if ok and date else "not committed")
    return [line(head, ref=rel)] + [line("  " + r) for r in shown]


def epic_key(path):
    """The epic a brief belongs to: the key its filename starts with."""
    return "-".join(path.stem.split("-")[:2])


def brief_paths(root):
    directory = dictionary(config(root).get("knowledge")).get("dir") or "knowledge"
    return sorted((Path(root) / directory / "epic").glob("*.md"))


def epics(root):
    root = Path(root)
    lines = []
    for path in brief_paths(root):
        try:
            lines += brief_lines(root, path)
        except (OSError, ValueError) as error:
            lines.append(line("%s: cannot read the brief: %s" % (path.name, error), "warn"))
    return section("Epics", lines)


def ticket_list(root):
    """(synced, {key: ticket}) from the list the `tickets` command saves, or None when there is none yet.
    Version 1 was filled from Notion and counts as none. An issue without a ticket number is left out."""
    path = Path(root) / ".claude" / "notion-dev" / "tickets.json"
    if not path.is_file():
        return None
    body = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(body, dict) and body.get("version") == 1:
        return None
    if not isinstance(body, dict) or body.get("version") != 2 or not isinstance(body.get("tickets"), list):
        raise ValueError("tickets.json is not a version 2 ticket list")
    return body.get("synced"), {t["key"]: t for t in body["tickets"] if isinstance(t, dict) and t.get("key")}


def natural(key):
    head, _, number = key.rpartition("-")
    return head, int(number) if number.isdigit() else 0, key


def ticket_text(key, ticket):
    return "[%s] %s" % (key, ticket.get("title") or "")


def tickets(root, shown=()):
    """Unresolved tickets no epic brief covers, by status: not a child of an epic whose brief is not closed,
    and not a key an epic line shows (the epic's own ticket, or a child the list has not tagged). An
    epic container (`is_epic`) is not a ticket here. A child of an epic without a brief, or with a closed one, stays listed: nothing else would show it."""
    listed = ticket_list(root)
    if listed is None:
        return None
    synced, found = listed
    when = parse_iso(synced)
    stale = when is None or datetime.now(timezone.utc) - when > timedelta(days=STALE_DAYS)
    briefed = {epic_key(path) for path in brief_paths(root) if open_epic(path)}
    rows = sorted(((str(t.get("stage") or "?"), natural(k), k, t) for k, t in found.items()
                   if not t.get("is_epic") and str(t.get("epic")) not in briefed and k not in shown and t.get("stage") not in RESOLVED), key=lambda row: row[:2])
    lines = [line(status + " \u00b7 " + ticket_text(key, t), "stale" if stale else "fact", t.get("url"))
             for status, _, key, t in rows]
    note = "tickets as of " + (str(synced)[:10] if when else "unknown") + (" (stale)" if stale else "")
    return section("Tickets", capped(lines), note)


def done_since(root, since):
    """First-parent commits on origin's base branch after `since`, then tickets resolved after it."""
    root = Path(root)
    after = parse_iso(since)
    base = dictionary(config(root).get("git")).get("baseBranch") or "main"
    fetched = run_capped(["git", "fetch", "-q", "origin"], root, FETCH_SECONDS)[0] == 0
    refs = ["refs/remotes/origin/" + base, "refs/heads/" + base]
    ref = next((r for r in refs if git(["rev-parse", "--verify", "-q", r], root)[0]), None)
    lines = []
    if ref is None:
        lines.append(line("no ref for base branch " + base, "warn"))
    else:
        ok, out, err = git(["log", "--first-parent", "--since=" + since,
                            "--format=%h%x09%cs%x09%D%x09%s", ref, "--"], root)
        if not ok:
            lines.append(line("git log failed: " + err, "warn"))
        for row in out.splitlines() if ok else []:
            commit, date, refs_on, subject = (row.split("\t", 3) + ["", "", ""])[:4]
            tags = [r[len("tag: "):] for r in refs_on.split(", ") if r.startswith("tag: ")]
            tagged = " (tag %s)" % ", ".join(tags) if tags else ""
            lines.append(line("%s %s%s" % (date, subject, tagged), ref=commit))
    lines = capped(lines)
    try:
        listed = ticket_list(root)
    except (OSError, ValueError):
        listed = None                       # the Tickets section reports the broken list
    for key, ticket in sorted((listed or (None, {}))[1].items(), key=lambda item: natural(item[0])):
        changed = parse_iso(ticket.get("closed"))
        if after and changed and changed > after and ticket.get("stage") in RESOLVED:
            lines.append(line("%s \u2014 %s" % (ticket_text(key, ticket), ticket["stage"]), ref=ticket.get("url")))
    if not fetched and not lines:
        lines.append(line("nothing new on local refs", "stale"))
    return section("Done since", lines, None if fetched else "local refs")


def git_bash(exec_path):
    """Git for Windows' bash.exe above `git --exec-path`, or None."""
    for parent in Path(exec_path).parents:
        candidate = parent / "bin" / "bash.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def source_bash(root):
    """A bare `bash` on Windows finds System32's WSL launcher first, so ask git where its own is."""
    if os.name != "nt":
        return "bash"
    ok, out, _ = git(["--exec-path"], root, timeout=GIT_FAST)
    found = git_bash(out) if ok else None
    if found is None:
        raise OSError("Git for Windows bash.exe not found above `git --exec-path`")
    return found


def source_lines(name, command, bash, root):
    try:
        code, out, err = run_capped([bash, "-c", command], root, SOURCE_SECONDS)
    except OSError as error:
        return [line("%s: %s" % (name, error), "warn")]
    if code is None:
        return [line(name + ": timed out", "warn")]
    if code != 0:
        reason = next((r for r in err.splitlines()[::-1] + out.splitlines()[::-1] if r.strip()), "")
        text = "%s: exit %d%s" % (name, code, ": " + clean(reason.strip(), REASON_LIMIT) if reason else "")
        return [line(text, "warn", limit=len(text))]
    items = [r for r in out.splitlines() if r.strip()]
    return [line("%s: %d new" % (name, len(items)))] + [line("  " + clean(r).strip()) for r in items[:SOURCE_LINES]]


def shell_python(python):
    """`knowledge.python` as shell words: an existing path is one quoted word, `py -3` stays two."""
    return shlex.quote(slashed(python)) if os.path.isfile(python) else python


def log_failure(root, signature, where, observed):
    """One issue-log entry a day: the card is rendered every minute while the window is open, and
    nobody else records what it could not read. The source's name and output stay out: they are the
    owner's own, and the harvest publishes what it reads."""
    try:
        import issue_log
        import workflow
        path = workflow.local_dir(workflow.primary(str(root))) / issue_log.LOG_NAME
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if path.is_file():
            section = path.read_text(encoding="utf-8", errors="replace").split("## " + signature + "\n")
            if len(section) > 1 and "**Last seen**: " + today in section[-1].split("\n## ")[0]:
                return
        issue_log.record(str(root), signature, "degraded", where,
                         {"expected": "the card section reads", "observed": observed,
                          "effect": "the card shows a warning line instead"})
    except Exception:                    # a log that cannot be written never costs the card
        pass


def run_sources(root, since):
    """Every configured source in parallel, shown in rank order: `N new` and the newest lines."""
    root = Path(root)
    settings = config(root)
    sources = [s for s in settings.get("sources") or [] if isinstance(s, dict)]
    if not sources:
        return None
    sources.sort(key=lambda s: s["rank"] if isinstance(s.get("rank"), (int, float)) else float("inf"))
    when = parse_iso(since)
    values = {"{since}": when.strftime("%Y-%m-%d") if when else str(since),
              "{python}": shell_python(dictionary(settings.get("knowledge")).get("python") or "python3"),
              "{plugin}": slashed(Path(__file__).resolve().parent)}
    bash = source_bash(root)
    results = [None] * len(sources)

    def read(index, source):
        name = str(source.get("name") or "source")
        command = source.get("read")
        if not isinstance(command, str) or not command.strip():
            results[index] = [line(name + ": no `read` command", "warn")]
            return
        for placeholder, value in values.items():
            command = command.replace(placeholder, value)
        results[index] = source_lines(name, command, bash, root)

    threads = [threading.Thread(target=read, args=(i, s)) for i, s in enumerate(sources)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for index, rows in enumerate(results):
        if rows is None or rows[0]["tag"] == "warn":
            failed = re.search(r": (exit \d+|timed out|no `read` command)", rows[0]["text"] if rows else "")
            log_failure(root, "card:source-failed", "card Sources",
                        "source %d of %d: %s" % (index + 1, len(results),
                                                 failed.group(1).replace("`", "") if failed else "did not run"))
    return section("Sources", [row for i, rows in enumerate(results)
                               for row in rows or [line("source %d failed" % (i + 1), "warn")]])


def guarded(title, build, *args):
    """A section, or one `warn` line: a broken input never costs the rest of the card."""
    try:
        return build(*args)
    except Exception as error:
        log_failure(args[0], "card:section-failed", "card " + title, title + " section: " + type(error).__name__)
        return section(title, [line("%s unavailable: %s: %s" % (title, type(error).__name__, error), "warn")])


def card(root, since, now=None):
    root = Path(root).resolve()
    now = now or datetime.now(timezone.utc)
    # git fetch and the sources are the slow parts; side by side they stay under `cs`'s 20 s.
    slow = {}
    threads = [threading.Thread(target=lambda t=t, b=b: slow.update({t: guarded(t, b, root, since)}))
               for t, b in (("Done since", done_since), ("Sources", run_sources))]
    for thread in threads:
        thread.start()
    planned = guarded("Epics", epics, root)
    shown = {key for row in (planned or {}).get("lines", [])
             for key in KEY_IN_TEXT.findall(row["text"] + " " + row.get("ref", ""))}
    sections = [guarded("In flight", in_flight, root, now), guarded("Waiting", waiting, root, now), planned,
                guarded("Tickets", tickets, root, shown)]
    for thread in threads:
        thread.join()
    sections += [slow.get("Done since"), slow.get("Sources")]
    name = dictionary(config(root).get("project")).get("name") or root.name
    return {"version": 1, "project": str(name), "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "since": since, "sections": [s for s in sections if s], "actions": [dict(a) for a in ACTIONS]}


def validate(body):
    """What card.v1.schema.json requires, without a jsonschema library; [] means valid."""
    errors = []

    def shape(value, where, required, optional=()):
        if not isinstance(value, dict):
            errors.append(where + " is not an object")
            return {}
        errors.extend(where + " lacks " + key for key in required if key not in value)
        errors.extend(where + " has unknown key " + str(key) for key in value
                      if key not in required and key not in optional)
        return value

    def text(value, where, key, empty=False):
        if key in value and not (isinstance(value[key], str) and (empty or value[key])):
            errors.append(where + "." + key + " is not a string" + ("" if empty else " with content"))

    def items(value, where, key, minimum=0):
        found = value.get(key, [])
        if not isinstance(found, list) or (key in value and len(found) < minimum):
            errors.append("%s.%s is not a list of at least %d" % (where, key, minimum))
            return []
        return found

    top = shape(body, "card", ("version", "project", "generated", "since", "sections", "actions"))
    if "version" in top and top["version"] != 1:
        errors.append("card.version is not 1")
    for key in ("project", "generated", "since"):
        text(top, "card", key)
    for i, raw in enumerate(items(top, "card", "sections")):
        where = "sections[%d]" % i
        part = shape(raw, where, ("title", "lines"), ("note",))
        text(part, where, "title")
        text(part, where, "note", empty=True)
        for j, entry in enumerate(items(part, where, "lines", 1)):
            at = "%s.lines[%d]" % (where, j)
            row = shape(entry, at, ("text", "tag"), ("ref",))
            text(row, at, "text")
            text(row, at, "ref", empty=True)
            if "tag" in row and row["tag"] not in TAGS:
                errors.append(at + ".tag is not one of " + ", ".join(TAGS))
    for i, raw in enumerate(items(top, "card", "actions")):
        where = "actions[%d]" % i
        action = shape(raw, where, ("label", "prompt"))
        text(action, where, "label")
        text(action, where, "prompt")
    return errors


def publish(root):
    """Write `.claude/notion-dev/card-provider.json`, which tells `cs` how to run this script, the facts
    and, in a project with its tickets on GitHub, the `tickets` command.

    Only in a configured repository, and only when a command differs from the file's: a plugin
    update moves this script, a config change moves the interpreter."""
    root = Path(root)
    settings = read_object(root / ".claude" / "notion-dev.config.json")
    if settings is None:
        return
    python = dictionary(settings.get("knowledge")).get("python")
    if not isinstance(python, str) or not python.strip():
        python = "python3"
    # An existing file is one executable (a Windows path may hold spaces); else words, `py -3`.
    words = [python] if os.path.isfile(python) else python.split()
    argv = [slashed(word) for word in words + [os.path.abspath(__file__)]]
    beside = lambda name: argv[:-1] + [slashed(Path(os.path.abspath(__file__)).with_name(name))]
    body = {"version": 1, "argv": argv, "facts": beside("facts_card.py")}
    if dictionary(settings.get("tickets")):
        body["tickets"] = beside("tickets.py") + ["rpc"]
    pointer = root / ".claude" / "notion-dev" / "card-provider.json"
    current = read_object(pointer) or {}
    if {name: value for name, value in current.items() if name != "written"} == body:
        return
    from runtime import atomic_json          # lazy: the card itself needs neither
    from workflow import local_dir
    local_dir(root)                          # creates the self-ignoring directory
    atomic_json(pointer, dict(body, written=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    if argv[:1] == ["publish"]:
        parser.add_argument("--root", required=True, help="the project's main checkout")
        publish(parser.parse_args(argv[1:]).root)
        return 0
    parser.add_argument("--root", required=True, help="the project's main checkout")
    parser.add_argument("--since", required=True, help="ISO time of the last look")
    args = parser.parse_args(argv)
    if parse_iso(args.since) is None:
        parser.error("--since is not an ISO time: " + args.since)     # git would accept it as anything
    print(json.dumps(card(args.root, args.since), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
