"""Everything that opens something outside this process: sessions, terminals, the app window."""
import os
import shlex
import sys
from pathlib import Path


def platform() -> str:
    if sys.platform == "win32":
        return "windows"
    return "wsl" if os.environ.get("WSL_DISTRO_NAME") else "linux"


def folder(rec) -> str:
    """The session's folder, or the main checkout if it was a worktree that is gone."""
    return next((d for d in (rec["cwd"], rec["repo_root"]) if d and os.path.isdir(d)), str(Path.home()))


def ps_quote(text) -> str:
    return "'%s'" % str(text).replace("'", "''")


def manual_command(rec) -> str:
    """What the owner can paste into a terminal of this platform."""
    if rec["kind"] == "note":
        return ""
    if platform() == "windows":
        return "Set-Location -LiteralPath %s; claude --resume %s" % (ps_quote(folder(rec)), rec["id"])
    return "cd %s && claude --resume %s" % (shlex.quote(folder(rec)), rec["id"])
