#!/usr/bin/env python3
"""A notion-dev 3.x project to 4.0.0, driven by `/notion-dev:init` (design §9).

  migrate.py check --root <main>          exit 2 with one line when the config is from 3.x
  migrate.py plan --root <main>           JSON: the config changes, Carlos's open items, what is left of his state
  migrate.py apply-config --root <main>   write the migrated config (atomic, LF)
  migrate.py drop-sources --root <main> --name <name>...
  migrate.py unexclude --root <main>      remove the state folder's line from .git/info/exclude

Nothing here removes a worktree or a branch: init runs those git commands on the owner's yes.
`plan` writes nothing. Standard library only; output is UTF-8 and LF on every platform.
"""
import argparse
import copy
import json
from pathlib import Path
import re
import shlex
import sys

from runtime import Invalid, atomic_json, require

OLD = "this project's config is from notion-dev 3.x: run /notion-dev:init to migrate"
CONFIG = Path(".claude") / "notion-dev.config.json"
BRANCH = "carlos-state"
REMOTE = "origin"
STATE = ".claude/agent-memory/carlos"
MOVED = ("sources", "priorityOrder")
SECTIONS = {"follow-ups": "follow-up", "open items": "open-item"}
BULLET = re.compile(r"^[-*+]\s+(?:\[([ xX])\]\s*)?(.*)$")
DATED = re.compile(r"^(\d{4}-\d{2}-\d{2})\s*[·|-]\s*(.*)$")
SOURCE = re.compile(r"\s*[·|]\s*src:\s*")
CARD_HAS = re.compile(r"\bgit\b[^|;&]*\slog\b|\bgh\s+pr\b")      # "Done since" shows these


def is_old(config):
    """True for a config that carries a `carlos` block or one of its model roles."""
    if not isinstance(config, dict):
        return False
    models = config.get("models")
    return "carlos" in config or any(str(role).startswith("carlos") for role in
                                     (models if isinstance(models, dict) else {}))


def require_current(config):
    require(not is_old(config), OLD)


def names(sources):
    return ", ".join(str(s.get("name")) for s in sources if isinstance(s, dict))


def migrate_config(config):
    """(the 4.0.0 config, one line per change). An existing top-level key is never overwritten."""
    new, changes = copy.deepcopy(config), []
    old = new.pop("carlos", None)
    if old is not None:
        old = old if isinstance(old, dict) else {}
        for key in MOVED:
            if key not in old:
                continue
            value = old.pop(key)
            if key not in new:
                new[key] = value
                changes.append("carlos.%s moved to %s" % (key, key))
            elif new[key] != value:
                dropped = names(value) if key == "sources" else "; ".join(map(str, value))
                changes.append("conflict: kept the existing %s; carlos.%s (%s) is dropped" % (key, key, dropped))
        changes += ["carlos.%s dropped (was %s)" % (key, json.dumps(value, ensure_ascii=False))
                    for key, value in old.items()]
        changes.append("the carlos block is removed")
    models = new.get("models")
    if isinstance(models, dict):
        roles = [role for role in models if str(role).startswith("carlos")]
        for role in roles:
            del models[role]
            changes.append("models.%s dropped" % role)
        if roles and not models:
            del new["models"]
    return new, changes


def carlos_items(memory_md):
    """The unchecked `## Follow-ups` and `## Open items` of his state file, in file order."""
    found, kind, current = [], None, None
    for raw in memory_md.replace("\r\n", "\n").split("\n"):
        if re.match(r"^##\s", raw):
            kind, current = SECTIONS.get(raw.lstrip("#").strip().lower()), None
            continue
        if kind is None:
            continue
        bullet = BULLET.match(raw)
        if bullet:
            current = [kind, bullet.group(2).strip()]
            if bullet.group(1) not in ("x", "X"):
                found.append(current)
        elif current is not None and raw[:1].isspace() and raw.strip():
            current[1] += " " + raw.strip()
        else:
            current = None
    items = []
    for kind, text in found:
        parts = SOURCE.split(text, maxsplit=1)
        dated = DATED.match(parts[0])
        items.append({"kind": kind, "due": dated.group(1) if dated else None,
                      "text": (dated.group(2) if dated else parts[0]).strip(),
                      "source": parts[1].strip() if len(parts) > 1 else None})
    return [item for item in items if item["text"]]


def read_config(root):
    path = Path(root) / CONFIG
    require(path.is_file(), str(path) + " is missing; run /notion-dev:init")
    config = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(config, dict), str(path) + " is not a JSON object")
    return path, config


def exclude_file(root):
    from card import git
    ok, out, error = git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], root)
    require(ok and out, "git rev-parse failed: " + error)
    return Path(out)


def excludes(line):
    return line.strip().strip("/") == STATE


