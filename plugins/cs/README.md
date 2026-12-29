# cs: open topics for Claude Code sessions

`cs` keeps one list of the things you have not finished in Claude Code, across all your projects:
what each topic is, who it waits on, what you do next, and one click to go back into the session.

```
cs ui
```

opens a window with three groups: **Needs you**, **Waiting for someone else** and **Nothing left to do**.
Each topic shows one short next action. Select it for the details. **Open** takes you into the session.
`cs` prints the same groups in the terminal.

Pick a project at the top to see only its topics. For a project set up with
[notion-dev](../notion-dev/), its **project card** shows above them: what is in flight, what each
epic does next, open tickets, what was done and what came in by mail or Slack since your last look.

A topic stays on the list until **you** close it.

## Requirements

- Claude Code (`claude` on `PATH`), signed in. Developed with 2.1.353.
- Python 3.10 or later (`python` on Windows, `python3` on Ubuntu). `py -3` works too.
- Git 2.31 or later. Optional, but without it there are no projects and no cards, and a session
  whose worktree was deleted cannot be resumed from its repository.
- On Windows, Git for Windows: Claude Code runs the plugin's hooks through Git Bash.

No Python packages.

## Install

`cs` is a plugin in the [pure-dev](https://github.com/forhas/pure-dev) marketplace. Inside Claude
Code:

```
/plugin marketplace add forhas/pure-dev
/plugin install cs@pure-dev
/reload-plugins
/cs:setup
```

Run `/cs:setup` once on each machine. Each machine keeps its own list: the dev box (Windows) and
WSL each have their own.

If `/cs:setup` warns that `~/.local/bin` is not on `PATH`, add it and open a new terminal. Then
`cs ui` works from PowerShell, the Windows command prompt, Git Bash and Ubuntu (after `/cs:setup` on
each machine). On Windows, `~/.local/bin` must be on `PATH` for both Git Bash and PowerShell.

### What `/cs:setup` changes

It prints one line per change, or `nothing to change`. Running it again is safe.

| Change | Where |
|---|---|
| `cs` wrapper (also `cs.ps1` and `cs.cmd` on Windows) | `~/.local/bin` |
| `cleanupPeriodDays: 365`, only if not set | `~/.claude/settings.json` (a backup is written first) |
| The hooks and `/done` of a standalone install, removed | `~/.claude/settings.json`, `~/.claude/commands/done.md` |
| Existing sessions of the last 30 days imported, once per machine | `~/.claude/cs/` |

The hooks themselves come with the plugin (`UserPromptSubmit` and `Stop` record each session;
`SessionStart` keeps the wrapper pointed at the current plugin version after an update). Nothing
else in your settings changes.

### Moving from the standalone install

Used `cs` from its own clone (`cs.py install`) before? Install the plugin as above and run
`/cs:setup`. It removes the old hooks from `~/.claude/settings.json` (so nothing is recorded
twice) and the old `~/.claude/commands/done.md` (only if you never edited it), points the `cs` wrapper at the plugin, and keeps
all your records. It skips the first import, since your records already cover the history.

Restart open Claude Code sessions afterwards. Then you may delete the old clone, unless
`/cs:setup` warned that a `cs` wrapper is not from `cs`: that one may still run the clone.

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
- **Add note** adds a topic with no session, with an optional due date and project.

The window uses Chrome or Edge without tabs. A small server runs on your computer while the window is
open and stops about 15 seconds after you close it.

| Where you run `cs ui` | Window | Open |
|---|---|---|
| Windows | Chrome or Edge app window | Yes |
| WSL | The same, on the Windows desktop | Yes; an open session is found by its window title |
| Plain Linux | Default browser | No: use the manual command |

With Windows Terminal, Open brings its window to the front but cannot select the tab. From WSL it finds a
session only if its tab is the selected one.

## Projects and the project card

The selector at the top lists **All projects** and each project your topics belong to. A project
is the main checkout of a topic's folder, so a ticket worktree counts as its repo.

When a repo publishes a card (notion-dev does, from `/notion-dev:init` on), picking the project
shows the card above its topics. `cs` runs the repo's card program, renders what it prints and
knows nothing else about it. The window runs the program at most once a minute per project
(`cs card` runs it every time), with a 20 second limit, and costs no tokens. If it fails, the card says `card unavailable: <reason>` and the topics
show as usual. A repo without a card just shows its topics.

`cs` adds two sections of its own: **Due** (this project's notes due within 7 days) and **Closed
topics** (closed since your last look). The notion-dev README says what the other sections show
and where they come from.

- **Since your last look.** The card header says "since <date>". That date stays fixed while you
  read, so nothing disappears under you. Picking the project again after more than two hours away
  starts a new visit. **Mark seen** starts one now. The first visit looks back 7 days.
- **Talk it through** (or any other button the card offers) opens a new terminal in the project's
  main checkout running `claude "/notion-dev:status"`: a normal session that starts from the same
  card. Where Open is not supported, it shows the command to paste instead.

`cs card` prints the card of the project of the current folder; `cs card <project>` any known
project. It uses the same visit as the window.

## Notes and reminders

A note is a topic with no session: a reminder, a promise, a call to make.

```
cs add "send Dana the report" --due 2027-01-08
cs add "renew the certificate" --due 2027-02-01 --project BTC-Gateway
```

- With no `--project`, the note belongs to the project of the current folder (none outside a repo).
  `--project` takes the name of a project `cs` already lists.
- Before its due date it sits under **Waiting** with its date. On the day it moves to **Needs
  you**, marked due, and later overdue.
- It shows in that project's card under **Due** from 7 days before.
- Close it with **Done** or `cs done <n>`.

## Daily use

| Command | Effect |
|---|---|
| `cs ui` | Open the window |
| `cs` | List open topics here, in the same groups |
| `cs show 2` | Details of topic 2 and its manual command |
| `cs 2` | Resume topic 2 here, or bring it to the front if it is open |
| `/cs:done` | Inside a session: close its topic (`/done` works too, where Claude Code accepts the short name) |
| `cs done 2 5` | Close topics |
| `cs all` | List closed topics too |
| `cs reopen 2` | Reopen a topic (numbers from `cs all`) |
| `cs next 2 "call Dana first"` | Set the next step yourself. `cs next 2` clears it. |
| `cs add "check the invoice" --due 2027-01-11` | A note with no session; `--due` and `--project` are optional |
| `cs card` / `cs card <project>` | Print a project's card |
| `/cs:report <text>`, `cs report <text>` | Record something `cs` did wrong, in a session or a terminal |
| `cs issues` | Show what is recorded |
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
4. `/done` never reaches Claude: the hook closes the topic and blocks the prompt.

## What is not listed

- Background sessions (`claude --bg`) and headless runs (`claude -p`, Agent SDK). A notion-dev
  project's card shows its background epic runs under **In flight**.
- Subagents.
- A session with no prompt from you (for example, only `/config`).
- Cloud sessions and sessions on other machines.

## When something goes wrong

`cs` records its own failures in `~/.claude/cs/issues.md`: what failed, where, how often and in
which version. It never records prompt, reply or summary text, and it removes the paths,
addresses and ids it recognises from error messages, so read the file before
you pass it on. What raises no error, such as a wrong summary or an Open that did nothing, is only
known if you say so: `/cs:report <what went wrong>`. Nothing is sent anywhere. The maintainer reads the file with the feedback harvest of the pure-dev repository.

## Data and privacy

- Records are in `~/.claude/cs/` (`CS_HOME` overrides), outside the plugin, so uninstalling the
  plugin never deletes them. They hold prompt and reply text in plain text, like the Claude Code
  transcripts do.
- Each record keeps at most 16,000 characters of text since the last summary.
- Summaries send that text to Claude, under the account you are signed in with.
- The window's server accepts connections only from your own computer and needs a random key that
  changes at every start.
- A project card runs the program named in that repo's `.claude/notion-dev/card-provider.json`,
  from the repo's folder and never through a shell. The window runs it only for projects your
  records belong to. A `card-provider.json` that git tracks is refused: only one written on your
  machine can name a program.
- `cleanupPeriodDays` controls how long Claude Code keeps transcripts. A topic can only be resumed
  while its transcript exists. Do not lower this value.

## Update

`/plugin marketplace update pure-dev`, then `/plugin` → **Installed** → cs → **Update now** (or
`claude plugin update cs@pure-dev` in a shell). The next session moves the `cs` wrapper to the new
version by itself.

## Uninstall

```
cs uninstall
/plugin uninstall cs@pure-dev
```

`cs uninstall` removes the wrapper (and any hooks or `/done` left from a standalone install). It
keeps your records and `cleanupPeriodDays`. Delete `~/.claude/cs` to remove the records.

## Troubleshooting

| Problem | Check |
|---|---|
| Something failed or looks wrong | `cs issues`; add what you saw with `/cs:report`. |
| A session does not appear | `~/.claude/cs/errors.log`; `/hooks` inside Claude Code shows the cs hooks. Run `cs import`. |
| Open does nothing useful | Expand the topic and use "Open manually". |
| The window does not open | `cs ui` prints an address if it finds no Chrome or Edge. See `~/.claude/cs/errors.log`. |
| `cs` not found | Run `/cs:setup`. Check `~/.local/bin` is on `PATH`; open a new terminal. |
| `cs install` says to run `/cs:setup` | `cs` is a plugin now. Run `/cs:setup` inside Claude Code. |
| `warning: ... summary failed` | `claude` is signed in and online. The topic stays listed. |
| PowerShell blocks `cs.ps1` | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. |
| `/done` got a reply from Claude | The hook did not run: it needs Python 3.10+ as `python3`, `python` or `py -3`. Use `cs done <n>`. |
| `/hooks` lists the cs hooks twice | A standalone install's hooks are still in `~/.claude/settings.json`. Run `/cs:setup`. |
| `card unavailable: …` | The reason names it. In that repo, run `/notion-dev:init` again, or start a session there once (it rewrites the card's pointer). |
| No card for a notion-dev project | The repo needs `/notion-dev:init` from notion-dev 4.0.0 or later. |
| `warning: damaged record skipped` | Delete that file, then run `cs import`. |
| `cs ui` in WSL: `Exec format error: '…chrome.exe'` | WSL cannot start Windows programs. See [Windows programs do not start from WSL](#windows-programs-do-not-start-from-wsl). |

### Windows programs do not start from WSL

`cs ui` in WSL fails with:

```
OSError: [Errno 8] Exec format error: '/mnt/c/Program Files/Google/Chrome/Application/chrome.exe'
```

Since 1.0.1 it prints the window's address instead, with a line that names this section. **Open**
and **Talk it through** fail the same way ("No terminal opened").

WSL's interop, which starts Windows programs, is not registered. `systemd=true` in `/etc/wsl.conf`
is a known trigger. Check it in WSL:

```
cmd.exe /c ver
```

It must print the Windows version. If it fails with the same error, register interop:

```
sudo sh -c 'echo :WSLInterop:M::MZ::/init:PF > /proc/sys/fs/binfmt_misc/register'
```

That lasts until WSL restarts. To keep it after a restart:

```
echo ':WSLInterop:M::MZ::/init:PF' | sudo tee /etc/binfmt.d/WSLInterop.conf
```

If that does not help, run `wsl --shutdown` in Windows PowerShell, then open WSL again. **This stops
every WSL session**, and everything running in them.

Then run `cs ui` inside WSL again, from any terminal. The project can stay on the WSL file system.
`cs` never runs these commands itself.

## Limits

- A summary can miss an action. Scroll the session when it matters, or set the step with `cs next`.
- The session name and `cs import` read transcript files. Anthropic can change that format in any
  release. Then names or import stop working; the list and resume still work.
- Resuming a session whose worktree was deleted starts it from the main repository folder.
- One list per machine and per platform: WSL and Windows do not share one.

## Develop

From `plugins/cs`:

```
python -m unittest discover -s tests
```

The repository's `scripts/verify-cs.sh` runs the same suite. Design and plans: `docs/superpowers/`.
