# cs changelog

Newest first.

## 3.0.0

**What breaks:** the **Plan** is gone; the Board takes its place, and it needs notion-dev 5.0.0, whose tickets are GitHub issues. In a project
that stays on notion-dev 4 the window works without it. A quiet line on the Overview says so. A ticket's status is no longer proposed as a fix there.

- **The Board.** Every ticket by what it needs: start next, in progress, to decide, merged but not delivered, blocked, needs detail, done. Above it
  each epic with its progress. Accept, drop, start, close an epic or mark a release as delivered right there. All but
  starting and delivering can be undone.
- **Other work.** What you do without an open ticket stands on the Board too, with its state and next step, until it is finished.
- **The Board keeps up by itself**: while the window is visible it reads the tickets about once a minute, without mail and without tokens.
- **The page of a ticket**: read and change its text, type, epic, order and what it waits for. A newer text on GitHub is never overwritten, and yours is not lost.
- **New ticket** (`T`) writes one down without Claude. It waits under To decide.
- **Fixes of tickets and epics are made at once**, without a session, and can be undone for a day. Only stopped runs and facts for the knowledge still open one.
- **Without a connection** the last list stays, with its age, and the buttons that would change a ticket say why they are off.
- **No review starts by itself while the tickets, epics, runs or pull requests could not be read.** You can still start one.
- **A review also sends the first 1,000 characters of each open, accepted ticket to Claude** (README, Data and privacy).

## 2.2.0

- **Notes per matter.** **Add note** on a matter's page puts the note there, and reviews leave it there.
- **Move to** beside a note puts it in another matter, as sessions already could.
- A session that starts and is moved while a review runs keeps its new place when the review ends.

## 2.1.0

- **A clearer window.** Each section on the left is a box with its own colour and icon, matters are counted,
  entries are divided by lines, and titles stand out from the text. Your next step is the strongest thing on a page,
  and sessions, notes and drafts have their own panels.
- **Tooltips** say what a button does where its text is not enough, on hover and on keyboard focus.
- **Keys**: `J`/`K`, `/`, `R`, `N` and `?` for the list of them. A bar shows while a review runs.
- **A review keeps its time and tokens.** Point at "Reviewed ..." at the top to see them. The README said
  that a review takes half a minute; a measured one took 75 seconds.

## 2.0.0

- **The window shows matters instead of a list of sessions.** A matter holds everything that serves one
  outcome, with its state, whose move it is and one next step. An overview opens first; the plan shows
  every open ticket under its epic.
- **A review sorts the project**: which session to continue in, which can close, and what a closing
  session must hand over. It runs only when something changed. `cs` drops every
  proposal that points to no real fact. In a notion-dev project it reads the project's mail or Slack,
  unsent drafts included, and **sends those texts to Claude under your account** (README, Data and privacy).
- **Copy and close** gives the details of a closing session to the one you continue in, with your next
  prompt there.
- **Fixes to approve**: tickets, epics, stopped runs and knowledge that no longer match what happened. One
  session applies what you ticked.
- **Start** a ticket, **finish** a stopped run and **read a draft** from the window. Start and Finish ask
  first, and closing can be undone.
- Notes can be edited, and a session's title or next step stays yours across reviews.
- **Removed**: the project card in the window and its **Mark seen** button. `cs card` still prints it.

The window needs notion-dev 4.2.0 for tickets, mail and runs. With an older one it says so and sorts
sessions and notes only.

## 1.1.0

- **`cs` records its own failures** in `~/.claude/cs/issues.md`, one section per signature: hook,
  command and window crashes, failed summaries, cards and Opens, and script errors in the window.
  Before, most of them were shown once or dropped. No prompt, reply or summary text is recorded;
  the paths, addresses and ids it recognises are removed. pure-dev's feedback harvest reads the file.
- **`/cs:report <text>`** and **`cs report <text>`** record what no error shows (a wrong summary,
  an Open that did nothing). **`cs issues`** prints what is recorded.
