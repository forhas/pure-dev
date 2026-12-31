# cs: open topics for Claude Code sessions

`cs` keeps one list of the things you have not finished in Claude Code, across all your projects:
what each topic is, who it waits on, what you do next, and one click to go back into the session.

```
cs ui
```

opens a window with one project at a time. It does not list sessions. It lists **matters**: a
matter is one outcome with everything that serves it, such as its sessions, notes, mails, ticket and
pull requests. For each one you see where it stands, whose move it is and the one next step.

`cs` finds out by itself which sessions belong together, which can be closed and which tickets are
out of step. It proposes, you approve. **Nothing is closed, sent or changed until you say so.**

`cs` alone prints your open sessions and notes in the terminal.

For a project set up with [notion-dev](../notion-dev/), the window also knows its tickets, epics,
pull requests, and its mail or Slack. Without it, `cs` sorts your sessions and notes only.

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

The left side lists the project's matters; the right side shows the one you select. Each section has its
own colour, and the same colour marks whose move it is on the right. Point at a button to read more
about it, where its text alone does not say enough. Light or dark follows your system.

| Key | Does |
|---|---|
| `J` / `K` | Next or previous entry |
| `/` | Search |
| `R` | Refresh |
| `N` | Add a note |
| `Esc` | Close what is open, or cancel |
| `?` | Show these keys |

| On the left | What it holds |
|---|---|
| **Overview** | One sentence on where the project stands, your moves, and what was done since your last look |
| **Your move** | Matters you can act on now |
| **Waiting for** a name | Matters that wait for that person |
| **Parked** | Matters put off on purpose |
| **Fixes to approve** | Sessions and notes to close, and tickets, epics, runs and knowledge that no longer match what happened |
| **Board** | Where each epic and the other work stand, then the tickets by what they need: start, decide, deliver. Accept, drop and mark them as delivered here |
| **Closed** | Sessions and notes you closed, with **Reopen** |

In a matter:

- **The next step** has one button: read a draft, open the session, open the pull request, start the
  ticket or finish a stopped run. **Edit** replaces the text, or whose move it is, with your own
  words. A review keeps them.
- **Read draft** shows an unsent mail as it is now. `cs` never sends mail.
- **Continue in this session** is the one to go on in. **Also open** stays as it is.
- **Sessions you can close** have nothing left to do. If one knows something that the session you
  continue in lacks, the button is **Copy and close**: it shows what it copies, and Claude gets those
  details with your next prompt there. Until then they are listed under that session.
- **Why?** lists the mails, tickets and sessions a statement rests on, with dates.
- Select a session's name for its details, its folder, **Edit next action**, **Change status**, **Move
  to another matter**, and **Open manually** with the command to paste.
- The dot pulses green while Claude works in the session, is solid green when it is open in a terminal,
  and hollow when it is not running.

**Closing** a session keeps its transcript. The message at the bottom has Undo for a few seconds.

**Fixes.** Untick what you disagree with, then **Apply**. Sessions and notes close at once. For the
rest one Claude session opens and applies them (`/notion-dev:align`). It checks each fix again first;
one that no longer fits comes back with the reason. **Not this** removes a proposal until its facts change.

**Start** on a ticket first says what it does. It opens a Claude Code session that builds the ticket,
opens a pull request, has it reviewed and merges it. A ticket that cannot start says why.

**Open** brings the session's terminal to the front. If the session is not running, it opens a new
terminal in the right folder and resumes it. It never starts a second copy of a running session.

**Talk it through** opens a session that goes through the project with you.

The window uses Chrome or Edge without tabs. A small server runs on your computer while the window is
open and stops about 15 seconds after you close it.

| Where you run `cs ui` | Window | Open |
|---|---|---|
| Windows | Chrome or Edge app window | Yes |
| WSL | The same, on the Windows desktop | Yes; an open session is found by its window title |
| Plain Linux | Default browser | No: use the manual command |

With Windows Terminal, Open brings its window to the front but cannot select the tab. From WSL it finds a
session only if its tab is the selected one.

## The review

A **review** is a Claude call (Sonnet, no tools) that sorts the project from the facts `cs` collected.
`cs` then checks what the answer proposes: a verdict or fix that points to no real fact is dropped, a
next step that does keeps its text but gets no button, a session that is working now is never offered
for closing, and an unsent draft alone never closes a session or changes a ticket. The describing
sentences are Claude's own and are not checked; the evidence under each matter shows what they rest
on.

- It runs when you open the project and something changed, at most every 30 minutes. **Refresh** runs it
  at once if something changed. If nothing did, nothing is sent.
- Between reviews the window still updates by itself; the top line says how many things changed since.
- If a review fails, the last one stays and a line says why.
- A very large project does not fit into one review. The oldest work is left out, and a line says what.
- On a project with 13 open sessions and notes it took 75 seconds: 15 to collect the facts and 60 for
  Claude. That was with less mail than a review reads now (notion-dev 4.2.1). Point at "Reviewed ..." at
  the top to see Claude's time and tokens for the last one.
