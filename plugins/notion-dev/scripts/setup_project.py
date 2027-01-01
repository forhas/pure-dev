#!/usr/bin/env python3
"""A project's settings. `/notion-dev:setup` drives it.

  setup_project.py detect --root <main>    JSON: what can be known without asking, and the settings there are
  setup_project.py write --root <main>     writes the settings. A new project gets what `detect` found for
                    [options]              everything not given; a project that is set up changes only what is given
  setup_project.py check --root <main>     exit 1 with one sentence when the project cannot be worked on yet

Standard library only; output is UTF-8 and LF on every platform.
"""
import argparse
import copy
from datetime import date
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import card
import github as transport
from github import Rejected
import migrate
from runtime import atomic_json
from ticket_store import Refused

SCHEMA = "https://raw.githubusercontent.com/forhas/pure-dev/main/plugins/notion-dev/schema/notion-dev.config.schema.json"
STILL_IN_NOTION = "This project's tickets are still in Notion. Run /notion-dev:setup --from-notion."
NOT_SET_UP = "This project is not set up yet. Run /notion-dev:setup."
KEY = re.compile(r"[A-Z][A-Z0-9]{1,9}")
HOOK = "notion-dev:knowledge"
IWE = Path(__file__).resolve().parents[1] / "skills/knowledge/references/iwe"
OPTIONS = ("key", "name", "repo", "owner", "delivers", "base", "reviewer", "python", "steps")


def read(root):
    """The settings; {} when there are none. A damaged file is never taken for a missing one."""
    path = Path(root) / migrate.CONFIG
    if not path.is_file():
        return {}
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise Refused("%s is not valid JSON (%s). Repair it first." % (path, error))
    if not isinstance(config, dict):
        raise Refused("%s is not a JSON object. Repair it first." % path)
    return config


def state(config):
    if migrate.is_old(config):
        return "3.x"
    if config.get("ticketSystem"):
        return "notion"
    tickets, project = card.dictionary(config.get("tickets")), card.dictionary(config.get("project"))
    return "ready" if tickets.get("repo") and tickets.get("owner") and project.get("key") else "new"


def check(root):
    """The sentence that stops a command, or ""."""
    return {"3.x": migrate.OLD, "notion": STILL_IN_NOTION, "new": NOT_SET_UP, "ready": ""}[state(read(root))]


def moved_config(config, tickets):
    """The settings after the move from Notion."""
    new = {}
    for name, value in config.items():
        if name == "ticketSystem":
            new["tickets"] = {part: tickets[part] for part in ("repo", "owner", "delivers")}
        elif name not in ("inputSources", "tickets"):
            new[name] = value
    return new


# ---- GitHub ----