- An unexpected error on a window click now shows a message instead of dropping the connection.

## 1.0.1

- **`cs ui` no longer crashes when the browser cannot start.** On WSL without interop, Chrome
  exists under `/mnt/c` but starting it fails with `OSError: [Errno 8] Exec format error`, and
  `cs ui` ended in a traceback. Now a browser that fails to start is skipped, the next one is
  tried, and with none left `cs ui` prints the window's address. On WSL it adds one line saying
  interop may be off.
- **README: "Windows programs do not start from WSL"** under Troubleshooting: the check
  (`cmd.exe /c ver`), the `binfmt_misc` registration, how to keep it after a restart, and
  `wsl --shutdown` as the fallback. `cs` documents these commands and never runs them.

## 1.0.0

`cs` moved into the pure-dev marketplace as a plugin. It was a standalone repository
(forhas/claude-sessions), installed from a clone with `cs.py install`; its history came along.

**Moving from the standalone install.** `/plugin install cs@pure-dev`, `/reload-plugins`, then
`/cs:setup`. Setup removes the old hooks from `~/.claude/settings.json` and the old
`~/.claude/commands/done.md`, so nothing is recorded twice, points the `cs` wrapper at the plugin
and keeps every record in `~/.claude/cs/`. Restart open sessions; the old clone can then go.

- **Plugin hooks.** `UserPromptSubmit` and `Stop` record each session from `hooks/hooks.json`, no
  longer from `~/.claude/settings.json`. They run through `hooks/cs-hook.sh`, which picks the first
  of `python3`, `python` and `py -3` that is really Python 3.10 or later; with none, a hook exits 0
  and never blocks a session. A `SessionStart` step points the `cs` wrapper at the current plugin
  root after an update moves it.
- **`/cs:setup`**, once per machine and safe to repeat: writes the wrapper (`~/.local/bin/cs`, plus
  `cs.ps1` and `cs.cmd` on Windows), sets `cleanupPeriodDays: 365` only if unset (backup first),
  removes a standalone install's hooks and `/done` (only an exact copy of the file `cs` wrote), and
  imports the last 30 days of sessions once per machine, skipped after a standalone install. It
  prints one line per change.
- **`/cs:done`** is a plugin command. The hook still closes the topic on `/done` or `/cs:done`
  (with or without arguments) before Claude sees the prompt.
- **Project selector** in the window: All projects, or one. A project is the main checkout of a
  topic's folder.
- **Project card.** A repo that publishes `.claude/notion-dev/card-provider.json` (notion-dev 4.0.0
  does) gets a card above its topics. `cs` runs the named program without a shell, at most once a
  minute, with a 20 s limit, renders its card JSON v1 and knows nothing else about it. A failure
  shows `card unavailable: <reason>`. `cs` adds **Due** and **Closed topics** from its own records.
- A `card-provider.json` tracked by git is not run. One that names a script which is gone says to
  start a session in the project, which republishes it. `--project` and `cs card` also take a
  folder, so a project `cs` has no record of works. `cs uninstall` deletes only wrappers `cs` wrote.
- **Talk it through**, and any other card action, opens a new terminal in the project's main
  checkout running `claude "<prompt>"`, or shows the command where Open is unsupported. Only
  prompts of plain characters are accepted, so nothing can reach `cmd.exe` as a metacharacter or
  become an option.
- **Visits.** "Since your last look" stays fixed while you read; a new visit starts after two hours
  away or on **Mark seen**. The first visit looks back 7 days. Kept in `~/.claude/cs/projects.json`.
- **Dated notes.** `cs add "<text>" [--due YYYY-MM-DD] [--project <name>]`, and the same two fields
  in the window's Add note. A note sits under **Waiting** until its date, then under **Needs you**,
  marked due or overdue.
- **`cs card [<project>]`** prints the card in the terminal.
- `cs install` now only says to run `/cs:setup`. `cs uninstall` removes the wrapper and anything
  a standalone install left in the settings; records stay.
