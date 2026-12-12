"""Portable local execution boundaries; no provider calls or implicit pushes."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from runtime import atomic_json, digest, git, read_json, require, revision


def json_file(value, output):
    """Immutable UTF-8 artifact, not a locale-sensitive stdout pipe."""
    path = Path(output).resolve()
    if path.exists():
        require(read_json(path) == value, "output already contains different data; choose a new file")
    else:
        atomic_json(path, value)
    return {"file": str(path), "sha256": digest(path), "bytes": path.stat().st_size}


def followup_file(packet, output, recipe=None, config=None):
    from recording import followup_body
    convergence = read_json(config).get("convergence", {}) if config else None
    rendered = followup_body(read_json(packet), convergence)
    if recipe:
        # The adapter supplies live schema/association/approval decisions. Only the
        # title/content slots are filled here; no inferred provider properties.
        value = read_json(recipe)
        require(isinstance(value, dict) and set(value) == {"name", "target", "tool", "input", "title_property"},
                "recipe requires name/target/tool/input/title_property")
        require(value["tool"] == "mcp__notion__notion-create-pages", "follow-up recipe requires notion-create-pages")
        title = value.pop("title_property")
        args = value["input"]
        require(isinstance(title, str) and title and isinstance(args, dict)
                and isinstance(args.get("parent"), dict) and args["parent"]
                and isinstance(args.get("pages"), list) and len(args["pages"]) == 1,
                "declare one follow-up page and its actual parent")
        page = args["pages"][0]
        require(isinstance(page, dict) and isinstance(page.get("properties"), dict)
                and title not in page["properties"] and "content" not in page,
                "title/content are builder-owned; do not supply a second copy")
        page["properties"][title] = rendered["title"]
        page["content"] = rendered["body"]
        rendered = [value]
    return {**json_file(rendered, output), "instruction":
            "Use this UTF-8 file directly. A recipe output is ready for record-children --writes. "
            "Read data.host_call from record-next --begin and dispatch unchanged; never decode through a shell pipe."}


def tree_digest(directory):
    root = Path(directory).resolve()
    values = []
    for path in sorted(root.rglob("*")):
        require(not path.is_symlink(), "knowledge check/commit refuses symlinks")
        if path.is_file(): values.append((path.relative_to(root).as_posix(), digest(path)))
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode("utf-8")).hexdigest()


def commit_or_explain(root, *args):
    """`git commit --only`; a refusal (usually the project's own hook) carries what it printed."""
    proc = subprocess.run(["git", "-C", str(root), "commit", "--only", *args], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    require(proc.returncode == 0, "git commit refused (exit %d); nothing was committed:\n%s"
            % (proc.returncode, proc.stdout.strip()[-2000:]))


def retrieve_keys(project, ref, epic_root, budget, folder):
    """(exit code, {"kept", "reachable"} or None, cause) of one budgeted epic-root retrieve."""
    keys = Path(folder) / "keys.json"
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("knowledge.py")), "retrieve", "--project", str(project),
         "--ref", ref, "--root", epic_root, "--budget", str(budget),
         "--output", str(Path(folder) / "retrieved.md"), "--keys", str(keys)],
        capture_output=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONUTF8": "1"})
    if proc.returncode == 0: return 0, read_json(keys), None
    return proc.returncode, None, (proc.stdout.strip() or proc.stderr.strip())[-500:]


def retrieval_dropped(project, before, after, epic_root, budget):
    """What the epic root's retrieve held at `before` and no longer fits at `after`.

    A warning, never a gate. A concept the capture superseded is no longer reachable, so it
    is not a drop; a retrieve that cannot be compared says so instead of looking clean.
    """
    with tempfile.TemporaryDirectory(prefix="notion-dev-dropped-") as folder:
        code, new, cause = retrieve_keys(project, after, epic_root, budget, folder)
        if code == 0:
            code, old, cause = retrieve_keys(project, before, epic_root, budget, folder)
            if code == 3: return {"retrieveDropped": []}     # no root before this commit
        if code != 0:
            return {"retrieveDropped": [], "warning": "retrieve of %s not compared: %s" % (epic_root, cause)}
    dropped = [k for k in old["kept"] if k not in new["kept"] and k in new["reachable"]]
    if not dropped: return {"retrieveDropped": []}
    return {"retrieveDropped": dropped, "warning": "retrieve of %s no longer fits %d tokens, dropped: %s"
            % (epic_root, budget, ", ".join(dropped))}


