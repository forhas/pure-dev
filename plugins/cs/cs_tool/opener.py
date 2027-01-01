"""Everything that opens something outside this process: sessions, terminals, the app window."""
import base64
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

from cs_tool import issues

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# The title of docs/wsl-interop.md, which the README's troubleshooting links to.
WSL_INTEROP_HELP = "Windows programs do not start from WSL"


def platform() -> str:
    if sys.platform == "win32":
        return "windows"
    return "wsl" if os.environ.get("WSL_DISTRO_NAME") else "linux"


def folder(rec) -> str:
    """The session's folder, or the main checkout if it was a worktree that is gone."""
    return next((d for d in (rec["cwd"], rec["repo_root"]) if d and os.path.isdir(d)), str(Path.home()))


def ps_quote(text) -> str:
    # PowerShell accepts curly single quotes as quotes too.
    return "'%s'" % re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", str(text))


def manual_command(rec) -> str:
    """What the owner can paste into a terminal of this platform."""
    if rec["kind"] == "note":
        return ""
    if platform() == "windows":
        return "Set-Location -LiteralPath %s; claude --resume %s" % (ps_quote(folder(rec)), rec["id"])
    return "cd %s && claude --resume %s" % (shlex.quote(folder(rec)), rec["id"])


def prompt_command(root, prompt) -> str:
    """What the owner can paste to start a session with this prompt in root."""
    if platform() == "windows":
        return "Set-Location -LiteralPath %s; claude %s" % (ps_quote(root), ps_quote(prompt))
    return "cd %s && claude %s" % (shlex.quote(str(root)), shlex.quote(prompt))


def open_prompt(root, prompt):
    """Start a new session with this prompt in a new terminal in root. Return (ok, message)."""
    if not os.path.isdir(root):
        return False, "The project folder no longer exists."
    if platform() == "linux":
        return False, "This system has no known terminal. Use the manual command."
    try:
        new_terminal({"cwd": root, "repo_root": root, "prompt": prompt})
    except (OSError, subprocess.SubprocessError) as e:
        _no_terminal("Talk it through", e)
        return False, "No terminal opened (%s). Use the manual command." % e
    return True, "Opening a new session."


