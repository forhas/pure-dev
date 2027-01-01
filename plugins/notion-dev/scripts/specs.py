"""Cited spec sections (`specSources`, opt-in; guide: references/spec-sources.md): the review packet, the claim
check, and `drift`, which compares cited sections between two pins of the spec.

Imported only when the config declares `specSources`: a project without the key never loads
this module. For each source it finds the IDs the ticket cites, resolves each through the
project's own command and freezes the text with the pinned revision into one review input.
Any failure is an `Invalid` stop, and only reachable by a project that opted in.
Standard library only; run with knowledge.python. No shell: `resolve` is an argv array.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
import tempfile

from runtime import Invalid, atomic_json, git, read_json, require

LABEL_PREFIX = "specsource-"
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")
MAX_ID = 128
MAX_IDS = 200
MAX_SECTION = 64 * 1024
MAX_TOTAL = 512 * 1024
MAX_TICKET = 512 * 1024
TIMEOUT = 30
CHECKED = ".claude/notion-dev.spec-checked.json"    # the commit `drift` last checked; committed


class Unresolved(Invalid):
    """The command ran and has no text for this ID; anything else is a broken command."""


class Uninitialised(Invalid):
    """The spec sits in a submodule that was never checked out, so nothing in it can be read."""


def sources(config):
    """The validated `specSources` list, or None when the project did not opt in."""
    value = config.get("specSources")
    if not value:
        return None
    require(isinstance(value, list), "specSources must be a list")
    seen = set()
    for item in value:
        require(isinstance(item, dict) and set(item) == {"name", "path", "citation", "resolve"},
                "specSources entries need exactly name, path, citation and resolve")
        require(isinstance(item["name"], str) and NAME.fullmatch(item["name"]) and item["name"] not in seen,
                "specSources names must be unique and match " + NAME.pattern)
        seen.add(item["name"])
        require(isinstance(item["path"], str) and item["path"] and not Path(item["path"]).is_absolute()
                and ".." not in Path(item["path"].replace("\\", "/")).parts and not re.match(r"[A-Za-z]:", item["path"]),
                "specSources path must be relative to the repository, without ..")
        require(isinstance(item["citation"], str) and item["citation"], "specSources citation must be a regex")
        try:
            re.compile(item["citation"])
        except re.error as error:
            raise Invalid("specSources %s: citation is not a valid regex: %s" % (item["name"], error))
        require(isinstance(item["resolve"], list) and item["resolve"]
                and all(isinstance(part, str) and part for part in item["resolve"]),
                "specSources resolve must be a nonempty array of strings, never a shell string")
    return value


def cited(source, ticket_text):
    """Sorted unique IDs the ticket cites: group 1 of the citation regex, else the whole match."""
    require(len(ticket_text) <= MAX_TICKET, "ticket too large to scan for spec citations")
    found = set()
    for match in re.finditer(source["citation"], ticket_text):
        value = match.group(1) if match.re.groups else match.group(0)
        if value is None:
            continue
        require(len(value) <= MAX_ID and ID.fullmatch(value),
                "specSources %s: cited ID %r is not a plain identifier" % (source["name"], value))
        found.add(value)
    require(len(found) <= MAX_IDS, "specSources %s: more than %d cited IDs" % (source["name"], MAX_IDS))
    return sorted(found)


def argv(source, identifier, worktree, python, tree=None):
    """The resolve command with {id}, {path} and {python} substituted; `{python}` alone expands
    to the configured interpreter, which may be several words on Windows (`py -3`)."""
    out = []
    for part in source["resolve"]:
        if part == "{python}":
            require(python, "specSources resolve uses {python} but knowledge.python is not set")
            # An existing file is one executable (a Windows path may hold backslashes and spaces);
            # anything else is words, e.g. `py -3`.
            out.extend([python] if os.path.exists(python) else python.split())
        else:
            out.append(part.replace("{id}", identifier).replace("{path}", str(tree or Path(worktree) / source["path"])))
    return out


def run(source, identifier, worktree, python, tree=None):
    command = argv(source, identifier, worktree, python, tree)
    try:
        done = subprocess.run(command, cwd=str(worktree), capture_output=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Invalid("specSources %s: resolve failed for %s: %s" % (source["name"], identifier, error))
    if done.returncode != 0:
        raise Unresolved("specSources %s: %s does not resolve (exit %d): %s"
                         % (source["name"], identifier, done.returncode, done.stderr.decode("utf-8", "replace").strip()[:300]))
    try:
        text = done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise Invalid("specSources %s: resolve output for %s is not UTF-8" % (source["name"], identifier))
    text = text.replace("\r\n", "\n")
    if not text.strip():
        raise Unresolved("specSources %s: %s resolved to nothing" % (source["name"], identifier))
    require(len(text.encode("utf-8")) <= MAX_SECTION,
            "specSources %s: section %s exceeds %d bytes" % (source["name"], identifier, MAX_SECTION))
    return text


def digests(configured, ticket_text, worktree, python):
    """What intake records: per source, the pinned revision and a digest of each cited section.

    Raises on the first ID that does not resolve, so a bad citation stops before anything is built.
    """
    values, _ = snapshot(configured, ticket_text, worktree, python)
    return {value["name"]: {"revision": value["revision"],
                            "ids": {s["id"]: hashlib.sha256(s["text"].encode("utf-8")).hexdigest() for s in value["sections"]}}
            for value in values.values()}


def snapshot(configured, ticket_text, worktree, python):
    """One frozen review input per source that has citations: {label: value, ...} plus a summary.

    A source whose citation matches nothing contributes no input and is reported with empty
    ids, so the author sees the miss instead of a silent skip.
    """
    worktree = Path(worktree).resolve()    # {path} is substituted for a command that runs with cwd=worktree
    inputs, summary, total = {}, {}, 0
    for source in configured:
        ids = cited(source, ticket_text)
        summary[source["name"]] = {"ids": ids}
        if not ids:
            continue
        try:    # before the directory check: a folder inside an unpopulated submodule is absent, not wrong
            found = locate(worktree, "HEAD", source["path"])
        except (OSError, subprocess.SubprocessError) as error:
            raise Invalid("specSources %s: cannot read %s from the worktree: %s" % (source["name"], source["path"], error))
        if found and found[1] and not (worktree / found[1] / ".git").exists():
            raise Uninitialised("specSources %s: spec submodule %s is not initialised; run `git submodule update --init %s`"
                                % (source["name"], found[1], found[1]))
        require((Path(worktree) / source["path"]).is_dir(),
                "specSources %s: path %s is not a directory in the worktree (submodule not initialised?)"
                % (source["name"], source["path"]))
        try:
            revision = git(Path(worktree) / source["path"], "rev-parse", "HEAD")
        except (OSError, subprocess.SubprocessError) as error:
            raise Invalid("specSources %s: cannot read the pinned revision of %s: %s" % (source["name"], source["path"], error))
        sections = []
        for identifier in ids:
            text = run(source, identifier, worktree, python)
            total += len(text.encode("utf-8"))
            require(total <= MAX_TOTAL, "specSources: cited sections exceed %d bytes" % MAX_TOTAL)
            sections.append({"id": identifier, "text": text})
        inputs[LABEL_PREFIX + source["name"]] = {
            "kind": "spec-source", "name": source["name"], "path": source["path"], "revision": revision,
            "citation": source["citation"], "sections": sections}
        summary[source["name"]]["revision"] = revision
    return inputs, summary


# ---- drift: which cited sections changed between two pins of the spec -------------------------

def commit_of(root, value):
    try:
        return git(root, "rev-parse", "--verify", "--quiet", value + "^{commit}")
    except subprocess.CalledProcessError:
        return None


def locate(root, commit, path):
    """Where `commit` has `path`: (object id, submodule path or None, path inside it), or None.

    A tree or folder gives its own object id. A submodule, or a folder inside one, gives the
    submodule's pinned commit, its path here and the rest of `path` within it.
    """
    parts = PurePosixPath(path.replace("\\", "/")).parts
    if not parts:    # the repository itself
        return git(root, "rev-parse", commit + "^{tree}"), None, ""
    for end in range(1, len(parts) + 1):
        entry = git(root, "ls-tree", commit, "--", "/".join(parts[:end]))
        if not entry:
            return None
        mode, _, identifier = entry.split("\t", 1)[0].split()
        if mode == "160000":
            return identifier, "/".join(parts[:end]), "/".join(parts[end:])
    return identifier, None, ""


def spec_tree(root, found):
    """(repository, tree-ish) holding the located spec, or None when that submodule commit lacks it."""
    identifier, submodule, inside = found
    if not submodule:
        return Path(root), identifier
    repository = Path(root) / submodule
    hint = "run `git submodule update --init %s` in the primary checkout" % submodule
    if not (repository / ".git").exists():
        raise Uninitialised("spec submodule %s is not initialised; %s" % (submodule, hint))
    if not commit_of(repository, identifier):
        subprocess.run(["git", "-C", str(repository), "fetch", "-q", "origin"], capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=120, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        require(commit_of(repository, identifier), "spec commit %s is not in %s; %s" % (identifier[:7], submodule, hint))
    if not inside:
        return repository, identifier + "^{tree}"
    if not git(repository, "ls-tree", "-d", identifier, "--", inside):
        return None
    return repository, identifier + ":" + inside


def unsafe(name):
    """A tar member name that could land outside the target folder, on either platform."""
    parts = PurePosixPath(name).parts
    return ("\\" in name or PurePosixPath(name).is_absolute() or ".." in parts
            or any(re.match(r"[A-Za-z]:", part) for part in parts))


def extract(tree, path, destination):
    """Write the pinned spec tree into `destination`, whatever the checkout currently holds."""
    repository, treeish = tree
    done = subprocess.run(["git", "-C", str(repository), "archive", "--format=tar", treeish],
                          capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
    require(done.returncode == 0, "cannot read spec %s at %s: %s"
            % (path, treeish[:7], done.stderr.decode("utf-8", "replace").strip()[:300]))
    destination.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        for member in archive.getmembers():
            require(not unsafe(member.name) and (member.isdir() or member.isfile()),
                    "spec %s holds a link or an unsafe name: %s" % (path, member.name))
            target = destination.joinpath(*PurePosixPath(member.name).parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.extractfile(member).read())
                if member.mode & 0o111:    # a resolver may live in the spec; a no-op on Windows
                    target.chmod(target.stat().st_mode | (member.mode & 0o111))


def natural(key):
    return [int(part) if part.isdigit() else part for part in re.split(r"([0-9]+)", key)]


def settings(root):
    config = read_json(Path(root) / ".claude/notion-dev.config.json")
    configured = sources(config)
    require(configured, "specSources is not set in this project's config; there is nothing to compare")
    for source in configured:
        require(any("{path}" in part for part in source["resolve"]),
                "specSources %s: comparing two versions needs `resolve` to read from {path}" % source["name"])
    return configured, (config.get("knowledge") or {}).get("python") or "python3"


def drift(root, ref, tickets, since=None):
    """Cited IDs whose text differs between the pin `since` had (default: the commit stored on `ref`) and `ref`'s.

    `tickets` is [{"key", "epic", "file"}]. One generated fact per affected epic.
    """
    root = Path(root).resolve()
    configured, python = settings(root)
    new_commit = commit_of(root, ref)
    require(new_commit, "no such revision: " + ref)
    result = {"revision": new_commit, "since": None, "baseline": False,
              "changed": [], "missing": [], "unchecked": [], "epics": []}
    base = since
    if not base and git(root, "ls-tree", new_commit, "--", CHECKED):    # from the ref, never the checkout
        base = json.loads(git(root, "show", new_commit + ":" + CHECKED)).get("revision")
    if not base:
        return {**result, "baseline": True}
    old_commit = commit_of(root, base)
    require(old_commit, "revision %s is not in this repository; pass --since <rev>" % base)
    result["since"] = old_commit
    texts = {t["key"]: Path(t["file"]).read_text(encoding="utf-8") for t in tickets}
    epic_of = {t["key"]: t["epic"] for t in tickets}
    segments = {}    # epic -> one sentence part per source
    with tempfile.TemporaryDirectory(prefix="spec-drift-") as temporary:
        for source in configured:
            name, path = source["name"], source["path"]
            citing = {}
            for key in sorted(texts, key=natural):
                for identifier in cited(source, texts[key]):
                    citing.setdefault(identifier, []).append(key)
            if not citing:
                continue
            new, old = locate(root, new_commit, path), locate(root, old_commit, path)
            require(new, "specSources %s: %s does not exist at %s" % (name, path, ref))
            if old == new:
                continue
            new_tree = spec_tree(root, new)
            require(new_tree, "specSources %s: %s does not exist at %s" % (name, path, ref))
            old_tree = spec_tree(root, old) if old else None
            if old_tree is None:
                result["unchecked"].append(name)
                continue
            trees = {side: Path(temporary) / name / side for side in ("old", "new")}
            extract(old_tree, path, trees["old"])
            extract(new_tree, path, trees["new"])
            found, reason = {}, None
            for identifier in sorted(citing):
                for side, tree in trees.items():
                    try:
                        found[identifier, side] = run(source, identifier, root, python, tree)
                    except Unresolved as error:
                        found[identifier, side], reason = None, str(error)
            require(any(value is not None for value in found.values()),
                    "specSources %s: no cited ID resolves at either pin; the command looks broken, "
                    "or the tickets cite IDs that never existed: %s" % (name, reason))
            for side in trees:
                require(len(citing) < 2 or any(found[i, side] is not None for i in citing),
                        "specSources %s: no cited ID resolves at the %s pin; the command looks broken at that "
                        "version, or every cited section is new or gone (check by hand, then pass a later "
                        "--since): %s" % (name, side, reason))
            statuses = {}
            for identifier in sorted(citing):
                before, after = found[identifier, "old"], found[identifier, "new"]
                entry = {"source": name, "id": identifier, "tickets": citing[identifier]}
                if before is None and after is None:
                    result["missing"].append(entry)
                elif before != after:
                    statuses[identifier] = "added" if before is None else "removed" if after is None else "changed"
                    result["changed"].append({**entry, "status": statuses[identifier]})
            # A submodule is named by its own commits, a folder by this repository's.
            labels = [(o[0] if o[1] else c)[:7] for o, c in ((old, old_commit), (new, new_commit))]
            for epic in {epic_of[k] for i in statuses for k in citing[i]}:
                ids = [i for i in statuses if any(epic_of[k] == epic for k in citing[i])]
                keys = sorted({k for i in ids for k in citing[i] if epic_of[k] == epic}, key=natural)
                segments.setdefault(epic, []).append("Spec change in %s (%s to %s): %s; cited by %s" % (
                    name, labels[0], labels[1], ", ".join("%s (%s)" % (i, statuses[i]) for i in ids), ", ".join(keys)))
    result["epics"] = [{"epic": epic, "fact": " | ".join(segments[epic])
                        + ". These open tickets have not been re-checked against the new text."}
                       for epic in sorted(segments, key=natural)]
    return result


def mark(root, revision):
    atomic_json(Path(root) / CHECKED, {"revision": revision})


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description="Compare cited spec sections between two pins")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("drift")
    p.add_argument("--project", required=True); p.add_argument("--ref", required=True)
    p.add_argument("--tickets", required=True); p.add_argument("--since")
    p = commands.add_parser("mark")
    p.add_argument("--project", required=True); p.add_argument("--revision", required=True)
    args = parser.parse_args()
    try:
        if args.command == "mark":
            mark(args.project, args.revision)
        else:
            print(json.dumps(drift(args.project, args.ref, read_json(args.tickets), args.since), ensure_ascii=False, indent=2))
    except (Invalid, OSError, ValueError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