- For each session whose details should move to another one, the review makes one more call that reads
  that session. Clicking **Copy and close** makes none.

A project is the main checkout of a session's folder, so a ticket worktree counts as its repo. The
selector at the top also has **All projects** and **No project**. "Since your last look" stays fixed
while you read; opening the project again after more than two hours away starts a new visit.

## The project card in the terminal

`cs card` prints a short summary of the current folder's project: what is in flight, each epic's next
ticket, what came in, and your notes due within 7 days. `cs card <project>` does it for any known
project. It asks Claude nothing. The notion-dev README says where each section comes from.

## Notes and reminders

A note is a topic with no session: a reminder, a promise, a call to make.

```
cs add "send Dana the report" --due 2027-01-08
cs add "renew the certificate" --due 2027-02-01 --project BTC-Gateway
```

- With no `--project`, the note belongs to the project of the current folder (none outside a repo).
  `--project` takes the name of a project `cs` already lists.
- In the terminal list it sits under **Waiting** until its date, then under **Needs you**, marked due,
  and later overdue.
- **Add note** on a matter's page puts the note in that matter, and reviews leave it there. A note from
  **Add note** at the top, or from `cs add`, goes where the next review thinks it fits. **Move to** beside a note
  puts it in another matter, for good.
- From 7 days before its date the matter shows the date, and on
  the day the matter becomes your move.
- Close it with **Done** in the window or `cs done <n>`.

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
2. When you run `cs`, or when the window opens, gets focus or reviews a project, it asks Haiku to update the status, next
   action and details of sessions that changed. Sessions where Claude still works are skipped. The call runs without your project context (about 1,000 input tokens plus the new
   turns, per changed session). It adds nothing to your sessions.
3. If that call fails or takes more than 45 seconds, the list still prints and the saved turns are used next time.
4. `/done` never reaches Claude: the hook closes the topic and blocks the prompt.

## What is not listed

- Background sessions (`claude --bg`) and headless runs (`claude -p`, Agent SDK). `cs card` shows a
  notion-dev project's background epic runs under **In flight**.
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
- **A review sends the project's facts to Claude, under the same account**: session summaries, notes,
  tickets, epic plans, pull requests, and the texts of the last 30 days from the project's mail or Slack
  source, **unsent drafts included**. A source without a `review` command sends the lines its `read`
  command prints. For a session whose details should move to another one, it also sends that session's
  transcript, at most the newest 60,000 characters. To keep a source out, remove it from the project's `.claude/notion-dev.config.json`.
- Mail and chat texts are not kept on disk (they pass through a temporary file that is deleted at
  once). `cs` keeps only the review's own sentences to disk, and for each
  message it cites the date, the names and the subject.
- The window's server accepts connections only from your own computer and needs a random key that
  changes at every start.
- The window and `cs card` run the programs named in that repo's `.claude/notion-dev/card-provider.json`,
  from the repo's folder and never through a shell. The window runs it only for projects your
  records belong to. A `card-provider.json` that git tracks is refused: only one written on your
  machine can name one.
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
| Open does nothing useful | Select the session's name and use "Open manually". |
| The window does not open | `cs ui` prints an address if it finds no Chrome or Edge. See `~/.claude/cs/errors.log`. |
| `cs` not found | Run `/cs:setup`. Check `~/.local/bin` is on `PATH`; open a new terminal. |
| `cs install` says to run `/cs:setup` | `cs` is a plugin now. Run `/cs:setup` inside Claude Code. |
| `warning: ... summary failed` | `claude` is signed in and online. The topic stays listed. |
| PowerShell blocks `cs.ps1` | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. |
| `/done` got a reply from Claude | The hook did not run: it needs Python 3.10+ as `python3`, `python` or `py -3`. Use `cs done <n>`. |
| `/hooks` lists the cs hooks twice | A standalone install's hooks are still in `~/.claude/settings.json`. Run `/cs:setup`. |
| `card unavailable: …`, or "Tickets, mail and runs could not be read" | The reason names it. In that repo, run `/notion-dev:init` again, or start a session there once (it rewrites the card's pointer). |
| "This project's notion-dev is too old" | The window needs notion-dev 4.2.0 or later. Update it, then start a session in that repo once. |
| "… does not say what was sent and what is still a draft" | The project's source has no `review` command. See [Sources](../notion-dev/README.md#sources). |
| A review put a session under the wrong matter | **Move to another matter** in the session's details. Reviews keep it there. |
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

`python -m tests.demo` serves the window with invented data. The repository's `scripts/verify-cs.sh` runs the same suite. Design and plans: `docs/superpowers/`.