def clean_env():
    """Environment for a child that must not look like part of this Claude Code session."""
    return {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") or k == "CLAUDE_CONFIG_DIR"}


def open_topic(rec, states, started=None):
    """Bring the topic's terminal to the front, or resume it in a new one. Return (ok, message).

    started(shell) is called after a new terminal started. shell is None if it cannot be watched.
    """
    if rec["kind"] == "note":
        return False, "This topic is a note. There is no session to open."
    if states is None:
        return False, "Could not read which sessions are running. Use the manual command."
    live = states.get(rec["id"])
    if live:
        if focus_session(live):
            return True, "The session is open. Its terminal is in front."
        issues.record("open:terminal-not-found", "degraded", "Open", "the running session's terminal in front",
                      "no terminal window found", "the owner has to find the window")
        return False, "The session is running, but its terminal was not found. Look for it on the taskbar."
    if platform() == "linux":
        return False, "This system has no known terminal. Use the manual command."
    try:
        shell = new_terminal(rec)
    except (OSError, subprocess.SubprocessError) as e:
        _no_terminal("Open", e)
        return False, "No terminal opened (%s). Use the manual command." % e
    if started:
        started(shell)
    return True, "Opening the session in a new terminal."


def _no_terminal(where, error):
    issues.record("open:no-terminal", "failed", where, "a new terminal", error, "nothing was opened")


def focus_session(live) -> bool:
    where = platform()
    try:
        if where == "windows":
            return bool(live["pid"]) and _focus_helper(live["pid"])
        if where == "wsl":
            return bool(live["name"]) and focus_window(live["name"])
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def new_terminal(rec):
    """Resume rec's session, or start one with rec["prompt"], in a new terminal."""
    exe = shutil.which("claude")
    if not exe:
        raise OSError("claude not found on PATH")
    if platform() == "windows":
        shell = subprocess.Popen(
            ["powershell.exe", "-NoLogo", "-NoExit", "-Command", "& %s %s" % (
                ps_quote(exe), ps_quote(rec["prompt"]) if "prompt" in rec else "--resume %s" % rec["id"])],
            cwd=folder(rec), env=clean_env(), creationflags=subprocess.CREATE_NEW_CONSOLE)
        try:
            _focus_helper(shell.pid)
        except (OSError, subprocess.SubprocessError):
            pass  # the terminal runs, only not in front
        return shell
    claude_args = shlex.quote(rec["prompt"]) if "prompt" in rec else "--resume %s" % rec["id"]
    script = "cd %s && claude %s; exec bash" % (shlex.quote(folder(rec)), claude_args)
    packed = base64.b64encode(script.encode("utf-8")).decode("ascii")
    # wsl.exe takes quotes around the distribution name literally.
    args = '-d %s -e bash -lic "source <(echo %s|base64 -d)"' % (os.environ["WSL_DISTRO_NAME"], packed)
    _powershell("Start-Process wsl.exe -ArgumentList %s" % ps_quote(args)).check_returncode()


def app_window(url) -> bool:
    """Open url in a browser window without tabs. False if no browser started."""
    where = platform()
    if where == "linux":
        return webbrowser.open(url)
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")] \
        if where == "windows" else ["/mnt/c/Program Files", "/mnt/c/Program Files (x86)"]
    failure = None
    for name in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
        for root in filter(None, roots):
            exe = Path(root) / name
            if exe.exists():
                try:
                    subprocess.Popen([str(exe), "--app=" + url, "--window-size=1100,900"], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=clean_env(),
                                     cwd="/mnt/c" if where == "wsl" else None)
                except OSError as e:  # installed, but it does not start: try the next one
                    failure = e
                    continue
                return True
    issues.record("window:no-browser", "degraded", "cs ui", "a Chrome or Edge window",
                  failure or "no Chrome or Edge found", "only the window's address was printed")
    if failure and where == "wsl":
        print("cs ui: %s. WSL interop may be off: see \"%s\" (docs/wsl-interop.md of cs)." % (failure, WSL_INTEROP_HELP),
              file=sys.stderr)
    return False


def focus_window(title) -> bool:
    """Bring a window with this exact title to the front."""
    if platform() == "linux":
        return False
    try:
        return _powershell(FOCUS_BY_TITLE % ps_quote(title)).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _powershell(script):
    packed = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", packed],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=20, creationflags=NO_WINDOW, cwd="/mnt/c" if platform() == "wsl" else None)


# Exit code 0 if a visible window has this title. Claude Code puts a status sign before the session
# name, and Windows may put "Administrator:" first.
FOCUS_BY_TITLE = r"""
Add-Type @'
using System; using System.Text; using System.Text.RegularExpressions; using System.Runtime.InteropServices;
public static class W {
  delegate bool P(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(P p, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] static extern void keybd_event(byte k, byte s, uint f, UIntPtr e);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  public static bool Focus(string end) {
    IntPtr found = IntPtr.Zero;
    EnumWindows((h, l) => { var s = new StringBuilder(500); GetWindowText(h, s, 500);
      if (IsWindowVisible(h) && Regex.IsMatch(s.ToString(), @"^(Administrator:\s+)?(\S{1,2} )?" + Regex.Escape(end) + "$")) { found = h; return false; }
      return true; }, IntPtr.Zero);
    if (found == IntPtr.Zero) return false;
    if (IsIconic(found)) ShowWindow(found, 9);
    SetForegroundWindow(found);
    if (GetForegroundWindow() != found) { keybd_event(18,0,0,UIntPtr.Zero); SetForegroundWindow(found); keybd_event(18,0,2,UIntPtr.Zero); }
    return true;
  }
}
'@
if ([W]::Focus(%s)) { exit 0 } else { exit 1 }
"""


def _focus_helper(pid) -> bool:
    # A separate process, because it must leave its own console to look at another one.
    script = Path(__file__).resolve().parent.parent / "cs.py"
    return subprocess.run([sys.executable, str(script), "focus", str(pid)], stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20,
                          creationflags=NO_WINDOW).returncode == 0


def focus_pid(pid: int) -> bool:
    """Windows: bring the console window of a process to the front. Run in the helper process."""
    import ctypes
    from ctypes import wintypes
    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    kernel.GetConsoleWindow.restype = user.GetForegroundWindow.restype = user.GetAncestor.restype = wintypes.HWND
    user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    for name in ("IsIconic", "IsWindowVisible", "SetForegroundWindow"):
        getattr(user, name).argtypes = [wintypes.HWND]
    kernel.FreeConsole()
    window = None
    for _ in range(20):  # a terminal that has just started needs a moment
        if kernel.AttachConsole(pid):
            window = kernel.GetConsoleWindow()
            kernel.FreeConsole()
            if window and not user.IsWindowVisible(window):
                window = user.GetAncestor(window, 3)  # Windows Terminal owns a hidden console window
            if window and user.IsWindowVisible(window):
                break
            window = None
        time.sleep(0.1)
    if not window:
        return False
    if user.IsIconic(window):
        user.ShowWindow(window, 9)
    user.SetForegroundWindow(window)
    if user.GetForegroundWindow() != window:  # Windows allows it after a key event
        user.keybd_event(0x12, 0, 0, 0)
        user.SetForegroundWindow(window)
        user.keybd_event(0x12, 0, 2, 0)
    return True