def knowledge_commit(project, branch, run, message, recorded=(), epic_root=None):
    """Check and commit in one process; filtering stdout cannot authorize a commit.

    Caller still owns the existing primary lock, initial clean-bundle assertion,
    merge ancestry and push/convergence contract. No rollback or push here.
    """
    from workflow import primary, local_dir
    root = primary(project)
    require(Path(project).resolve() == root, "knowledge commit requires primary checkout")
    config_path = root / ".claude/notion-dev.config.json"
    config = read_json(config_path)
    directory = (root / config.get("knowledge", {}).get("dir", "knowledge")).resolve()
    require(directory != root and root in directory.parents and directory.is_dir(),
            "knowledge.dir must be an existing directory inside the primary checkout")
    relative = directory.relative_to(root).as_posix()
    require(relative.split("/")[0] not in {".git", ".claude"}, "unsafe knowledge directory")
    require(branch and git(root, "branch", "--show-current") == branch, "knowledge branch changed")
    owner = local_dir(root) / "locks/primary/owner"
    require(run and owner.is_file() and ("run: " + run) in owner.read_text(encoding="utf-8").splitlines(),
            "hold the existing primary writer lock under --run before check/commit")
    require(message.strip(), "commit message required")
    # `catchup.py` reads these: a merge a trailer names is never listed as unrecorded again.
    if recorded:
        require(all(re.fullmatch(r"[A-Za-z0-9._-]+", r) for r in recorded), "--recorded takes a ticket key or a merge sha")
        message = message.rstrip() + "\n\n" + "\n".join("Notion-Dev-Recorded: " + r for r in recorded)
    before_head, before = git(root, "rev-parse", "HEAD"), tree_digest(directory)
    # One immutable log per attempt: a retry must not rewrite evidence already receipted.
    log = local_dir(root) / ("knowledge-check-" + before + "-" + os.urandom(6).hex() + ".log")
    command = [sys.executable, str(Path(__file__).with_name("knowledge.py")), "check",
               "--config", str(config_path), "--dir", str(directory)]
    with log.open("xb") as stream:
        proc = subprocess.run(command, cwd=str(root), stdout=stream, stderr=subprocess.STDOUT,
                              env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    receipt = {"passed": False, "exit_code": proc.returncode, "log": str(log),
               "log_sha256": digest(log), "checked_tree": before, "head": before_head}
    if proc.returncode: return receipt
    require(tree_digest(directory) == before and git(root, "rev-parse", "HEAD") == before_head
            and git(root, "branch", "--show-current") == branch
            and owner.is_file() and ("run: " + run) in owner.read_text(encoding="utf-8").splitlines(),
            "knowledge/head/branch/lock changed during validation; do not commit")
    if not git(root, "status", "--porcelain", "--", relative):
        if not recorded:
            return {**receipt, "passed": True, "commit": None}
        # Trailer-only: without it catch-up re-lists every merge a capture-free record saw.
        # `--only` with no path commits HEAD's tree, never unrelated staged work.
        commit_or_explain(root, "--allow-empty", "-m", message)
    else:
        git(root, "add", "--", relative)
        commit_or_explain(root, "-m", message, "--", relative)
    require(tree_digest(directory) == before, "commit hook changed validated knowledge; do not push; inspect and recheck")
    require(not git(root, "status", "--porcelain", "--", relative), "knowledge changed during commit; do not push")
    commit = git(root, "rev-parse", "HEAD")
    budget = config.get("knowledge", {}).get("retrieveBudget", 8000)
    warning = retrieval_dropped(root, before_head, commit, epic_root, budget) if epic_root else {}
    return {**receipt, **warning, "passed": True, "commit": commit,
            "instruction": "Push only through the existing owned epic write-path after its branch/ancestry checks."}


def mutation_baseline(worktree):
    """No restore operation: refuse unsafe mutation of uncommitted implementation."""
    current = revision(worktree)
    require(current["clean"], "commit implementation or use an isolated copy before mutation testing")
    return {"passed": True, "revision": current,
            "instruction": "Mutate only explicitly named fixture/source paths in this clean baseline or an isolated copy. "
                           "Confirm the intended check fails, restore only your mutations, then verify the baseline again. "
                           "Never restore a directory or unrelated edits; recheck HEAD/status before restoration."}


def await_worker(state, worker, seconds=60):
    from runtime import Runtime
    rt = Runtime(state)
    result = rt.wait(worker, seconds)
    if result["result_available"] and result["status"] in {"result_ready", "consumed"}:
        return {"action": "judge-result", "passed": True, **rt.consume(worker, summary=True)}
    return {**result, "passed": False,
            "action": "answer-question" if result["status"] == "needs_input" else "continue-existing-worker",
            "instruction": "Pending is not failure. If this call is backgrounded, await THAT host task once; "
                           "do not poll its output file, nest grep/sleep loops or start a second waiter. "
                           "After the task finishes, inspect the worker for a late result before another bounded wait. "
                           "Host-return publication waits for the same agent's final response instead. "
                           "Timeout never authorizes cancellation, replacement or acceptance."}


GUIDES = {
    "intake": {"runtime.md": ["Requirements and evidence"], "boundaries.md": ["Actual host captures"]},
    "dispatch": {"runtime.md": ["Dispatch contract", "Wait and questions", "Publication, acceptance and cancellation"]},
    "review": {"runtime.md": ["Independent review and deltas"],
               "boundaries.md": ["One factual owner; freeze author-written ticket narrative", "Compact delta publication"]},
    "merge": {"runtime.md": ["Fresh authoritative ticket at the merge boundary"]},
    "record": {"boundaries.md": ["Release obligations are one ledger", "Canonical recording and execution", "Measurement"]},
}


def guide(stage):
    """Route existing authoritative sections without copying their contracts."""
    require(stage in GUIDES, "unknown stage")
    root = Path(__file__).resolve().parent.parent / "references"
    parts = ["# notion-dev " + stage + " contract\n\n"
             "Preserve the invocation, evidence, ownership and budgets. Load other stages only when reached."]
    for name, headings in GUIDES[stage].items():
        text = (root / name).read_text(encoding="utf-8")
        matches = list(re.finditer(r"^## (.+)$", text, re.M))
        parts.append("Source: references/" + name)
        for heading in headings:
            indexes = [i for i, m in enumerate(matches) if m[1] == heading]
            require(len(indexes) == 1, "stage guide heading missing or ambiguous: " + name + ":" + heading)
            i = indexes[0]
            parts.append(text[matches[i].start():
                matches[i + 1].start() if i + 1 < len(matches) else len(text)].rstrip())
    return "\n\n".join(parts) + "\n"
