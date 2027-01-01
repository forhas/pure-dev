# cs: what is open in each project, and what comes next

`cs` is a window for your work with Claude Code, one project at a time. It shows the project's **Board**, with every ticket and
what it needs, and your sessions, notes, mails and pull requests sorted by whose move it is.

| You want to | Run |
|---|---|
| open the window | `cs ui` |
| list your open sessions and notes in the terminal | `cs` |
| write down a promise or a reminder | `cs add "send Dana the report" --due 2027-01-08` |
| close the session you are in | `/cs:done` |

`cs` finds out by itself which sessions belong together, which can be closed and what is out of step. It proposes, you
approve. **Nothing is closed, sent or changed until you say so.**

The Board, mail and pull requests come from [notion-dev](../notion-dev/), in a project set up with it. Without it, `cs` sorts your
sessions and notes only.

## Requirements

- Claude Code (`claude` on `PATH`), signed in. Developed with 2.1.353.
- Python 3.10 or later (`python` on Windows, `python3` on Ubuntu). `py -3` works too.
- For the Board: notion-dev 5.0.0 or later, and a project set up with `/notion-dev:setup`. In a project that stays on notion-dev 4 the
  window works without the Board, and a quiet line on the Overview says so. A change of a ticket's status is no longer proposed there.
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

The left side lists what the project has; the right side shows what you select. The same colour marks whose move it is on
both. Point at a button to read more about it. Light or dark follows your system.

| On the left | What it holds |
|---|---|
| **Overview** | Where the project stands in one sentence, your moves, what waits for you on the Board, and what was done since your last look |
| **Board** | Every ticket, by what it needs, and the work without an open ticket |
| **Needs you** | Matters you can act on now |
| **Waiting for someone else** | Matters that wait for a person, with the name |
| **Nothing left to do** | Matters that are finished or put off on purpose |
| **Housekeeping** | **Fixes** to approve, and **Closed** sessions and notes, with **Reopen** |

| Key | Does |
|---|---|
| `J` / `K` | Next or previous entry |
| `/` | Search |
| `R` | Refresh |
| `N` | Add a note |
| `T` | New ticket |
| `Ctrl` `Enter` | Save a text |
| `Esc` | Close what is open, cancel, or go back to the Board |
| `?` | Show these keys |

### The Board

From the top, and only what is not empty:

| Part | What it shows and what you do there |
|---|---|
| **Where we stand** | Each epic: its goal, how much is done, what runs and what is in the way. Select an epic to see it whole, and to close it |
| **Other work** | Work without an open ticket, with its state and next step. It is followed until it is finished, also after its ticket closed; no ticket is needed |
| **Start next** | Tickets that can start, best first, each with the reason. **Start** |
| **In progress** | The session and the pull request. **Open session**, or **Finish it**. A session that `cs` does not list, such as a background one, shows with its last sign of life. A run that stopped says why, and **Go on** takes it up again |
| **To decide** | **Accept**, **Into an epic…** or **Drop** |
| **Merged, not delivered** | Tick what a release contains, then **Mark delivered…**. Only in projects that deliver |
| **Blocked and on hold**, **Needs detail**, **Done** | What each waits for, or which questions are open |

**Start next** is worked out without Claude: pinned tickets first, then those that others wait for, then the epic that is nearest to its end,
then the epic's own order.

- **Find a ticket** and the epic filter work on all parts.
- A change is made at once and read back from GitHub, one after the other. **Undo** is on the ticket's row.
- While the window is visible, the list is read again about once a minute, and with it which runs stopped or still go on. Hidden, it is not.
  That costs no tokens and reads no mail.
- A line at the top speaks up when more than three epics are active, when nothing happened on a ticket in progress for 3 days, or when an epic
  can be closed, with the button for it.

**Without a connection** the Board shows the last list and how old it is. The buttons that change a ticket are off and say why.

### The page of a ticket

Select a ticket or an epic. You see its stage and next step with the button for it, its text, its details, its sessions and pull requests, and its
history. `Esc` goes back to the Board.

- **Edit** changes title and text of an open ticket. If somebody changed it in the meantime, nothing is overwritten: you see both, and your
  words stay in the form.
- **Details** has one line for each of these, and you change each by itself: type, epic, what it waits for, on hold with the reason, its
  order (**Pin** puts it first in Start next) and its stage.
- **Add detail**, on a ticket with open questions, opens a session that goes through them with you. **Work on it with Claude** does the
  same for any other open text.
