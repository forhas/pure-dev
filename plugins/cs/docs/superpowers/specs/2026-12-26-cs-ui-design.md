# `cs ui`: a window for open topics (design)

Date: 2026-12-26. Status: approved by the owner. Builds on
`2026-12-21-cs-session-tracker-design.md`.

## Intent

The terminal list gives every topic the same visual weight and long paragraphs. The owner wants to
regain context within seconds and decide what to work on: what needs them, what runs, what waits for
whom, what can be closed, what they did last, and the next action of each topic.

**Anti-goals:** text the owner must stop and parse; a second copy of a live session; a topic closed by
anything but the owner; tokens spent only because the window is open.

## Approaches

| Approach | Trade-off |
|---|---|
| **`cs ui`: local page in a browser app window (chosen by the owner)** | No extra install, works from WSL. A small local server runs while the window is open. |
| Desktop program | Native, but must be built, installed and updated on each machine. |
| Generated markdown or HTML file | Simplest, but no actions; markdown also needs a viewer. |

## The window (layout A, chosen by the owner)

- Top: the topic last worked on, with its next action. It skips a session where Claude works now.
- Groups in order: **Needs you**, **Waiting for someone else** (with the name), **Nothing left to do**
  (with "Mark all done"). Newest first in each group.
- Row: title, project and worktree, last activity, one short next action, **Open**.
- Dot = runtime state: pulsing green (Claude is working), solid green (open in a terminal), hollow (not
  running). Text label on hover and for screen readers. It is separate from the group.
- Select a row to expand it: later actions, context, commands and files, folder, and the actions Done,
  Edit next action, Change status.
- Search, Add note, Show closed (with Reopen). Done has Undo. Light and dark follow the system.
- Works by keyboard.

## Open

| Situation | Result |
|---|---|
| Session is running | Its terminal comes to the front |
| Not running | A new terminal opens in the session's folder and resumes it |
| Running, but the terminal is not found | A message. Never a second copy. |

- **Open manually (owner's request):** each expanded topic has a folded section with the complete command
  (change folder and resume) for the terminal it belongs to, and a Copy button. It works when Open fails.
- **Windows:** process ID from `claude agents --json`, then its console window. Tested 2026-12-26: from
  a detached process, from a click in a Chrome and an Edge app window, and with a minimized terminal.
- **WSL:** the window is found by its title (Claude Code sets it to the session name). A new terminal is
  started through `wsl.exe`. Not tested; needs a check on the owner's Ubuntu machine.
- **Plain Linux:** the page opens in the default browser. Open shows the command to copy.

## Data

Haiku returns separate parts instead of one paragraph:

| Field | Content |
|---|---|
| `status` | `you`, `other`, `none` |
| `person` | Who it waits for, if `other` |
| `action` | Next action, at most 12 words |
| `later` | Further actions, one short line each |
| `context` | One or two sentences |
| `refs` | Commands, files, ticket IDs |

- If the owner can do anything now, the status is `you`, also when a reply is pending. (Today two topics
  that wait for Talles also contain the owner's actions.)
- A next action or status set by the owner wins until they clear it.
- Existing records are converted once from their saved summary: one small call per topic.
- Haiku runs only for topics with new turns, when the window opens or gets focus, and not while Claude
  still works in that session. Old text stays visible until the new text arrives.
- The runtime state refreshes every few seconds with `claude agents --json` and uses no tokens.
- The terminal list uses the same groups and short texts.

## Server

- `cs ui` starts it in the background and returns the prompt. A second `cs ui` uses the running one.
- It listens on `127.0.0.1` only, on a free port. Every request needs a random key, and the `Host` header
  is checked. Requests name a topic ID and an action, never a command to run.
- The page holds one connection open. The server stops about 15 seconds after the last window closes.
- Python standard library; the page is one HTML file with no external resources.

## Not included

- Marking a topic "possibly outdated" because another session finished its work. Useful, but it needs an
  extra comparison of all topics; decide after using the window.
- One list for Windows and WSL together. Each keeps its own.
- Start with Windows, tray icon, notifications.

## Left to the builder

Module layout, polling intervals, exact wording and styling (the mockup is the reference), tests.
