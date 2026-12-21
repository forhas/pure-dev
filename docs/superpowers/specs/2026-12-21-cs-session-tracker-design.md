# `cs`: open-topic tracker for Claude Code sessions (design)

Date: 2026-12-21. Status: approved by the owner, with the portability requirements below.

## Intent

The owner runs several Claude Code sessions in parallel on one Windows Server 2022 dev box, and
often shuts the machine down with topics unfinished. After a restart, they need to know which topics
are open, where each stands, what they must do next, and to get back into the right session.
Today they keep action items in a separate notepad and use `/resume`, which hid a worktree session.
The aim is to stop using the notepad. They run Claude Code **only as `claude` in a terminal** (no IDE
extension, desktop app or remote control) and do not move sessions they care about to the background.

The worst failure is **a missed open topic**. Detailed status matters less: once inside a session,
the owner can scroll the history.

## Goals

- One list of open topics across all projects on the box. It replaces the notepad.
- Each entry: topic, who it waits on, next step, last used.
- Resume a listed session with one short command, from any folder.
- A topic stays listed until the owner closes it.
- No manual step is needed for a session to appear.
- An item with no session can be added as a free note.

## Non-goals

- Session history search, transcript viewing, a GUI or web view.
- Tracking tickets or follow-ups (Carlos does that).
- Cloud sessions, and sharing one list between machines.
- Listing background (`--bg`), headless (`-p`/SDK) or subagent sessions.

## Anti-goals

- A topic disappears without the owner closing it.
- The tool adds context or instructions to the owner's sessions.
- A tool failure blocks or slows a session.

## Approaches

| Approach | Trade-off |
|---|---|
| Built-in features only (`/rename`, `Ctrl+W`, recap) | No code. No "open until closed" state, no next step. |
| **Small custom tool (chosen)** | Does exactly this. The owner maintains it; a hook change can break it. |
| Third-party session manager | No build. None verified to meet the goals; many parse the internal transcript format. |
| Extend Carlos | Reuses state sync. Ticket-oriented, and needs a Claude session to view. |

The owner chose the small custom tool, and chose that **only they close a topic** (not Claude).

## Design

A **topic is one session ID** (or one free note). `/clear` and `/branch` make a new session ID, so a new topic; the old
one stays listed until closed.

### Record (hooks, user scope)

`UserPromptSubmit` and `Stop` hooks write one JSON file per session under
`~/.claude/cs/sessions/<session-id>.json`: session ID, start folder, current folder, git branch,
the prompts and assistant replies (`last_assistant_message`) since the last summary (size-bounded,
oldest dropped first), timestamps, state (`open`/`done`), and the summary fields below. Keeping every
turn since the last summary stops an action item from being lost behind later questions. One file per session and atomic replace, so parallel sessions do not
collide. No tokens. Nothing depends on a hook at exit, because none is documented for shutdown.

A session is listed from its first prompt, so a shutdown during a long first turn does not hide it
(builder-check call). Hook errors are logged and
swallowed. A `done` topic reopens if the owner sends another prompt in it.

### List (`cs`, PowerShell)

`cs` prints open topics, newest first. For each entry that changed since its last summary, it calls
`claude -p` with Haiku to produce **topic**, **waiting on** (owner / a named person / nothing) and
**next step**. Input: the previous summary and the stored turns, so that an earlier action item
carries forward. Calls run in parallel. The call writes no session file and is ignored by the hooks. If it
fails, the list still prints, with the session name or first line of the last prompt.

The session's own name is used as the topic when the owner set one. Running sessions are marked
"open now" using `claude agents --json`.

### Commands

| Command | Effect |
|---|---|
| `cs` | List open topics |
| `cs <n>` | Change to the session's folder and run `claude --resume <id>` |
| `cs done <n>` | Close a topic |
| `/done` (inside a session) | Close the current topic |
| `cs next <n> "text"` | Set the next step by hand. It stays until cleared, and the list marks it as manual. |
| `cs add "text"` | Add a free note with no session, so nothing needs the notepad. Close it with `cs done <n>`. |
| `cs all` | Include closed topics (to reopen: `cs reopen <n>`) |
| `cs import` | One-time: add non-background sessions of the last 30 days as open |

`cs done` accepts several numbers, for quick triage after the import (import scope is a
builder-check call).

Numbers refer to the last printed list, so a background change cannot redirect a command.

### Resume and worktrees

If the recorded folder no longer exists (deleted worktree), `cs` says so and resumes from the
repository's main folder. This is untested; if Claude Code cannot resume it there, `cs` must report
that clearly and keep the topic listed.

## Constraints

- **Portable (owner, at approval):** works from PowerShell on Windows and from an Ubuntu terminal,
  for any project. The README holds all install and use instructions. Claude Code 2.1.353 and Node 26
  on Windows; Ubuntu versions to be checked. No other runtime dependencies.
- Use documented interfaces: hook input fields, `claude agents --json`, `--resume`.
- Only `cs import` may read transcript files (internal format). It must fail without harm.
- Cleanup retention is already 365 days (`cleanupPeriodDays`).
- The registry holds prompt and reply text in plaintext under the user profile, as transcripts do.
- The tool lives in its own private repository (`github.com/forhas/claude-sessions`), **not** in
  BTC-Gateway, whose `master` is published to the customer.

## Open question

Which Ubuntu environment the owner means (the WSL distribution on this box has no Claude Code
install), and whether it needs its own list or one list with Windows.

## To verify before relying on it (hypotheses)

1. Background and headless sessions can be told apart inside a hook. Candidates:
   `CLAUDE_CODE_SESSION_ATTENDED`, `CLAUDE_CODE_ENTRYPOINT`, `kind` from `claude agents --json`.
2. `claude -p` with no session persistence creates no transcript and no list entry.
3. `claude --resume <id>` works for a session whose worktree was deleted.
4. `UserPromptSubmit` does not fire for built-in commands such as `/resume` and `/config`.
5. `/done` can identify its own session (`CLAUDE_CODE_SESSION_ID`).

## Left to the builder

Language details, file layout, output formatting, lock handling, tests, the install script
(hooks in `~/.claude/settings.json`, `cs` on `PATH`, the `/done` command) and uninstall.
