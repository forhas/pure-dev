# One window for projects: tickets on GitHub, the Board, and four commands (design)

Date: 2026-12-31. Status: approved by the owner 2026-12-31.
Builds on `2026-12-31-cs-review-window-design.md` and `2026-12-27-project-card-design.md`. Where they disagree, this document wins.
Reference mockup (invented data): `assets/2026-12-31-ticket-board-mockup.html`. Open it in a browser. Where it and this text differ, the text wins.

Lines marked **(call)** are the author's decisions, not the owner's.

## Intent

The owner manages projects in three places: tickets in Notion, sessions and matters in the `cs` window, and work in
terminals. Notion costs integration work, tokens and failures (missing at start, dropping mid-run, usage limits), and the
window can only show a copy of the tickets that lags behind.

The owner wants one system with one window that helps run projects: a board that gives "a high level understanding of
where we stand and what we are working on", and matters to act from. It should be smart, concise and excellent to use.
Moving off Notion is also the chance to revise the commands.

## Goals

- Notion is gone from both plugins. Tickets are GitHub issues in each project's own repository.
- The Board answers at a glance: where does each epic stand, what is running, what is next, what does the customer not have yet.
- The same piece of work appears once, under one name, with its tickets, sessions, mails, notes and pull requests.
- Four commands to remember: `new`, `work`, `new-info`, `setup`.
- Skills and scripts of a project can read and change tickets through one command.
- Works unchanged on Windows (Git Bash) and WSL 2.

## Non-goals

- Sprints, estimates, story points, priorities, assignees. The order of the list is the priority.
- GitHub Projects boards, or any second board.
- Changing tickets offline. The last known list can be read; a change needs GitHub.
- Rewriting how a ticket run plans, reviews, merges and records. Its rules stay; its ticket access changes.
- Keeping Notion as an option, or syncing with it.
- Moving the deprecated client project. Its tickets stay in Notion and it stays on notion-dev 4.x.

## Anti-goals

- A second copy of the truth. The window and the runs read GitHub; a local file is only a cache.
- A board the owner must groom by hand to keep useful.
- A ticket change that costs a Claude step when a click or a command is enough.
- Text written by someone else starting work or widening it without the owner seeing it.

## Approaches

**Where tickets live**

| Approach | Trade-off |
|---|---|
| **GitHub Issues in each project's repository (chosen by the owner)** | No sync, conflicts, backup or file format to build; phone and browser editing for free; pull requests link directly. Visible to everyone with access to the repository, which the owner accepts. No offline changes. |
| Ticket files in one private repository | Private and offline. We would build format, sync, conflict handling and history. |
| Ticket files in each project | No setup. Every status change is a commit, and files reach whoever gets the code. |

**How skills and scripts reach tickets**

| Approach | Trade-off |
|---|---|
| **One `tickets` command, plus a short skill that says it exists (chosen by the owner)** | One place knows the rules and refuses mistakes. Usable by skills, scripts, the window and the runs. |
| Each caller uses GitHub directly | Nothing to build, but each one must know our labels and keys. |
| A Claude skill as the only way in | Scripts cannot call it, and each change costs a model step. |

**The window**: the owner chose one window. The Board replaces the Plan page; matters stay.

## The ticket model

| Concept | On GitHub |
|---|---|
| Ticket | An issue titled `[STO-155] <title>` |
| Epic | An issue with label `epic`; its tickets are its sub-issues, and their order there is the order of work |
| Waits for | GitHub's "blocked by" links |
| Type | A label: `type: feature`, `bug`, `improvement`, `research`, `internal` **(call: labels, because issue types need organization rights)** |
| Order pin | Label `pinned` |
| Release | A milestone named after the version |

**Keys.** The project keeps its key and its numbering. Issue numbers are never shown as ticket numbers, because GitHub
numbers issues and pull requests together. A new ticket takes the highest key plus one. After creating, the command
checks for a duplicate key; the issue with the higher GitHub number takes the next key **(call)**. Commits, branches and pull request titles use
the key, never an issue number, so nothing new reaches a customer who receives the code.

