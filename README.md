# cs: open topics for Claude Code sessions

`cs` keeps one list of the things you have not finished in Claude Code: what each topic is, who it
waits on, what you do next, and one command to go back into the session.

```
cs ui
```

opens a window with three groups: **Needs you**, **Waiting for someone else** and **Nothing left to do**.
Each topic shows one short next action. Select it for the details. **Open** takes you into the session.
`cs` prints the same groups in the terminal.

A topic stays on the list until **you** close it.

## Requirements

- Claude Code (`claude` on `PATH`), signed in. Developed with 2.1.353.
- Python 3.10 or later (`python` on Windows, `python3` on Ubuntu).
- Git 2.31 or later (optional; used to resume after a worktree is deleted).

No Python packages.

## Install

Install once on each machine. Each machine keeps its own list.

Keep the clone where it is: the hooks and the `cs` command point to it.

### Windows (PowerShell)

```powershell
git clone https://github.com/forhas/claude-sessions.git $HOME\dev\claude-sessions
python $HOME\dev\claude-sessions\cs.py install
cs import
cs
```

### Ubuntu (plain Linux or WSL)

```bash
git clone https://github.com/forhas/claude-sessions.git ~/dev/claude-sessions
python3 ~/dev/claude-sessions/cs.py install
cs import
cs
```

The repository is private, so `git clone` needs your GitHub sign-in (`gh auth login`).

If `install` warns that `~/.local/bin` is not on `PATH`, add it and open a new terminal.
Open Claude Code sessions may need a restart before they use the new hooks.

### What install changes

| Change | Where |
|---|---|
| Two hooks (`UserPromptSubmit`, `Stop`) | `~/.claude/settings.json` (a backup is written first) |
| `cleanupPeriodDays: 365`, only if not set | `~/.claude/settings.json` |
| `/done` command | `~/.claude/commands/done.md` |
| `cs` wrapper (also `cs.ps1` and `cs.cmd` on Windows) | `~/.local/bin` |

## The window

| You see | Meaning |
|---|---|
| Group | What the work waits for: you, someone else, or nothing |
| Pulsing green dot | Claude is working in this session now |
| Solid green dot | The session is open in a terminal |
| Hollow dot | The session is not running |

- **Open** brings the session's terminal to the front. If the session is not running, it opens a new
  terminal in the right folder and resumes it. It never starts a second copy of a running session.
- **Open manually** (folded, in the details) has the complete command to paste into a terminal, for when
  Open does not work. Use it only if the session is not running, or you get a second copy.
- **Done** closes a topic. The message at the bottom has Undo for a few seconds; "Show closed" has Reopen.
- **Edit next action** and **Change status** replace Claude's text with yours until you remove it.

The window uses Chrome or Edge without tabs. A small server runs on your computer while the window is
open and stops about 15 seconds after you close it.

| Where you run `cs ui` | Window | Open |
|---|---|---|
| Windows | Chrome or Edge app window | Yes |
| WSL | The same, on the Windows desktop | Yes; an open session is found by its window title |
| Plain Linux | Default browser | No: use the manual command |

With Windows Terminal, Open brings its window to the front but cannot select the tab. From WSL it finds a
session only if its tab is the selected one.

## Daily use

| Command | Effect |
|---|---|
| `cs ui` | Open the window |
| `cs` | List open topics here, in the same groups |
| `cs show 2` | Details of topic 2 and its manual command |
| `cs 2` | Resume topic 2 here, or bring it to the front if it is open |
| `/done` | Inside a session: close its topic |
| `cs done 2 5` | Close topics |
| `cs all` | List closed topics too |
| `cs reopen 2` | Reopen a topic (numbers from `cs all`) |
| `cs next 2 "call Dana first"` | Set the next step yourself. `cs next 2` clears it. |
| `cs add "check the invoice Monday"` | A note with no session |
| `cs --no-refresh` | List without updating summaries (no tokens) |
| `cs import` / `cs import 90` | Add existing sessions of the last 30 (or 90) days |

Numbers refer to the **last list that was printed**.

A closed topic opens again if you send a new prompt in its session.

`/clear` and `/branch` start a new session, so you get a new topic. The old one stays until you
close it.

`/rename` in a session sets the topic name in the list.

## How it works

1. The hooks save your prompts and Claude's replies for each session to a small JSON file. This
   uses no tokens. Nothing depends on a clean shutdown.
2. When you run `cs`, or when the window opens or gets focus, it asks Haiku to update the status, next
   action and details of sessions that changed. Sessions where Claude still works are skipped. The call runs without your project context (about 1,000 input tokens plus the new
   turns, per changed session). It adds nothing to your sessions.
3. If that call fails or takes more than 45 seconds, the list still prints and the saved turns are used next time.

## What is not listed

- Background sessions (`claude --bg`) and headless runs (`claude -p`, Agent SDK).
- Subagents.
- A session with no prompt from you (for example, only `/config`).
- Cloud sessions and sessions on other machines.

## Data and privacy

- Records are in `~/.claude/cs/` (`CS_HOME` overrides). They hold prompt and reply text in plain
  text, like the Claude Code transcripts do.
- Each record keeps at most 16,000 characters of text since the last summary.
- Summaries send that text to Claude, under the account you are signed in with.
- The window's server accepts connections only from your own computer and needs a random key that
  changes at every start.
- `cleanupPeriodDays` controls how long Claude Code keeps transcripts. A topic can only be resumed
  while its transcript exists. Do not lower this value.

## Update

```powershell
git -C $HOME\dev\claude-sessions pull     # Windows
```

```bash
git -C ~/dev/claude-sessions pull         # Ubuntu
```

Run `cs install` again if you moved the clone or changed the Python installation.

## Uninstall

```
cs uninstall
```

This removes the hooks, `/done` and the wrapper. It keeps your records and `cleanupPeriodDays`.
Delete `~/.claude/cs` to remove the records.

## Troubleshooting

| Problem | Check |
|---|---|
| A session does not appear | `~/.claude/cs/errors.log`; `/hooks` inside Claude Code shows both hooks. Run `cs import`. |
| Open does nothing useful | Expand the topic and use "Open manually". |
| The window does not open | `cs ui` prints an address if it finds no Chrome or Edge. See `~/.claude/cs/errors.log`. |
| `cs` not found | `~/.local/bin` is on `PATH`; open a new terminal. |
| `warning: ... summary failed` | `claude` is signed in and online. The topic stays listed. |
| PowerShell blocks `cs.ps1` | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. |
| `/done` got a reply from Claude | The hook did not run. Use `cs done <n>` and run `cs install`. |
| `warning: damaged record skipped` | Delete that file, then run `cs import`. |

## Limits

- A summary can miss an action. Scroll the session when it matters, or set the step with `cs next`.
- The session name and `cs import` read transcript files. Anthropic can change that format in any
  release. Then names or import stop working; the list and resume still work.
- Resuming a session whose worktree was deleted starts it from the main repository folder.

## Develop

```
python -m unittest discover -s tests
```

Design and plan: `docs/superpowers/`.