def state_memory(root):
    """His MEMORY.md: the worktree's copy, else the one committed on the local or remote branch."""
    from card import git
    path = Path(root) / STATE / "MEMORY.md"
    if path.is_file():
        return str(path), path.read_text(encoding="utf-8")
    for ref in (BRANCH, REMOTE + "/" + BRANCH):
        ok, out, _ = git(["show", ref + ":MEMORY.md"], root)
        if ok:
            return ref + ":MEMORY.md", out
    return None, ""


def plan(root):
    from card import git
    root = Path(root).resolve()
    _, config = read_config(root)
    new, changes = migrate_config(config)
    memory, text = state_memory(root)
    items = carlos_items(text)
    for item in items:
        due = " --due " + item["due"] if item["due"] else ""
        item["note"] = "cs add %s%s" % (shlex.quote(item["text"]), due)     # run from the main checkout
        item["ticket"] = '/notion-dev:create-task "%s"' % item["text"].replace('"', "'")
    knowledge = config.get("knowledge")
    epic = str((knowledge if isinstance(knowledge, dict) else {}).get("dir") or "knowledge").rstrip("/") + "/epic"
    duplicates = [str(s.get("name")) for s in new.get("sources") or [] if isinstance(s, dict)
                  and (CARD_HAS.search(str(s.get("read"))) or epic in str(s.get("read")))]
    branch = git(["rev-parse", "--verify", "--quiet", "refs/heads/" + BRANCH], root)[0]
    tracking = REMOTE + "/" + BRANCH
    has_tracking = git(["rev-parse", "--verify", "--quiet", "refs/remotes/" + tracking], root)[0]
    ahead = None
    if branch and has_tracking:
        ok, out, _ = git(["rev-list", "--count", tracking + ".." + BRANCH], root)
        ahead = int(out) if ok else None
    exclude = exclude_file(root)
    drafts = (config.get("carlos") or {}).get("draftsDir") or "carlos-drafts"
    worktree, dirty = None, []
    if (root / STATE / ".git").exists():
        worktree = str(root / STATE)
        ok, out, error = git(["status", "--porcelain"], worktree)
        require(ok, "git status failed in " + worktree + ": " + error)
        dirty = [line.strip() for line in out.splitlines()]      # what would block the removal
    # ls-remote goes to the network: only when there is 3.x state it could be about.
    remote, listed = False, ""
    if is_old(config) or worktree or branch or has_tracking:
        remote, listed, _ = git(["ls-remote", "--heads", REMOTE, BRANCH], root, timeout=15)
    return {"needed": is_old(config), "changes": changes, "project": root.name, "memory": memory, "items": items,
            "duplicate_sources": duplicates,
            "worktree": worktree, "dirty": dirty,
            "branch": branch, "remote_branch": bool(listed) if remote else has_tracking, "unpushed": ahead,
            "exclude": exclude.is_file() and any(map(excludes, exclude.read_text(encoding="utf-8").splitlines())),
            "drafts": str(root / drafts) if (root / drafts).is_dir() else None}


def apply_config(root):
    path, config = read_config(root)
    new, changes = migrate_config(config)
    if changes:
        atomic_json(path, new)
    return {"written": bool(changes), "changes": changes}


def drop_sources(root, wanted):
    path, config = read_config(root)
    sources = config.get("sources") or []
    unknown = [name for name in wanted if name not in [s.get("name") for s in sources]]
    require(not unknown, "no source named " + ", ".join(unknown))
    config["sources"] = [s for s in sources if s.get("name") not in wanted]
    atomic_json(path, config)
    return {"removed": wanted}


def unexclude(root):
    """With the worktree still there, the line is what keeps it out of `git status`."""
    require(not (Path(root) / STATE / ".git").exists(), "the state worktree " + STATE + " is still there; "
            "its exclude line stays until it is removed")
    path = exclude_file(root)
    if not path.is_file():
        return {"removed": False}
    lines = path.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if not excludes(line)]
    if kept != lines:
        with open(str(path), "w", encoding="utf-8", newline="\n") as stream:
            stream.write("".join(line + "\n" for line in kept))
    return {"removed": kept != lines}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "plan", "apply-config", "drop-sources", "unexclude"):
        command = commands.add_parser(name)
        command.add_argument("--root", required=True, help="the project's main checkout")
        if name == "drop-sources":
            command.add_argument("--name", action="append", required=True, help="repeatable")
    args = parser.parse_args(argv)
    if args.command == "check":
        path = Path(args.root) / CONFIG
        if path.is_file() and is_old(json.loads(path.read_text(encoding="utf-8"))):
            print(OLD, file=sys.stderr)
            return 2
        return 0
    if args.command == "drop-sources":
        result = drop_sources(args.root, args.name)
    else:
        result = {"plan": plan, "apply-config": apply_config, "unexclude": unexclude}[args.command](args.root)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
