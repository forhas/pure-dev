"""Add or remove the hooks, the /done command and the `cs` wrapper."""
import json
import os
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


def _is_ours(entry):
    return any(str(h.get("command", "")).endswith('/cs.py" hook') for h in entry.get("hooks", []))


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
        kept = [e for e in hooks.get(event, []) if not _is_ours(e)]
        if kept:
            hooks[event] = kept
        else:
            hooks.pop(event, None)
    if not hooks:
        settings.pop("hooks", None)


def _save_settings(path, settings):
    if path.exists():
        shutil.copy2(path, path.with_name("settings.json.bak-cs-%s" % time.strftime("%Y%m%d%H%M%S")))
    tmp = path.with_name("settings.json.cs-tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _wrappers(bin_dir):
    """File name -> content. `cs` serves bash, `cs.ps1` PowerShell, `cs.cmd` the Windows command
    prompt. PowerShell picks .ps1 first; .cmd would break arguments that contain & or |."""
    files = {"cs": '#!/bin/sh\nexec "%s" "%s" "$@"\n' % (_posix(sys.executable), _posix(SCRIPT))}
    if os.name == "nt":
        files["cs.cmd"] = '@"%s" "%s" %%*\r\n' % (sys.executable, SCRIPT)
        quote = lambda p: "'%s'" % str(p).replace("'", "''")
        files["cs.ps1"] = "\ufeff& %s %s @args\r\nexit $LASTEXITCODE\r\n" % (quote(sys.executable), quote(SCRIPT))
    return files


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

    bin_dir.mkdir(parents=True, exist_ok=True)
    for name, content in _wrappers(bin_dir).items():
        (bin_dir / name).write_bytes(content.encode("utf-8"))
        (bin_dir / name).chmod(0o755)
    on_path = [os.path.normcase(os.path.normpath(p)) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    if os.path.normcase(os.path.normpath(str(bin_dir))) not in on_path:
        print("warning: add %s to PATH" % bin_dir)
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
    for name in _wrappers(bin_dir):
        wrapper = bin_dir / name
        if wrapper.exists() and "cs.py" in wrapper.read_text(encoding="utf-8", errors="replace"):
            wrapper.unlink()
    print("Removed. The records stay in %s" % store.home())
    return 0
