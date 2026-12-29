"""/cs:setup, and the SessionStart step that follows the plugin root when an update moves it."""
import os
import sys
from pathlib import Path

from cs_tool import issues, install, store

# What `cs install` wrote to commands/done.md, now and in its first release. Only an exact copy
# is removed: a file the owner wrote or edited is theirs.
OLD_DONE_MD = (install.DONE_MD, install.DONE_MD.replace("disable-model-invocation: true\n", ""))


def setup(config_dir: Path, bin_dir: Path, plugin_root: Path, now=None) -> int:
    path = config_dir / "settings.json"
    try:
        settings = install._load_settings(path)
    except ValueError as e:
        print("%s is not valid (%s). Nothing was changed." % (path, e), file=sys.stderr)
        return 1
    changes, warnings = [], []

    names = []
    for name in install._wrappers():
        wrapper = bin_dir / name
        if wrapper.exists() and install.wrapper_target(wrapper) is None:
            warnings.append("%s exists and is not from cs. It was not changed." % wrapper)
        else:
            names.append(name)
    script = Path(plugin_root) / "cs.py"
    changes += ["wrote %s" % p for p in install.write_wrappers(bin_dir, script, names=names)]

    edits = []
    done = config_dir / "commands" / "done.md"
    old_done = done.is_file() and done.read_text(encoding="utf-8", errors="replace") in OLD_DONE_MD
    pre_plugin = old_done or install._has_ours(settings)
    if install._has_ours(settings):
        install._without_ours(settings)
        edits.append("removed the old cs hooks from %s" % path)
    if "cleanupPeriodDays" not in settings:
        settings["cleanupPeriodDays"] = 365
        edits.append("set cleanupPeriodDays: 365 in %s" % path)
    if edits:
        config_dir.mkdir(parents=True, exist_ok=True)
        backup = install._save_settings(path, settings, now)
        changes += edits + (["backed up the old settings to %s" % backup] if backup else [])

    if old_done:
        done.unlink()
        changes.append("removed the old /done command %s" % done)

    # Once per machine. Records are no sign of an earlier import: the hooks write them from the
    # moment the plugin is installed. A pre-plugin install's records already cover the history.
    marker = store.home() / "setup-imported"
    if not marker.exists():
        if not pre_plugin:
            from cs_tool import importer
            added = importer.import_sessions(config_dir / "projects")[0]
            if added:
                changes.append("imported %d sessions" % added)
        store.home().mkdir(parents=True, exist_ok=True)
        marker.write_bytes(b"")

    for line in changes or ["nothing to change"]:
        print(line)
    for text in warnings:
        print("warning:", text)
    install.path_warning(bin_dir)
    return 0


def refresh(bin_dir: Path, plugin_root: Path):
    """Point existing cs wrappers at plugin_root. Creates none: /cs:setup does that."""
    script = Path(plugin_root) / "cs.py"
    for name in install.WRAPPER_LINES:
        wrapper = bin_dir / name
        target = install.wrapper_target(wrapper)
        if target is None or _same(target[1], script):
            continue
        python = target[0] if os.path.isfile(target[0]) else sys.executable
        install.write_wrappers(bin_dir, script, python, [name])


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def refresh_main() -> int:
    """The SessionStart step: silent, and never fails a session."""
    try:
        refresh(install.bin_dir_default(), install.SCRIPT.parent)
    except Exception as e:
        issues.crash("refresh-wrapper", e, "the cs command may still run the previous version")
    return 0
