"""Cited spec sections for the review packet (`specSources`, opt-in; spec in the README).

Imported only when the config declares `specSources`: a project without the key never loads
this module. For each source it finds the IDs the ticket cites, resolves each through the
project's own command and freezes the text with the pinned revision into one review input.
Any failure is an `Invalid` stop, and only reachable by a project that opted in.
Standard library only; run with knowledge.python. No shell: `resolve` is an argv array.
"""
import hashlib
import os
from pathlib import Path
import re
import subprocess

from runtime import Invalid, git, require

LABEL_PREFIX = "specsource-"
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")
MAX_ID = 128
MAX_IDS = 200
MAX_SECTION = 64 * 1024
MAX_TOTAL = 512 * 1024
MAX_TICKET = 512 * 1024
TIMEOUT = 30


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


def argv(source, identifier, worktree, python):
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
            out.append(part.replace("{id}", identifier).replace("{path}", str(Path(worktree) / source["path"])))
    return out


def run(source, identifier, worktree, python):
    command = argv(source, identifier, worktree, python)
    try:
        done = subprocess.run(command, cwd=str(worktree), capture_output=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Invalid("specSources %s: resolve failed for %s: %s" % (source["name"], identifier, error))
    require(done.returncode == 0, "specSources %s: %s does not resolve (exit %d): %s"
            % (source["name"], identifier, done.returncode, done.stderr.decode("utf-8", "replace").strip()[:300]))
    try:
        text = done.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise Invalid("specSources %s: resolve output for %s is not UTF-8" % (source["name"], identifier))
    text = text.replace("\r\n", "\n")
    require(text.strip(), "specSources %s: %s resolved to nothing" % (source["name"], identifier))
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