def origin(root):
    ok, url, _ = card.git(["remote", "get-url", "origin"], root)
    found = re.search(r"github[^:/]*[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url) if ok else None
    return found.group(1) if found else ""


def audience(github):
    """(visibility, the logins that can see the repository; [] when GitHub does not say)."""
    visibility = github.visibility()
    try:
        return visibility, [one["login"] for one in github.rest("GET", "collaborators?per_page=100")]
    except Rejected:
        return visibility, []


def short(names, most=6):
    return ", ".join(names[:most]) + (" and %d more" % (len(names) - most) if len(names) > most else "")


def seen_by(repo, visibility, people):
    if visibility == "public":
        return "%s is PUBLIC: everybody on the internet can read the tickets." % repo
    who = short(people, 12) if people else "everybody with access to the repository"
    return "%s is %s. Who can read the tickets: %s%s." % (
        repo, visibility, who, " and all members of the organization" if visibility == "internal" else "")


# ---- what the project looks like ----

def interpreter():
    """The first spelling that runs Python 3.8 or newer here; "" when none does. Windows has no python3."""
    for name in ("python3", "python", "py -3"):
        if runs(name):
            return name
    return ""


def runs(name):
    words = name.split()
    if not words or not shutil.which(words[0]):
        return False
    try:
        done = subprocess.run(words + ["-c", "import sys; sys.exit(sys.version_info < (3, 8))"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def base_branch(root):
    ok, name, _ = card.git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], root)
    if ok and name.startswith("origin/"):
        return name[len("origin/"):]
    return next((name for name in ("main", "master") if known(root, name)), "")


def known(root, branch):
    return any(card.git(["rev-parse", "--verify", "--quiet", ref + branch], root)[0] for ref in ("refs/remotes/origin/", "refs/heads/"))


def steps(root):
    """(what the project is built with, the verify steps that fit it)."""
    root, step = Path(root), lambda name, cmd, retries=3: {"name": name, "cmd": cmd, "retries": retries}
    if (root / "foundry.toml").is_file():
        if (root / "Makefile").is_file():
            return "Foundry and Make", [step("fmt", "forge fmt", 1), step("build", "make build"), step("test", "make test")]
        return "Foundry", [step("fmt", "forge fmt", 1), step("build", "forge build"), step("test", "forge test")]
    if (root / "package.json").is_file():
        scripts = card.dictionary((card.read_object(root / "package.json") or {}).get("scripts"))
        found = [step(name, "npm run " + name, 2 if name == "lint" else 3) for name in ("build", "lint", "test") if name in scripts]
        if (root / "tsconfig.json").is_file():
            found.insert(1 if "build" in scripts else 0, step("tsc", "npx tsc --noEmit"))
        return "Node", found
    if (root / "pyproject.toml").is_file():
        return "Python", [step("test", "pytest")]
    return "", []


CHECK = re.compile(r"((python3?|py -3) -m (pytest|unittest)|pytest|tox|(make|npm|pnpm|yarn|go|cargo|dotnet|mvn|gradle|[.]/gradlew)( run)? (test|check)"
                   r"|(bundle exec )?(rspec|rake (test|spec)))( [A-Za-z0-9_./:=@-]+)*")


def maybe(root):
    """Checks that the README names, or that a folder of tests suggests: `{"name", "cmd", "from"}`. A
    suggestion for the owner only: it is text from a file, so nothing runs or takes it by itself."""
    root, found = Path(root), []
    for path in sorted(p for p in root.iterdir() if p.is_file() and p.stem.lower() == "readme"):
        text, fenced = path.read_text(encoding="utf-8", errors="replace"), False
        for row in text.splitlines():
            if row.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
                continue
            for cmd in [row] if fenced else re.findall(r"`([^`]+)`", row):
                cmd = re.sub(r"^[$] |\s+#.*$", "", cmd.strip()).strip()
                if CHECK.fullmatch(cmd) and cmd not in [one["cmd"] for one in found]:
                    found.append({"name": "test", "cmd": cmd, "from": path.name})
    for folder in ("tests", "test") if not found else ():
        files = [p for p in sorted((root / folder).glob("**/*.py")) if p.name.startswith("test_") or p.name.endswith("_test.py")]
        if files and interpreter():
            pytest = any(re.search(r"^\s*(import|from) pytest\b", p.read_text(encoding="utf-8", errors="replace"), re.M) for p in files)
            found.append({"name": "test", "cmd": interpreter() + (" -m pytest " + folder if pytest else " -m unittest discover -s " + folder),
                          "from": folder + "/"})
    return found[:3]


def guessed_key(name):
    words = [word for word in re.split(r"[^A-Za-z0-9]+", name) if word]
    made = "".join(word[0] for word in words) if len(words) > 2 else (words or [""])[0][:4]
    made = re.sub(r"^[0-9]+", "", made).upper()
    return made if KEY.fullmatch(made) else ""


def move_state(root):
    """How far the move from Notion has come: "", previewed, begun, made or verified."""
    folder = Path(root) / ".claude/notion-dev"
    begun = card.read_object(folder / "import.json") or {}
    return ("verified" if begun.get("verified") else "made" if begun.get("done") else "begun" if begun.get("pages") else
            "previewed" if (folder / "import-draft.json").is_file() else "")


def detect(root):
    root = Path(root).resolve()
    config = read(root)
    repo = card.dictionary(config.get("tickets")).get("repo") or origin(root)
    hub = {"repo": repo, "login": "", "visibility": "", "people": [], "issues_on": None, "seen_by": "", "problem": "", "git": ""}
    if not repo:
        hub["problem"] = "This checkout has no `origin` on GitHub."
    else:
        try:
            github = transport.GitHub(repo, root)
            hub["login"] = github.viewer()
            hub["visibility"], hub["people"] = audience(github)
            hub["issues_on"] = bool(github.rest("GET", "").get("has_issues", True))
            hub["seen_by"] = seen_by(repo, hub["visibility"], hub["people"])
        except ValueError as error:         # Unavailable and Rejected
            hub["problem"] = str(error)
        if origin(root):
            hub["git"] = card.git_problem(root)
    kind, found = steps(root)
    folder = card.dictionary(config.get("knowledge")).get("dir") or "knowledge"
    ok, version, _ = tool("iwe")
    return {"state": state(config), "move": move_state(root), "root": str(root), "github": hub, "base": base_branch(root), "python": interpreter(),
            "name": root.name, "key": guessed_key(root.name), "stack": kind, "steps": found, "maybe": [] if found else maybe(root),
            "iwe": version if ok else "", "knowledge": {"dir": folder, "there": (root / folder / "index.md").is_file()},
            "config": config}


def tool(name):
    if not shutil.which(name):
        return False, "", ""
    try:
        done = subprocess.run([name, "--version"], stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False, "", ""
    return done.returncode == 0, done.stdout.decode("utf-8", "replace").strip(), ""


# ---- writing ----

def write(root, given, public_ok=False):
    """[what was done]. `given`: the options of OPTIONS that were named."""
    root = Path(root).resolve()
    config = read(root)
    kind = state(config)
    if kind in ("3.x", "notion"):
        raise Refused(check(root))
    new, first, out = copy.deepcopy(config), kind == "new", []
    get = lambda block: new.setdefault(block, {})
    project, git = get("project"), get("git")

    key = given.get("key") or project.get("key") or ""
    if not KEY.fullmatch(key):
        raise Refused("A project needs a key for its tickets, like SHOP: 2 to 10 capital letters and digits, a letter first (--key).")
    if not first and key != project["key"]:
        raise Refused("The key %s is part of the title of every ticket, so it stays." % project["key"])
    project["key"] = key
    project["name"] = given.get("name") or project.get("name") or root.name

    base = given.get("base") or git.get("baseBranch") or base_branch(root)
    if not base or given.get("base") and not known(root, base):
        raise Refused("There is no branch %s: name the branch that work starts from (--base)." % (base or "main or master"))
    git["baseBranch"] = base

    if first or any(given.get(name) not in (None, "") for name in ("repo", "owner", "delivers")):
        new["tickets"], said = tickets(root, card.dictionary(new.get("tickets")), given, public_ok)
        out += said
    if given.get("reviewer") or not new.get("reviewer"):
        new["reviewer"] = given.get("reviewer") or "codex"
    if given.get("steps") is not None:
        new["verify"] = dict(card.dictionary(new.get("verify")), steps=checked(given["steps"]))
    elif not new.get("verify"):
        new["verify"] = {"steps": steps(root)[1]}
    python = given.get("python") or ("" if card.dictionary(new.get("knowledge")).get("python") or not first else interpreter())
    if given.get("python") and not runs(python):
        raise Refused("`%s` does not run Python 3.8 or newer here." % python)
    if python and python != card.dictionary(new.get("knowledge")).get("python", "python3"):
        get("knowledge")["python"] = python
    if first:
        new = dict({"$schema": SCHEMA}, **new)

    folder = root / (card.dictionary(new.get("knowledge")).get("dir") or "knowledge")
    if first or not (folder / "index.md").is_file():
        made = scaffold(folder)
        if made:
            out.append("%s/ is ready for what the project learns." % folder.relative_to(root).as_posix())
        hooks = git.setdefault("postMergeHooks", [])
        if HOOK not in hooks:
            hooks.append(HOOK)
    if new != config:
        path = root / migrate.CONFIG
        path.parent.mkdir(exist_ok=True)
        atomic_json(path, new)
        out.insert(0, "%s is written." % migrate.CONFIG.as_posix())
    else:
        out.insert(0, "Nothing to change.")
    card.publish(root)
    return out


def tickets(root, old, given, public_ok):
    repo = given.get("repo") or old.get("repo") or origin(root)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise Refused("Which repository on GitHub holds the tickets? Name it: --repo owner/name.")
    github = transport.GitHub(repo, root)
    viewer = github.viewer()
    visibility, people = audience(github)
    seen = seen_by(repo, visibility, people)
    if visibility == "public" and not public_ok and repo != old.get("repo"):
        raise Refused(seen + " Nothing was written; --public-ok is the owner's own yes to that.")
    if not github.rest("GET", "").get("has_issues", True):
        raise Refused("Issues are switched off in %s: switch them on in its settings on GitHub." % repo)
    owner = given.get("owner") or old.get("owner") or viewer
    if people and owner.lower() not in [name.lower() for name in people]:
        raise Refused("%s has no access to %s, so nobody could accept tickets there." % (owner, repo))
    delivers = given["delivers"] == "yes" if given.get("delivers") else bool(old.get("delivers"))
    said = [seen, "Only %s can accept tickets." % owner]
    if owner.lower() != viewer.lower():
        said.append("`gh` is signed in as %s here, so this computer cannot accept any." % viewer)
    return dict(old, repo=repo, owner=owner, delivers=delivers), said


def checked(path):
    """The verify steps of a JSON file: [{"name", "cmd", "retries"?, "outputs"?}]."""
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise Refused("The verify steps could not be read: %s" % error)
    good = isinstance(found, list) and all(
        isinstance(one, dict) and set(one) <= {"name", "cmd", "retries", "outputs"}
        and all(isinstance(one.get(part), str) and one[part].strip() for part in ("name", "cmd"))
        and type(one.get("retries", 0)) is int and one.get("retries", 0) >= 0
        and isinstance(one.get("outputs", []), list) for one in found)
    if not good:
        raise Refused('The verify steps are a JSON list like [{"name": "test", "cmd": "make test", "retries": 3}].')
    return found


def scaffold(folder):
    """An empty knowledge bundle that passes its own check. What is there stays."""
    made = False
    if not (folder / ".iwe").exists():
        shutil.copytree(str(IWE), str(folder / ".iwe"))
        made = True
    for name, text in (("index.md", '---\nokf_version: "0.2"\n---\n# Index\n- [Update log](log.md) — this bundle\'s history\n'),
                       ("log.md", "# Update log\n\n## %s\n- bundle created\n" % date.today().isoformat())):
        if not (folder / name).exists():
            (folder / name).write_bytes(text.encode("utf-8"))
            made = True
    return made


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("detect", "write", "check"):
        one = commands.add_parser(name)
        one.add_argument("--root", required=True, help="the project's main checkout")
        if name == "write":
            one.add_argument("--key", help="the prefix of ticket numbers, like SHOP")
            one.add_argument("--name", help="the project's short name")
            one.add_argument("--repo", help="owner/name of the repository that holds the tickets")
            one.add_argument("--owner", help="the GitHub login that accepts tickets")
            one.add_argument("--delivers", choices=("yes", "no"), help="whether merged work is delivered in releases")
            one.add_argument("--base", help="the branch that work starts from")
            one.add_argument("--reviewer", choices=("codex", "copilot"))
            one.add_argument("--python", help="python3, python or py -3")
            one.add_argument("--steps", help="a JSON file with the verify steps")
            one.add_argument("--public-ok", action="store_true", help="the owner said that everybody may read the tickets")
    args = parser.parse_args(argv)
    try:
        if args.command == "detect":
            print(json.dumps(detect(args.root), ensure_ascii=False, indent=2))
        elif args.command == "write":
            print("\n".join(write(args.root, {name: getattr(args, name) for name in OPTIONS}, args.public_ok)))
        else:
            wrong = check(args.root)
            if wrong:
                print(wrong, file=sys.stderr)
                return 1
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
