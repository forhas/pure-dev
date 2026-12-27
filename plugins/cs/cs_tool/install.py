"""Add or remove the hooks, the /done command and the `cs` wrapper."""
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from cs_tool import store

SCRIPT = Path(__file__).resolve().parent.parent / "cs.py"
EVENTS = ("UserPromptSubmit", "Stop")
MARKER = "<!-- cs-managed -->"
DONE_MD = """---
description: Close this topic in cs
disable-model-invocation: true
---
%s
The `cs` hook closes the topic before this text reaches you. If you read this, the hook did not
run. Tell the user to close the topic with `cs done <n>` and to run `cs install` again.
""" % MARKER


def _posix(path):
    return str(path).replace("\\", "/")


def _is_ours(hook):
    return str(hook.get("command", "")).endswith('/cs.py" hook')


def _has_ours(settings):
    hooks = settings.get("hooks", {})
    return any(_is_ours(h) for event in EVENTS for e in hooks.get(event, []) for h in e.get("hooks", []))


def _load_settings(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def _without_ours(settings):
    hooks = settings.get("hooks", {})
    for event in EVENTS:
        kept = []
        for entry in hooks.get(event, []):
            commands = entry.get("hooks", [])
            others = [h for h in commands if not _is_ours(h)]
            if len(others) == len(commands):
                kept.append(entry)
            elif others:  # the owner added a command of their own to our entry
                kept.append(dict(entry, hooks=others))
        if kept:
            hooks[event] = kept
        else:
            hooks.pop(event, None)
    if not hooks:
        settings.pop("hooks", None)


def _save_settings(path, settings, now=None):
    """Write settings.json. Return the backup of the old file, or None if there was none."""
    backup = None
    if path.exists():
        stamp = time.strftime("%Y%m%d%H%M%S", time.localtime(now))
        backup = path.with_name("settings.json.bak-cs-%s" % stamp)
        shutil.copy2(path, backup)
    tmp = path.with_name("settings.json.cs-tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return backup


def bin_dir_default():
    return Path.home() / ".local" / "bin"


def _wrappers(script=SCRIPT, python=None, windows=None):
    """File name -> content. `cs` serves bash, `cs.ps1` PowerShell, `cs.cmd` the Windows command
    prompt. PowerShell picks .ps1 first; .cmd would break arguments that contain & or |."""
    python = python or sys.executable
    files = {"cs": '#!/bin/sh\nexec "%s" "%s" "$@"\n' % (_posix(python), _posix(script))}
    if os.name == "nt" if windows is None else windows:
        files["cs.cmd"] = '@"%s" "%s" %%*\r\n' % (python, script)
        quote = lambda p: "'%s'" % str(p).replace("'", "''")
        files["cs.ps1"] = "\ufeff& %s %s @args\r\nexit $LASTEXITCODE\r\n" % (quote(python), quote(script))
    return files


# The lines _wrappers writes: (interpreter, script). Anything else named `cs` is not ours.
WRAPPER_LINES = {
    "cs": r'^exec "([^"\n]*)" "([^"\n]*cs\.py)" "\$@"',
    "cs.cmd": r'^@"([^"\n]*)" "([^"\n]*cs\.py)" %\*',
    "cs.ps1": r"^\ufeff?& '((?:[^'\n]|'')*)' '((?:[^'\n]|'')*cs\.py)' @args",
}


def wrapper_target(path):
    """Return (interpreter, script) of a wrapper cs wrote, or None."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    found = re.search(WRAPPER_LINES[path.name], text, re.M)
    if not found:
        return None
    if path.name == "cs.ps1":
        return tuple(part.replace("''", "'") for part in found.groups())
    return found.groups()


def write_wrappers(bin_dir, script=SCRIPT, python=None, names=None):
    """Write the wrappers (of this platform, or the ones named). Return the paths that changed."""
    files = _wrappers(script, python, True if names is not None else None)
    changed = []
    for name in files if names is None else names:
        path, data = bin_dir / name, files[name].encode("utf-8")
        if path.is_file() and path.read_bytes() == data and os.access(path, os.X_OK):
            continue
        bin_dir.mkdir(parents=True, exist_ok=True)
        tmp = bin_dir / ("%s.%d.tmp" % (name, os.getpid()))
        tmp.write_bytes(data)
        tmp.chmod(0o755)
        os.replace(tmp, path)
        changed.append(path)
    return changed


def path_warning(bin_dir):
    on_path = [os.path.normcase(os.path.normpath(p)) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    if os.path.normcase(os.path.normpath(str(bin_dir))) not in on_path:
        print("warning: add %s to PATH" % bin_dir)


def install(config_dir: Path, bin_dir: Path) -> int:
    path = config_dir / "settings.json"
    try:
        settings = _load_settings(path)
    except ValueError as e:
        print("%s is not valid (%s). Nothing was changed." % (path, e), file=sys.stderr)
        return 1
    before = json.dumps(settings, sort_keys=True)
    _without_ours(settings)
    command = '"%s" "%s" hook' % (_posix(sys.executable), _posix(SCRIPT))
    for event in EVENTS:
        settings.setdefault("hooks", {}).setdefault(event, []).append(
            {"hooks": [{"type": "command", "command": command, "timeout": 10}]})
    settings.setdefault("cleanupPeriodDays", 365)
    config_dir.mkdir(parents=True, exist_ok=True)
    if json.dumps(settings, sort_keys=True) != before:
        _save_settings(path, settings)

    done = config_dir / "commands" / "done.md"
    if done.exists() and MARKER not in done.read_text(encoding="utf-8", errors="replace"):
        print("warning: %s exists and is not from cs. /done was not installed." % done)
    else:
        done.parent.mkdir(exist_ok=True)
        done.write_text(DONE_MD, encoding="utf-8")

    write_wrappers(bin_dir)
    path_warning(bin_dir)
    print("Installed. Records: %s" % store.home())
    return 0


def uninstall(config_dir: Path, bin_dir: Path) -> int:
    path = config_dir / "settings.json"
    try:
        settings = _load_settings(path)
    except ValueError as e:
        print("%s is not valid (%s). Nothing was changed." % (path, e), file=sys.stderr)
        return 1
    if path.exists():
        before = json.dumps(settings, sort_keys=True)
        _without_ours(settings)
        if json.dumps(settings, sort_keys=True) != before:
            _save_settings(path, settings)
    done = config_dir / "commands" / "done.md"
    if done.exists() and MARKER in done.read_text(encoding="utf-8", errors="replace"):
        done.unlink()
    for name in _wrappers():
        wrapper = bin_dir / name
        if wrapper.exists() and "cs.py" in wrapper.read_text(encoding="utf-8", errors="replace"):
            wrapper.unlink()
    print("Removed. The records stay in %s" % store.home())
    return 0