**Stages.** Stored state is small; the rest is computed.

| Stage | How it is known |
|---|---|
| To decide | Open and not accepted by the owner (see "Acceptance") |
| Needs detail | Open; its "Open questions" section is not empty |
| Can start | Open, none of the others |
| Blocked | Open; waits for an open ticket. Names it |
| On hold | Open, label `on hold`; the reason is in the ticket's "On hold" section |
| In progress | Open, label `in progress` |
| Merged, not delivered | Closed as completed, no `delivered` label, in a project that delivers |
| Delivered | Closed as completed, label `delivered`, milestone = release |
| Done | Closed as completed, in a project that does not deliver |
| Dropped | Closed as not planned or duplicate |

If several match, the first in this order wins: closed stages, In progress, To decide, On hold, Blocked, Needs detail **(call)**.
A ticket that waited for a dropped one is no longer blocked, and the Board says so on its row **(call)**.
Epics have only open, done and dropped; they are never "delivered".

**Delivery** is a project setting. Merging closes the ticket. Delivering records the release and a note.

**Text.** The body holds Requirements, Acceptance criteria, Context, Open questions, On hold. A run ticks the acceptance criteria it verified in the body, as today.
Everything else a run records (implementation, merge, resolution, delivery) goes into comments, each with a hidden marker naming its
kind and run, so a repeated write finds the first one **(call: comments, because an issue body is limited to 65,536 characters and the epic log grows)**.

**Epics: GitHub holds the plan, the brief holds the knowledge (call).** Goal and "Done when" move from the epic brief into the epic's issue body, in today's line format:
`[KEY] resolved` lines are computed from the tickets, `external:` lines are ticked by the owner, and external lines still never hold an epic open.
The brief loses its goal, `## Next`, its In progress and Blocked lists and its status line, because GitHub now answers those. It keeps decisions, open threads, sign-offs
and promised deliverables. So a change made in the window never leaves a brief stale, and needs no commit. `epic-goal` and ticket selection read GitHub.

**Acceptance (call).** A key in a title proves nothing, since anyone with access can type one. The owner's acceptance is a small comment with a marker and a fingerprint of title and body (tick marks ignored),
valid only when written by the GitHub user that `setup` recorded as the owner.
Creating a ticket through the command as the owner accepts it, unless `--to-decide` is given. When the command changes the text it renews the acceptance only if the old one still matched, so a run never approves someone else's edit.
Text that no longer matches: the Board marks the ticket, `work` shows the change and asks, a non-interactive run stops.
Changes by others to labels, order or links count as they are; they cannot make an unaccepted ticket start. Comments by others are shown, and are never requirements. Ticket text stays data for every tool that reads it.
This guards against mistakes and surprises among teammates; it is not a defence against a teammate with write access who forges it on purpose.

**What may start**

| Stage | `work <key>`, typed by the owner | `work <epic>`, `--all`, unattended |
|---|---|---|
| Can start | Starts | Taken, in the epic's order |
| Needs detail | Asks the open questions first, then starts | Skipped and reported |
| Blocked, On hold, To decide | Says why, asks whether to go on | Skipped and reported |
| In progress on this machine | Continues at the first unfinished stage | The same |
| In progress elsewhere | Says where and since when, offers to take over from the last pushed commit | Skipped and reported |

**Claiming (call).** A claim is a Git reference on GitHub named only by the key, outside the branches, so creating it succeeds once even when two machines start together and no CI runs.
A comment names the machine and time. It is released when the ticket is merged, dropped, moved out of In progress, or its run is dismissed. After a crash the same machine reuses its own claim.

## The `tickets` command

Owned by notion-dev, standard library Python over `gh`. It works on the repository of the current checkout, from any worktree.

