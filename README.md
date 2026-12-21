# cs: open topics for Claude Code sessions

`cs` keeps one list of the things you have not finished in Claude Code: what each topic is, who it
waits on, what you do next, and one command to go back into the session.

```
  #  TOPIC                                        WAITING ON   LAST USED
  1  Litecoin support plan                        you          12-15  BTC-Gateway
     Review the plan and send the email.
  2  nodes-upgrade                                Talles       12-19  BTC-Gateway-STO-174, open now
     Upgrade Pollux in the agreed window.
```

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

## Daily use

| Command | Effect |
|---|---|
| `cs` | List open topics, newest first |
| `cs 2` | Resume topic 2 in its folder |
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
2. When you run `cs`, it asks Haiku to update the topic, "waiting on" and next step for sessions
   that changed. The call runs without your project context (about 700 input tokens plus the new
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
