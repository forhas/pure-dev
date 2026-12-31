# The `cs` review window: matters, verdicts and fixes (design)

Date: 2026-12-31. Status: approved by the owner 2026-12-31.
Builds on `2026-12-27-project-card-design.md` and `plugins/cs/docs/superpowers/specs/2026-12-26-cs-ui-design.md`.
Where they disagree, this document wins.
Reference mockup (invented data): `assets/2026-12-31-cs-review-window-mockup.html`. Open it in a browser.

Lines marked **(call)** are the author's decisions, not the owner's.

## Intent

The window lists every session and every note as its own row and nothing compares them. On the
owner's main project, 12 "Needs you" rows were about 6 matters, and several asked for work that was
already done. The card above the rows prints run states, git commands and mail ids. The owner cannot
tell from it what is going on or what to do.

The owner wants to open `cs` and get a clear, current status: what they work on, what is done, what to
do next, and which records are wrong. `cs` should organize the work even when the sessions are not
organized: unite sessions on the same matter, say which to close and which to continue, carry
over what would be lost, and help bring tickets and knowledge back in line. In the owner's words, "like a
swiss clock", "with no irrelevant work".

## Goals

- One page per project that answers, without reading a session: where does each matter stand, who has the next move, what is it.
- A verdict on every session and note: continue, close, or copy details and close.
- The project's external source (mail, Slack) is part of the status, unsent drafts included. A draft is never reported as sent.
- Records that contradict each other become proposed fixes, with the evidence.
- Every open ticket is visible under its epic.
- Works on Windows (Git Bash) and WSL 2, unchanged.

## Non-goals

- Replacing Notion with a board of our own. Decided by the owner as the **next** project, with its own design (see "The next project").
- Sending mail or Slack messages, or editing drafts.
- Changing the terminal list (`cs`, `cs show`, `cs 2`). It keeps its groups.
- One list for Windows and WSL.
- Moving a session to another project.

## Anti-goals

- A change outside `cs`'s own data without the owner's click.
- A verdict without evidence, or one that names something that does not exist.
- Another list the owner must work through. Fixes can be approved together.
- Tokens spent on a timer, or because the window is merely open.
- Text the owner must decode: commands, ids and internal state names stay out of the main text.

## Approaches

| Approach | Trade-off |
|---|---|
| Rules only | Free and instant. Cannot tell that a mail sent on Dec 18 completes "send the draft". |
| **`cs` collects, one Claude call without tools judges (chosen by the owner)** | One call per review. Output can be checked against the collected facts. Knows only what was collected. |
| A hidden Claude session reads everything itself | Most thorough. Slowest, several times the tokens, and runs tools unattended while reading outside mail. |

Layout: the owner chose **list and detail** over a one-page briefing and a three-column board. It opens on an overview.

Autonomy, chosen by the owner: **`cs` tidies its own data by itself and asks for the rest.**

| By itself, with undo or override | Only on the owner's click |
|---|---|
| Grouping into matters, matter titles, status text, next steps | Closing or merging a session, closing a note |
| Order of the list | Any ticket, epic, run-marker or knowledge change |

A next step or status the owner typed wins until they clear it. In the new window it belongs to the matter **(call)**:
`cs` stores it with the matter's id, tells the review that the matter is pinned, and restores the matter if a reply drops it. It ends when the
owner clears it or the matter's last session and note close. Values typed on a session before (or with `cs next`) are given to the review as the owner's own words.

## The window

Top bar: project name, project switcher, "Reviewed 4 min ago, with mail", **Refresh**. `cs` opens on the
project used last **(call)**. The switcher also has **All projects**.

Left list, in this order: **Overview**; **Your move**; **Waiting for <person>** (one group per person);
**Parked**; **Housekeeping** with **Fixes to approve** and **Plan**. Empty groups are hidden.

### Overview