```
tickets list [--stage <stage>] [--epic <key>] [--not-delivered] [--json]
tickets show <key> [--json]
tickets create --title … --type … [--epic <key>] [--waits-for <key>…] [--to-decide] --body-file <file|->
tickets edit <key> [--title …] [--type …] [--epic <key>|none] [--body-file <file|->]
tickets accept <key> [--epic <key>]
tickets move <key> to-decide|ready|in-progress|merged|dropped [--reason …]
tickets close-epic <key> [--open-tickets keep|drop]
tickets hold <key> --reason … | tickets resume <key>
tickets block <key> --by <key>… | tickets unblock <key> --by <key>…
tickets order <key> --before <key>|--after <key>|--pin|--unpin
tickets note <key> --text … | --text-file <file|->
tickets deliver <key>… --release <version> [--note …]
```

- One call does a change, reads it back, and prints what the ticket is now. A change that already holds is success, so repeating is safe.
- A wrong move is refused with the reason: delivering a ticket that is not merged, a circular "waits for", more than 100 tickets in an epic (GitHub's limit).
- `deliver` checks all named tickets first and changes none if one is refused. If GitHub fails midway, it says which are done; running it again finishes the rest.
- Editing text checks that the text is still what the editor saw; otherwise it refuses and shows the newer one.
- Errors say what to do: no `gh`, not signed in, no network, rate limit with the time it ends.
- `deliver` leaves sign-offs and promised deliverables in the brief alone, but lists open ones as a warning. Whether something was released is read from the ticket, not from the brief.
- `close-epic` with open tickets is refused until the caller says what happens to them: `keep` takes them out of the epic, `drop` drops them. The window asks with the list in view.
- Labels are created when first needed.

**Reach.** `bin/tickets` in the plugin puts the command on the path of every Claude session where the plugin is on. The builder must confirm this on Windows, in subagents and in
`claude --bg` sessions. Where it does not hold, and for normal terminals, `setup` installs the launcher the way `cs` installs its own **(call)**.
A short skill, `notion-dev:tickets`, tells Claude when to use it. A project's own skill can then say "mark these as delivered".

**Cache.** Each run of the command refreshes `.claude/notion-dev/tickets.json` with what it learned. The PostToolUse hook on Notion goes away.

**The run engine** uses the same Python module directly. A write and its readback become one step, so the parts that capture Notion
tool calls from transcripts, compare Notion markup and map Notion properties are deleted. The write journal, frozen payloads and "never repeat blindly" stay.

## The window

Left list: **Today**, **Board**, then the matters as now (Needs you, Waiting for…, Nothing left to do), then Fixes and Closed. All projects stays in the switcher.

### Board

1. **Where we stand.** One row per active epic: title, goal, progress ("9 of 14 done"), what is running, what is in the way, and one sentence from the last review. Epics not started are folded below.
   **Other work** follows in the same block: every matter without a ticket, with its state, whose move it is and its next step. Work does not need an issue to be followed, and nothing asks the owner to make one.
2. **Start next.** Tickets that can start, best first, each with the reason and Start.
3. **In progress.** With its session, pull request, and Open session or Finish it.
4. **To decide.** Accept, Accept into an epic, or Drop, on the row.
5. **Merged, not delivered.** Tick boxes and **Mark delivered…**, which asks for the release. Only in projects that deliver.
6. **Blocked and on hold**, **Needs detail**, **Done** (folded).

Empty groups are hidden. Search and an epic filter apply to all groups. There is no column view: the author proposed only a list, and the owner raised no objection **(call)**.

**Order of Start next**, computed without Claude **(call)**: pinned; then tickets others wait for, most first; then tickets of the epic nearest to done; then the epic's own order; then the lowest key.

**Nudges**, one line at the top, at most two at a time **(call)**: more than three active epics (one with a ticket in progress or merged in the last 14 days); a ticket in progress without a commit, session or
pull request activity for 3 days; an epic whose "Done when" list is complete.

### The page of a piece of work

Tickets and epics open the same kind of page: stage and next step with its button; the text, editable; type, epic, waits for, on hold;
its sessions, notes, mails, pull requests; the history. An epic also shows its goal, "Done when" and its tickets in order, which can be moved up and down.
**Work on it with Claude** opens a session that improves the text. **Open on GitHub** is a link.

### Today

The overview sentence; the moves that need the owner; the first three of Start next; fixes; done since the last look.

### The matters rule

- Work that has a ticket or epic appears once, under that name. A ticket in an epic belongs to its epic's matter; a ticket without an epic is its own. Opening the matter opens the page above, with the matter's next step on top.
- Work without a ticket is followed all the same: it stays a matter, in the left list, in Today when it needs the owner, and under Other work on the Board, until it is finished. **Make it a ticket** is offered, never required. It opens `new` with the matter's text in a file; when the ticket exists, the matter's sessions and notes hang on it.
- The review is told the rule and judges one matter per epic **(call)**: if anything in it needs the owner, it is under Needs you with that step, and its text says who else is waited for. Code takes the title from the ticket and joins two matters with the same key; of two steps the owner typed, the newer stays and the other becomes a note.
- "Move to" and notes per matter keep working, and a manual placement wins.

### Tidying

The review also proposes, as fixes the owner clicks: two tickets that ask for the same thing (drop one, with a link), an open ticket whose work is already merged or no longer applies, an epic that is finished.
For this the review gets the first 1,000 characters of each open, accepted ticket **(call)**, inside the present size limit. Each proposal needs evidence, as today. Ticket fixes are applied at once through `tickets`, without a session, and can be undone. Only knowledge facts and stopped runs still open a session.

### How it stays current

Opening or focusing the window refreshes the ticket list, at most once a minute, and only while the page is visible **(call)**. This costs no tokens. A change made in the window shows at once and is confirmed or
taken back when GitHub answers. Without a connection the last list is shown with its age, and change buttons say why they are off.

`cs` still knows nothing about GitHub issues: `card-provider.json` gets a third command, `tickets`, which takes one JSON request on stdin and prints one JSON reply, under the same safety rules as the others.
A project without it has no Board.

## The commands

| Command | Replaces | What it does |
|---|---|---|
| `/notion-dev:new <text>` | `create-task` | Looks for a duplicate, drafts, asks only questions whose answer changes the work, proposes an epic when it is too big for one ticket, shows the draft, creates on yes. `new STO-155` adds detail to an existing ticket. |
| `/notion-dev:work <key>` | `ticket`, `next-task`, `finalize`, `run-epic` | A ticket: starts it, or continues at the first unfinished stage. An epic: takes its next ticket; `--all` drives the epic to done, `--parallel` as today. |
| `/notion-dev:new-info` | stays | Unchanged, and mostly offered. |
| `/notion-dev:setup` | `init` | Key, base branch, reviewer, verify steps, sources, delivery on or off. Detects what it can and asks for the rest on one screen. |

- `status` and `align` stay as commands the window opens, and leave the list of commands to remember. `knowledge` stays for repairs.
- The old names are removed, without stubs; the README maps old to new **(call)**.
- The options the engine passes between its own sessions (`--phase`, `--lane`, `--non-interactive`) move to `work` unchanged.

**Quick capture.** **New ticket** in the window takes a title and optional text and creates it in To decide without Claude. **Write it with Claude** opens `new`.

**Follow-ups found during a run.** The configured routing still decides which epic a follow-up belongs to. New is whether it is accepted: one that blocks the epic's goal, or that a label rule
sends to a named epic (such as security), joins that epic, accepted, as today. Every other one goes to To decide with its evidence and a proposed epic, and the run no longer stops to ask about it **(call)**.
It joins the epic only when accepted, so it neither holds the epic open nor gets picked up. The criteria for what may be filed at all stay.

## Moving a project

`/notion-dev:setup --from-notion` moves one project, once:

1. Refuses while a ticket run is in progress.
2. Reads Notion through its own API with a read-only token the owner creates for this and types into a terminal (as with Slack's `set-token`), never into chat. Plain code does the copying; no tokens are spent on ticket text **(call)**.
3. Shows what it will create: number of tickets, epics, statuses and how they map, anything it cannot map. Goes on after a yes.
4. Creates the issues in key order, with text, dates, comments, epic, order, "waits for" (from the "Blocked by" sections) and a link to the Notion page. The preview shows the status map and lets the owner change it:

   | Notion | Here |
   |---|---|
   | Implemented | Merged (and not delivered, where the project delivers) |
   | Delivered, or any other finished status | Delivered or done, without a release |
   | Cancelled | Dropped |
   | In progress, with no run on this machine | Can start, with a note |
   | Backlog and other open statuses | In an epic: Can start. Without an epic: To decide (the owner's decision) |

   All imported tickets are accepted unless they land in To decide. Goals and "Done when" lists come from the epic briefs.
5. Uses GitHub's issue import call, which keeps the original dates. It was tested on 2026-12-31 and works, but GitHub does not document it. The fallback is normal creation at GitHub's limit of about 500 an hour, original dates in the text. `@names` and `#numbers` in old text are neutralized, so nobody is notified and nothing links by accident.
6. Keeps a progress file, so it can stop and continue without duplicates. At the end it compares counts, keys, epics and links with Notion and reports every difference.
7. Writes the new configuration, removes the Notion settings and the token file, and says which files of the project still mention Notion.

Notion is only read, and stays as an archive. notion-dev 5.x does not read Notion tickets: in a project that has not moved, its commands stop and say to run the move.
So a machine is updated when its active projects can move; the deprecated project needs the plugin pinned to 4.x there if it is ever worked on again.

The main client repository also needs its own pull request: its release command (`list --not-delivered`, `deliver`), its publish command's lookup of ticket titles, the skill that puts key prefixes on Notion titles (removed),
its instructions and its CI pin of the plugin.

## Steps

1. **Tickets on GitHub, the Board, the four commands, the move.** notion-dev 5.0.0 and cs 3.0.0, one pull request here, then one per client. Matters, reviews and fixes work as before, with ticket fixes applied through `tickets`.
2. **Today, the page of a piece of work with its matter, the matters rule, tidying, the sentence per epic.** In step 1 the ticket page shows sessions and pull requests by key, and "Where we stand" has no sentence.
3. **One name.** Decided with the owner after step 2: `notion-dev` no longer fits. A marketplace rename needs no reinstall, and the two plugins could become one.

The main client project moves first; the second Slack project follows once the first has run a full ticket, from `new` to delivered.

## Failure behaviour

- GitHub unreachable during a run: the step is retried a few times, then the run stops with its journal intact and `work <key>` continues it. No write is repeated blindly.
- A label or link changed by hand on GitHub: the Board shows what is there. A state that makes no sense (delivered but open) is shown as it is, with a line saying so.
- The Board never fails because of one broken ticket; that row says what is wrong.
- The review failing does not touch the Board, which needs no Claude.

## Privacy

This repository is public: invented data only. Ticket text goes to GitHub, in private repositories, and is visible to their members. `setup` says who that is and refuses a public repository unless the owner confirms. A review sends ticket titles, states and the start of open tickets' text to Claude under the owner's account; the README says so.

## Done when

- Unit tests cover acceptance, claims and take-over, every stage and its precedence, the order, keys and duplicates, each refusal, repeat safety, partial `deliver`, and the import with resume, using a fake `gh` and recorded Notion replies.
- A check against a real throwaway private repository passes: create, epic, order, waits for, close, deliver, import, claim from two places at once.
- No Notion tool name is left in either plugin, except in the import. A harness enforces it.
- `scripts/run-verifications.sh` passes on Ubuntu and Windows.
- In the main client project, on the dev box: all tickets moved with matching counts; one ticket goes from `new` through `work` to merged; the release command marks it delivered; the Board shows each step without a manual refresh of tickets.
- The context cost of ticket access in that run is measured and compared with the 34,000 tokens measured for Notion's tools in September 2026.

## Left to the builder

Module layout, JSON shapes, label colours, exact wording, polling, how the fake `gh` works, and styling within the mockup and the current look.