- An epic shows its goal, its "Done when" list and its tickets in order; move them up or down. **Mark as met** is for a condition outside the
  tickets. **Close epic** lists the tickets that are still open and asks what happens to them.
  **Undo** opens it again and puts each of them back in its place, and names any that somebody changed since.
- When a run through all tickets of an epic (`/notion-dev:work <epic> --all`) stopped, the epic says why, with **Go on**.
- **Open on GitHub** opens the issue.

**New ticket** (`T`) takes a title and, if you like, a text and a type. It goes to To decide, without Claude, and nothing starts until you accept it.
**Write it with Claude** opens a session instead that asks what is missing and shows you a draft.

### A matter

Work that is not a ticket is shown as a **matter**: one outcome with the sessions, notes, mails and pull requests that serve it.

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

**Fixes.** Untick what you disagree with, then **Apply**. Sessions, notes, tickets and epics are changed at once, after a
check that the fix still fits. For a stopped run or a fact for the project's knowledge a Claude session opens
(`/notion-dev:align`), which checks again first. **Not this** removes a proposal until its facts change. The message after Apply
has **Undo** for what was changed at once. Changes of tickets and epics also stand under the fixes for a day with their own Undo, as long
as nobody changed the ticket since.

**Start** on a ticket first says what it does. It opens a Claude Code session with `/notion-dev:work`, which builds the
ticket, opens a pull request, has it reviewed and merges it. A ticket that cannot start says why.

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
- **No review starts by itself while the tickets, the epics, the runs or the pull requests could not be read.** It would sort the
  project without them. A line says so, and the button at the top still runs one.
- A very large project does not fit into one review. The oldest work is left out, and a line says what.
- On a project with 13 open sessions and notes it took 75 seconds: 15 to collect the facts and 60 for
  Claude. That was with less mail and without ticket texts. Point at "Reviewed ..." at
  the top to see Claude's time and tokens for the last one.
- For each session whose details should move to another one, the review makes one more call that reads
  that session. Clicking **Copy and close** makes none.

A project is the main checkout of a session's folder, so a ticket worktree counts as its repo. The
selector at the top also has **All projects** and **No project**. "Since your last look" stays fixed
while you read; opening the project again after more than two hours away starts a new visit.

## The project card in the terminal

`cs card` prints a short summary of the current folder's project: what is in flight, what can start
next, what came in, and your notes due within 7 days. `cs card <project>` does it for any known
project. It asks Claude nothing. The notion-dev README says where each section comes from.

## Notes and reminders

A note is a topic with no session: a reminder, a promise, a call to make.

```
cs add "send Dana the report" --due 2027-01-08
cs add "renew the certificate" --due 2027-02-01 --project shop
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
- **A review sends the project's facts to Claude, under the same account**: session summaries, notes and
  the titles of topics you closed in the last 14 days; tickets with the reason why one is on hold and **the first 1,000 characters of the text of each
  open, accepted one** (less of each when there are more than 50); the goals and open threads of epics, unfinished runs, pull requests, and the
  subjects of commits merged since your last look; and the texts of the last 30 days from the project's mail or Slack
  source, **unsent drafts included**. A source without a `review` command sends the lines its `read`
  command prints. For a session whose details should move to another one, it also sends that session's
  transcript, at most the newest 60,000 characters. To keep a source out, remove it from the project's `.claude/notion-dev.config.json`.
- The tickets are issues of the project's GitHub repository: everybody who can read it can read them. The window changes them
  through notion-dev and your `gh` login. Its last list is in the project's `.claude/notion-dev/tickets.json`, which git ignores.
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
| `card unavailable: …`, or "Tickets, mail and runs could not be read" | The reason names it. In that repo, run `/notion-dev:setup` again, or start a session there once (it rewrites the card's pointer). |
| No Board, and the Overview says that the tickets show once notion-dev 5 is set up | The project is on notion-dev 4. Nothing is wrong. For the Board, update notion-dev and run `/notion-dev:setup` there. |
| "This project's notion-dev is too old" | It is older than 4.2, and the window cannot read its tickets, mail and runs. Update it, then start a session in that repo once. |
| "… does not say what was sent and what is still a draft" | The project's source has no `review` command. See [Sources](../notion-dev/README.md#sources). |
| A review put a session under the wrong matter | **Move to another matter** in the session's details. Reviews keep it there. |
| `warning: damaged record skipped` | Delete that file, then run `cs import`. |
| `cs ui` in WSL: `Exec format error: '…chrome.exe'` | WSL cannot start Windows programs. See [Windows programs do not start from WSL](docs/wsl-interop.md). |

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