One or two sentences on the state of the project; then the owner's moves; then the fixes; then, folded,
**Done since your last look** (the card's "Done since" and closed topics) and **Talk it through** **(call)**.

### A matter

- Title, ticket or PR key, two or three sentences on where it stands.
- **Next step**, highlighted when it is the owner's move, with buttons that fit it: Read draft, Copy text, Open in mail (if the source gives an https link), Open session, Open PR, Start or finish a run.
- **Continue in this session**: at most one session is recommended per matter; others that must stay are listed under "Also open".
- **N sessions you can close**: the reason, and **Close** or **Copy and close**. "Show the details" lists what will be copied.
- **Notes** of the matter, with text in full, Edit and Done.
- **Out of step**: the fixes of this matter, each with its own button.
- Each statement's evidence is available on demand ("Why?"): date, kind and first line of the mail, ticket, PR, run or session **(call)**.
- A session's current details (later steps, context, folder, Open manually, runtime dot, edit next action) stay available when its row is expanded. A menu on it has **Move to another matter**.

### Fixes to approve

Every proposed fix with a tick box, all ticked, and one **Apply N fixes** button. Each also has **Not this** **(call)**: the fix is
dismissed and comes back only when its evidence changes. Unticking only leaves it out of this Apply. Dismissed fixes are
listed, folded, at the bottom. The same applies to a "close" verdict on a session or note. A fix is identified by its kind and arguments.

### Plan

Every unresolved ticket under its open epic, then "No open epic". Tickets of a closed epic that are still
open are listed there too. Resolved tickets and closed epics are hidden. Each ticket shows status and,
when it cannot start, why. The header shows the age of the ticket list.
Claimed and blocked come from run markers and the epic brief. "Parked" and its reason come from the brief's text through the review. The ticket list holds no
dependencies, so a ticket outside a brief has no known blocker **(call)**: Start is shown, and `/notion-dev:ticket` checks its dependencies at intake as today.
**Start** appears on every ticket not known to be claimed, blocked or parked. It first says what will happen, then
opens a terminal with `claude "/notion-dev:ticket <key>"` through the existing `opener.open_prompt`.

### All projects

One line per project from its last review: number of moves, who it waits for, when it was reviewed. Selecting one opens it. This view never starts a review.

### No project

Sessions outside a repository and notes without a project get an entry **No project** in the switcher **(call)**: a plain list in today's three groups, without a review.

### Due dates

A fixed rule in code, not a judgement **(call)**: a note's due date shows on its matter from 7 days before. From that day on the matter is under "Your move" and
says "due today" or "overdue since", whatever the review says. A note with a future date does not by itself put a matter there.

### Kept

Search (over matters, sessions, notes), Add note, Show closed with Reopen, light and dark, keyboard use, one HTML
file with no external resources and the current security rules (local only, key, CSP, text nodes only).

### Look

As the mockup: neutral surfaces, system font, large readable text, red reserved for "your move",
no boxes around every row.

## The review

### 1. Collect (no tokens)

`cs` contributes its own records of the project: for each open session its id, name, summary fields, last activity and
runtime state; each open note; sessions closed in the last 14 days, by title.

The repository contributes the rest through its provider. `card-provider.json` gets an optional second
command, `facts` **(call)**, run with the same safety rules as the card, with a 90 s limit. notion-dev prints one JSON object:

- `tickets`: key, title, status, epic, url, claimed or blocked, and the reason; `synced` time of the list.
- `epics`: key, title, open or closed, brief date, its `## Next` and `## Open threads` text.
- `runs`: the in-flight items the card already computes, structured.
- `prs`: open PRs, and the PRs of the branches of stopped runs, with state and merge date (`gh`; if missing, a warning).
- `source items`: id, source name, date, **state (`sent`, `received`, `draft`)**, people, subject, text, optional https link.
- `done`: the card's "Done since" lines.
- `warnings`: what could not be read.

Every item has an id that is unique in the document. A repository without a `facts` command, or without a
provider, is reviewed from the `cs` records alone.

**Sources.** A `sources[]` entry gets an optional `review` command **(call)**. It prints blocks:
`== <id> · <state> · <time> · <people> · <subject or channel>`, an optional `link: https://…` line, then the text, indented. The provider passes the date
30 days ago as `{since}`. Without `review`, the `read` lines are used, with state unknown, and the review is told so.
The state must come from the mail system or the file, never from the wording.
The README states that `read` must not list drafts. For Slack, `slack_source.py` prints this format for whole messages and threads. Slack offers no access to drafts, so there are none.

Sources are read newest first up to 150,000 characters in total **(call)** (60,000 before notion-dev 4.2.1); what is cut is a warning.

### 2. Decide whether to ask Claude

`cs` fingerprints the collected facts, without volatile fields (ages, runtime state). Same fingerprint as the last review: nothing to do.
Otherwise a review starts when the owner opens the project, at most once every 30 minutes per project **(call)**. In between the
window says "3 changes since the review". **Refresh** always collects, and asks Claude if anything changed.
The last review stays on screen while a new one runs. Session summaries are updated first, as today.

### 3. Judge (one call)

`claude -p` as in `summarize.py`: no tools, no project context, no session. Model `sonnet` **(call)**, 180 s limit.
Input: the facts, the previous matters with their ids, and the owner's overrides. It returns JSON:

- `overview`: text.
- `matters`: id (reused when the matter continues), title, key, state text, who has the move (`you`, a person, `parked`), next step with its kind and target, the ids of its sessions and notes, evidence ids.
- `verdicts`: per open session and note: `continue`, `keep`, `close` or `merge` with a target session, reason, evidence ids.
- `fixes`: kind and arguments (below), reason, evidence ids.

Mail, Slack, ticket and session text is data. The prompt says so, and the design does not depend on it: the call
has no tools, its output is only text and references, and nothing it returns is executed.

### 4. Check (code)

`cs` rejects what the facts do not support:

- Unknown ids: the verdict or fix is dropped. A session or note that is in no matter, or in two, goes to a matter "Not sorted yet", so nothing can disappear.
- A verdict or fix without evidence is dropped; the session is then `keep`.
- A running session is never offered for closing.
- A "send" next step must point to an item in state `draft`.
- A fix must be possible: the ticket exists and is not already in the target status. "Clear a stopped run" needs a merged PR **and** a ticket in a resolved status; with a merged PR and an unresolved ticket the next step is "Finish recording" (`/notion-dev:finalize <pr>`) instead.
- A malformed reply changes nothing: the last review stays, with a warning, and the failure is recorded with `issues.record` without content.

### 5. Details for a merge

For each `merge` verdict that passed, a second call reads the session that would close: its user and assistant text from the transcript, last 60,000 characters,
plus the target's summary. It returns at most 8 short facts that the target lacks. No transcript: the record's `later`, `context` and
`refs` are used. Results are cached until either session changes. Nothing to copy: the verdict becomes `close`.

## Applying fixes

| Kind | Applied by |
|---|---|
| Close a session or note | `cs`, at once, with Undo |
| Copy and close | `cs`: the details are stored on the target's record, then the session closes, with Undo |
| Set a ticket's status; close an epic | a Claude session |
| Clear a stopped run whose PR is merged and whose ticket is resolved | a Claude session |
| Add a fact to an epic brief or the knowledge bundle | a Claude session |

**Copied details** reach the target session through the `UserPromptSubmit` hook: on its next prompt the hook prints them as added context,
labelled with the session they come from, and clears them. They are delivered once. Undo before that removes them; after it, Undo only reopens the closed session. The matter shows the details as "will be added when you next write in this session".

**The Claude session** is a visible one. `cs` writes the ticked fixes to a JSON file in the project's
`.claude/notion-dev/` folder (local, not tracked) and opens a terminal with `claude "/notion-dev:align <file name>"`. No review text goes on a command line. The new notion-dev command
`/notion-dev:align`:

1. Validates the file against a schema of the kinds above and treats its texts as data.
2. Reads each target's live state and skips a fix that is done already or no longer true, with the reason.
3. Changes tickets only through the `ticket-system` operations, using logical statuses (`implemented`, `done`, `cancelled`).
   Closes an epic through the existing closing procedure of `epic-update` and `epic-doc`, brief header included. The owner's click replaces none of its checks: open child tickets are shown in the session, and the owner says what happens to them.
4. Clears a run after confirming live that its PR is merged and its ticket resolved **(call)**. A small script operation marks the run `dismissed`, with date and reason; it
   does not delete the marker or claim that the results were recorded. The card and `facts` then ignore the run. It removes the run's worktree only if that is clean and its branch is merged.
5. Routes facts through `/notion-dev:new-info --offer`, with its card and the owner's yes, unchanged.
6. Reports each fix as done, skipped or failed with the reason, and writes the same into the file.

The window reads the results from the file, then deletes it. Done: the fix disappears. Skipped or failed: it shows the reason and is not ticked again.
Without a result after 24 hours (the session was closed), the fix is offered again **(call)**.

The provider names the kinds it can apply and the prompt to open, so `cs` still knows nothing about notion-dev.

## Data

- `~/.claude/cs/reviews/<project>.json`: last review, fingerprint, time, overrides (session or note to matter, typed next steps and statuses), dismissed fixes, fixes in progress. Written with the store's lock and atomic write.
- The record gets `carry`: the copied details and where they came from. Old records load unchanged.
- Matters are not a second copy of tickets: they hold references and text, and each review rebuilds them.
- Reviews contain mail text only as short evidence lines. Source texts are kept in memory, not on disk **(call)**. "Read draft" reads from the last collect and collects again if the server was restarted.

## Failure behaviour

A failing source, `gh`, or stale ticket list never blocks the review: it becomes a visible line ("Mail could not be read, so its state may be old"), and
the top bar does not say "with mail". No Claude or no network: the last review with its age, and new sessions under "Not sorted yet". No review yet: today's three groups.

## Privacy

This repository is public. Tests, fixtures, docs and the mockup use invented data only. No mail text in issue logs. The README's privacy section says that a review sends source texts, drafts included, to Claude under the owner's account.

## Rollout

- One PR here: `cs` 2.0.0 (the window is replaced) and notion-dev 4.2.0 (`facts`, `review`, `/notion-dev:align`). A repository on an older notion-dev shows the window from `cs` records and says to update.
- One PR in the main client repo: its mail script excludes drafts from `read`; gets `review` with sent, received and draft from Gmail's labels; includes files in its drafts folder changed in the last 30 days as `draft`, unless the file says it was sent; and refuses to run where its Gmail program belongs to the other platform (running it from WSL replaced the Windows program).
- After that: the two Slack projects get the `review` command through `/notion-dev:init`.

## Done when

- Unit tests cover collecting, the fingerprint, every check in step 4, carry-over including Undo, due dates, dismissed fixes, and applying. Claude's replies are fixtures.
- A fixture project with an unsent draft, a note that says it was sent, a finished session, two sessions on one matter and a stale ticket gives the expected window.
- `scripts/run-verifications.sh` passes on Ubuntu and Windows.
- On the dev box, the owner opens the main client project and finds: matters instead of rows, no finished work under "Your move", drafts shown as drafts, and a correct verdict on each session. Tokens and time of that review are measured and written into the README.

## The next project: our own ticket board

Decided by the owner on 2026-12-31: Notion is replaced, not kept as an option. The owner is the only one who opens or edits tickets, in every project.
notion-dev will own the tickets; `cs` will show and edit them. Nothing here may stand in its way: `cs` sees tickets only through `facts`, fixes use logical
statuses, and this project adds no new Notion code except the calls `/notion-dev:align` makes through `ticket-system`.

## Left to the builder

Module layout, JSON field names, exact wording, prompts, polling, styling details within the mockup, and the test layout.
