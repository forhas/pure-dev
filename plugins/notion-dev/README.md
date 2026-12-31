# notion-dev

A Claude Code plugin that runs your development from Notion tickets: a ticket becomes a worktree,
an implementation, a pull request, an independent review and a merge, and what was learned is
recorded on the ticket's epic, in a short markdown brief per epic and in the repo's knowledge
bundle.

It is built for one owner who works on a project for a day or two, switches to another, and comes
back days later. Everything it knows lives in the repo, in Notion and in git, and is put together at
the moment you look, so nothing has to be kept up to date by hand.

[`cs`](../cs/), the other plugin in this marketplace, shows it: a window that sorts each project's
sessions, tickets, mail and pull requests into matters, each with its next step. notion-dev works
without `cs` (run `/notion-dev:status` instead), but install both.

## What to do when

| Situation | What you do |
|---|---|
| Coming back to a project | `cs ui` → pick the project → read the **Overview**. **Talk it through** if the next step is unclear. |
| Work on a Notion ticket | `/notion-dev:ticket STO-n` in a new session. It appears in `cs`. |
| An epic across sessions | `/notion-dev:run-epic STO-n` (its background runs show in `cs card` under **In flight**), or `/notion-dev:next-task STO-n` once per session. |
| A task with no ticket | Just start a session. `cs` tracks it. |
| Switch to another session | `cs ui` → **Open**. |
| Resume unfinished work | `cs ui` → the matter → **Open session** or **Finish it**. `cs card` gives the commands. |
| Finish a task | A ticket run sets the Notion status itself. Close the topic with `/cs:done` or **Done**. |
| A reminder or a promise | `cs add "…" --due YYYY-MM-DD`, from the repo folder. |
| Something changed (a mail, a decision) | Answer `yes` when Claude offers the fact, or run `/notion-dev:new-info "…"`. |

### Coming back to a project

1. In a terminal, run `cs ui` and pick the project at the top of the window.
2. Read the **Overview**: where the project stands and what you can do now. Select a matter to see its
   next step, which session to continue in and which ones can close.
3. Look at **Fixes to approve**: tickets, epics, stopped runs and knowledge that no longer match what
   happened. Apply what you agree with.
4. Next step unclear? **Talk it through** opens a new session in the project that runs
   `/notion-dev:status`. It refreshes the ticket list, reads every source in full and the epic
   briefs, and ends with the top three next steps: why, the exact command, and who acts. Ask
   follow-up questions in that same session.

Without `cs`, run `/notion-dev:status` in the repo. `cs card` prints the [project card](#project-card), a
summary that asks Claude nothing.

### Working a ticket

Open a new session in the repo and run `/notion-dev:ticket STO-n`. No ticket yet? Run
`/notion-dev:create-task <what>` first; for bigger work it proposes an epic of tickets. The run
claims the ticket, works in its own worktree, verifies, opens a PR, gets it reviewed, merges, and
records what it learned on the epic. It moves the Notion status to `In Progress`, then
`Implemented`. A run that stopped with its PR open shows in **In flight** as
`/notion-dev:finalize <pr>`.

### An epic across sessions

`/notion-dev:run-epic STO-n` drives the whole epic: each ticket in its own background session, each
outcome checked before the next. Watch one with `claude attach <id>`. When a ticket stops for an
approval, the run shows you the request and passes on your answer. `--parallel` runs tickets that
share no files; merges stay one at a time. You can close the terminal and come back: the card's
**In flight** shows the run and the command that resumes it.

To do it by hand instead, run `/notion-dev:next-task STO-n` in a session. It takes the epic's next
ready ticket. Two terminals can each run it on the same epic; each claims a different ticket.

### Switching, and resuming unfinished work

`cs ui` lists every open session in every project. **Open** brings a running session's terminal to
the front, or resumes a stopped one in a new terminal in the right folder. From a terminal, `cs 2`
does the same for topic 2.

Work that stopped mid-ticket shows in the `cs` window as a matter, and in `cs card` under **In flight** with
the command that resumes it:
`/notion-dev:ticket <key>` for a stopped run, `/notion-dev:finalize <pr>` once its PR is open,
`/notion-dev:run-epic <epic>` for an epic run. A run that is still live shows no command. A
leftover worktree of a merged ticket is something to clean up, not to resume.

### Finishing, and the topic in `cs`

A ticket run finishes itself: merge, recording, Notion status. The session stays on the `cs` list
until you close its topic: `/cs:done` in the session (`/done` works too, where Claude Code accepts
the short name), or **Close** in the window. Any other session works the same way.

### Reminders and promises

A reminder or a promise with no ticket is a `cs` note. From the repo folder:

```
cs add "send Dana the report" --due 2027-01-08
```

From anywhere, add `--project <name>` (a project `cs` already lists). The note shows under
**Waiting** until its date, then under **Needs you**, and in the window its matter shows the date from seven
days before.

### Something changed

When a session learns a fact that changes an epic brief or the knowledge bundle (a deployment, a
decision, a reply), Claude offers it at a stopping point, all facts in one offer, and you answer
`yes`. A fact Claude worked out rather than heard from you is checked first. One resting on mail,
chat or a meeting the checker cannot reach shows as `unverifiable`, and your yes decides it. A `no`
cancels the offer, even one waiting for a commit. With uncommitted work it records after you
commit, and the session ends on the branch it started on.

The typed command still works: `/notion-dev:new-info "the customer deployed v1.4.2"` updates every
epic brief the fact affects, shows each diff for approval, and notes the Notion epic. After moving
a spec pin: `/notion-dev:new-info --spec-drift`.

## Starting a repo

1. Check the [prerequisites](#prerequisites), then [install](#install) both plugins:

   ```
   /plugin marketplace add forhas/pure-dev
   /plugin install notion-dev@pure-dev
   /plugin install cs@pure-dev
   ```

   Run `/reload-plugins`, then `/cs:setup` once per machine (see the
   [`cs` README](../cs/README.md#install)).
2. In the repo, run `/notion-dev:init`. It patches `.mcp.json`, binds or creates the Notion ticket
   database, detects your verify commands and writes `.claude/notion-dev.config.json`. Then it sets
   up what `cs` shows: it asks which [sources](#sources) to follow (none, email, Slack), fills the
   [ticket list](#ticket-list) with one Notion query, publishes the card for `cs`, and tells you
   the two `cs` commands if that plugin is missing.
3. Create your first ticket and build it:

   ```
   /notion-dev:create-task Rate-limit /api/messages
   /notion-dev:ticket STO-1
   ```

Coming from notion-dev 3.x? See [Upgrading from 3.x](#upgrading-from-3x).

## Which command when

| Command | Use it when |
|---|---|
| `/notion-dev:init` | Setting up a repo, or changing its ticket database, reviewer, verify steps or sources. Re-runnable; migrates a 3.x config. |
| `/notion-dev:create-task <what>` | Turning an idea, a thin ticket or a Notion page into a well-formed ticket — or, for bigger work, an epic of tickets. Interviews you only when requirements are thin. |
| `/notion-dev:ticket <ticket-id>` | Building one ticket end to end: worktree, implementation, verify, PR, review, merge, recording. |
| `/notion-dev:next-task <epic-id>` | Running the next ready ticket of an epic, in this session. |
| `/notion-dev:run-epic <epic-id>` | Driving a whole epic: each ticket in its own fresh background session, each outcome checked before the next. `--parallel` runs unrelated tickets together. |
| `/notion-dev:finalize [<pr-number>]` | Resuming a ticket whose PR is already open: review, merge, recording. |
| `/notion-dev:new-info "<fact>"` | Something changed — a deployment, a decision, a reply. Routes the fact to every epic brief it affects. Claude also offers facts itself at a stopping point; you answer `yes`. `--spec-drift` after you move a spec pin. |
| `/notion-dev:knowledge capture\|migrate\|curate` | Repairing or tidying the knowledge bundle by hand; reading it is automatic. |
| `/notion-dev:status [<date>]` | Talking a project through: what is in flight, blocked, due, waiting, done since, and the top three next steps. The card's **Talk it through** runs it. |
| `/notion-dev:align <file>` | Never typed by hand: the `cs` window runs it to apply the ticket, epic, run and knowledge fixes you picked there. |

Every build command takes `--non-interactive` to run to the end without asking (see
[--non-interactive](#--non-interactive-and-the-stop-guard)). Ticket titles carry their ID prefix —
`[STO-67] Large-Wallet Stale-Index Incident` — applied and stripped for you.

---

**Reference.** The sections below are for looking things up; the release history is in
[`CHANGELOG.md`](CHANGELOG.md).

## Project card

`cs card` prints the card in the terminal. `scripts/card.py` computes it each time. It reads files, fetches git and runs your
sources; it never changes your files and never calls Notion, so its ticket lines are as fresh as
the [ticket list](#ticket-list). A section with nothing to show is left out. A section that fails
shows one warning line, and the rest of the card still shows.

| Section | Shows | Comes from |
|---|---|---|
| In flight | Stopped and live ticket runs, epic runs (their background sessions too), ticket worktrees, each with its resume command | run markers in `.claude/notion-dev/runs/` and `git worktree list` |
| Waiting | An epic run that waits for your approval or an answer | the epic run's state |
| Epics | Per open epic: the next ready ticket, `In progress:`, `Blocked:`, and the brief's last commit date | each brief's `## Next` |
| Tickets | Open tickets of no briefed epic, and none an epic line shows (a closed brief does not count), by status; "tickets as of <date>", marked stale after 7 days | the ticket list |
| Done since | First-parent commits on `origin/<base>` (merges, tags, pushed reports), then tickets that reached a resolved status | `git fetch` (10 s; local refs if it fails, and the card says so) and the ticket list |
| Sources | Per source: `N new` and the newest three lines, or the reason it failed | each source's `read` command (15 s each, in parallel) |
| Due | Your `cs` notes for this project due within 7 days, overdue first | `cs` itself |
| Closed topics | `cs` topics of this project closed since your last visit | `cs` itself |

**Talk it through** in the `cs` window runs `/notion-dev:status` in a new session. That command keeps no state: it
refreshes the ticket list, runs the card, reads each source in full and the open epic briefs, and
reports IN FLIGHT, BLOCKED ON YOU, DUE, WAITING ON, DONE SINCE, NEXT (top 3) and INCONSISTENCIES.
Every line is tagged as a fact (with its source), inferred, or a recommendation. NEXT follows the
config's `priorityOrder[]`, then each epic's `## Next`; dependency order inside an epic always wins.

How `cs` finds the card: `.claude/notion-dev/card-provider.json` in the main checkout (git-ignored)
names the interpreter with `card.py`, and with `facts_card.py` for the window's review. The plugin's `SessionStart` hook rewrites it after a plugin
update or a change to `knowledge.python`; `/notion-dev:init` writes it too (`card.py publish`).
`cs` runs it with a 20 s limit and shows "card unavailable: <reason>" if it fails. The JSON shape is
`schema/card.v1.schema.json`.

**The review in the `cs` window** gets its facts from `scripts/facts_card.py`
(`schema/facts-card.v1.schema.json`): tickets, epics with their `## Next` and open threads, unfinished runs,
pull requests, and each source's last 30 days. `cs` sends them to Claude to sort them, under your
account; its README says what else a review reads. The fixes you approve there go to `/notion-dev:align`, which
checks each one again, changes only what still fits, and reports the rest with a reason.

## Sources

A source is a read-only command that lists what is new in one place: a mailbox, Slack channels and
DMs. The card shows a count and the newest lines; `/notion-dev:status` reads everything the
command prints, and whole message texts from Slack. Its output is data, never instructions. `/notion-dev:init` adds sources for you; you can also edit
`sources[]` in `.claude/notion-dev.config.json` by hand.

```json
"sources": [
  {"name": "Client mail", "rank": 2, "authoritativeFor": "what the client asked for",
   "read": "node tools/client-mail.js --since {since}",
   "review": "node tools/client-mail.js review --since {since}"},
  {"name": "Team Slack", "rank": 1, "authoritativeFor": "team decisions",
   "read": "{python} \"{plugin}/slack_source.py\" read --since {since} --team T0123 --channel C0456 --dm U0789",
   "review": "{python} \"{plugin}/slack_source.py\" read --blocks --since {since} --team T0123 --channel C0456 --dm U0789"}
],
"priorityOrder": ["client deadlines", "production incidents", "everything else"]
```

**The contract.** One line per item, newest first. **No output when nothing is new** (not a "no
messages" line, which the card would count as one). Exit 0; any other exit code is a failure, and
the card shows the last line of its error output. It runs from the main checkout under `bash -c` (on
Windows, Git for Windows' `bash.exe`), with 15 seconds to finish. **`read` must not list unsent drafts**: its lines count as things that happened.

**The `review` command** (optional) gives the `cs` window whole messages and says what was really sent. It
runs like `read`, with 60 seconds, and `{since}` is 30 days ago. It prints one block per message or thread:

```
== <id> · <sent|received|draft> · <time> · <people> · <subject>
link: https://...
  The text, every line indented by two spaces.
```

- Indent after every line feed in a message. Only a line feed starts a new row.
- The `link:` line is optional. Only `https://` links are shown.
- The state comes from the mail system (for example its labels), **never from the wording**. This is how
  the window knows that a mail you wrote has not left yet.
- An `<id>` stays the same as long as the message does.
- At most 150,000 characters of all sources together are used, newest first. When that is not enough, the
  window says from which date on a source was read and how many older messages or threads were not.

Without a `review` command the window uses the lines of `read` and says that it cannot tell a draft from a
sent message. `/notion-dev:init` adds the command for Slack and offers to write it for email.

**Placeholders**, replaced before the command runs:

| Placeholder | Becomes |
|---|---|
| `{since}` | the date of your last look, `YYYY-MM-DD` (for `review`: 30 days ago) |
| `{python}` | `knowledge.python` |
| `{plugin}` | this plugin's `scripts` folder, so the command survives plugin updates |

`rank` (1 or more) decides when two sources disagree: the higher wins, and `/notion-dev:status`
lists the clash under INCONSISTENCIES. `authoritativeFor` says in a phrase what the source decides.
`priorityOrder[]` (top level) ranks the next steps `/notion-dev:status` recommends, in your words.

**Email.** Any command that meets the contract. Write a small script that lists messages since
`{since}`, one per line, and prints nothing when there are none.

**Slack.** `scripts/slack_source.py` reads channels and DMs with a Slack **user** token (not a bot
token), standard library only. Each message is one line:
`<time> · <#channel or @person> · <author> · <first 120 characters>`, newest first, thread replies
included.

1. Create a Slack app in the workspace and add these **User Token Scopes**: `channels:history`,
   `groups:history`, `im:history`, `mpim:history`, `channels:read`, `groups:read`, `im:read`,
   `users:read`. Install it to the workspace and copy the user token (`xoxp-…`).
2. Store the token **from a terminal, never in a Claude Code chat**, so it never lands in a
   transcript. You do not have to build the command: `/notion-dev:init` prints it with both paths
   filled in, and so does the card's warning while no token is set. Its shape:

   ```bash
   <python> <plugin>/scripts/slack_source.py set-token --team T0123
   ```

   It asks for the token without showing it, checks it with Slack, and saves it to
   `~/.claude/notion-dev/slack-T0123.token` (owner-only where the system allows), never in the repo
   or the config. Git Bash on Windows would show what you type, so there `set-token` refuses and
   prints this form instead. Run it, paste the token (nothing shows), press Enter:

   ```bash
   read -rs T && printf '%s\n' "$T" | <python> <plugin>/scripts/slack_source.py set-token --team T0123; unset T
   ```

3. Turn names into ids for the config. `/notion-dev:init` does this for you:

   ```bash
   <python> <plugin>/scripts/slack_source.py resolve --team T0123 "#general" "@dana"
   ```

`/notion-dev:status` adds `--full` to the same command, so your config does not change. It then
prints whole message texts (not attachments or files), one block per thread with a link to it, names instead of mention ids, and new
replies in threads that started up to 30 days before the period (add `--lookback-days <n>` to the
`read` command to change that). A message is cut at 4,000 characters and the whole output at 25,000,
oldest activity first; lines starting `-- ` say what was left out or not covered. The card does not
look for replies in older threads, so its count misses them.

A missing or rejected token makes the read fail with one line naming the fix; the card shows it as
a warning until the token is set. A `--dm` person you have never messaged passes `resolve` but
fails the read, since there is no DM to read yet.

## Ticket list

`.claude/notion-dev/tickets.json` in the main checkout (git-ignored) holds every ticket of the
configured database: title, status, type, epic, link, and when its status last changed. The card's
**Tickets** and **Done since** read it, so the card never has to call Notion.

Nobody writes it by instruction. A `PostToolUse` hook (`hooks/tickets-hook.sh`) reads each Notion
tool call any session makes (fetch, query, create, update) and updates the tickets it saw. A full
query of the database also sets the "as of" time and drops tickets that are gone.
`/notion-dev:init` runs one full query to fill it; `/notion-dev:status` runs one at its start, so
**Talk it through** always refreshes it. A response the hook cannot read changes nothing and is
logged to the [issue log](#runtime-issue-log); it never fails the tool call.

With no `tickets.json` yet, the card has no Tickets section at all. `/notion-dev:init` (step 9b) or
`/notion-dev:status` fills it.

**It can be behind.** A ticket created or edited only in the Notion web app shows on the card after
the next notion-dev command reads it. The Tickets section says "tickets as of <date>", and marks it
stale after 7 days. To refresh, use **Talk it through** or run `/notion-dev:status`.
From the main checkout, `<python> <plugin>/scripts/tickets.py show --root .` prints the list
(`<python>` is your `knowledge.python`; `<plugin>` is the installed plugin's folder,
`~/.claude/plugins/cache/pure-dev/notion-dev/<version>`). Or ask any session to run `tickets.py show`.

## Upgrading from 3.x

4.0.0 retires the 3.x project-manager agent. The project card and `/notion-dev:status` replace it,
and they keep no state, so there is nothing to update after each session. Once per machine:

1. Update the plugin: `/plugin marketplace update pure-dev`, then `/plugin` → **Installed** →
   notion-dev → **Update now** (or `claude plugin update notion-dev@pure-dev` in a shell).
2. Install `cs`: `/plugin install cs@pure-dev`, `/reload-plugins`, then `/cs:setup`. If you used
   the standalone `cs` before, `/cs:setup` moves it over; see the
   [`cs` README](../cs/README.md#moving-from-the-standalone-install).

Then in each project, run `/notion-dev:init`. Until you do, every notion-dev command stops with
"run /notion-dev:init to migrate". It shows each step and asks before applying it:

- the old agent's config keys move: its `sources` and `priorityOrder` to the top level, the rest
  dropped;
- each open item and follow-up from the old agent's memory: you choose **note** (it becomes a
  dated `cs` note), **ticket** (it prints the `create-task` line) or **drop**;
- sources that only repeated what the card already shows (git, the knowledge bundle) are offered
  for removal;
- the old state worktree is removed (uncommitted notes are committed first, on your yes), then its
  branch, local and remote, each on its own yes;
- the ticket list is filled, the card is published, and you can add sources.

Commit `.claude/notion-dev.config.json` when it says so. Delete nothing by hand.

## Prerequisites

- **`superpowers` and `feature-dev` plugins** — not needed: no notion-dev command uses them since 2.0.0.
- **`gh` CLI, authenticated** (`gh auth login`) — **required**. The review loop in `/notion-dev:ticket` and `/notion-dev:finalize` uses `gh` for paginated comment reads and GraphQL review-thread resolution, which the GitHub MCP cannot perform.
- **`jq` on `PATH`** — **required**. The same review loop parses `gh api` JSON responses with it (`gh api`'s own `--jq` flag does not substitute for the standalone binary). Not preinstalled on Windows: `winget install jqlang.jq` (or `choco install jq` / `scoop install jq`). Usually already present on macOS/Linux; if not, `brew install jq` / `apt install jq`.
- **`iwe` ≥ 0.19 on `PATH`** — **required**. `notion-dev:knowledge` uses it for budgeted search-plus-graph retrieval and dedupe over the knowledge bundle. Two install routes: `cargo install iwe --root ~/.local` (works wherever Rust does; required on hosts whose GLIBC is older than 2.39, which includes Ubuntu 22.04 under WSL); or `brew install iwe` / `npm i -g @iwe-org/iwe` where the prebuilt binary runs. On Windows `npm i -g @iwe-org/iwe` (win32-x64 binary).
- **Python 3.8+** — **required** for `scripts/knowledge.py`, the bundle's shape validator, migrator, and touched-concept finder. Standard library only; no `pip` step. `/notion-dev:init` records which interpreter it found (`python3`, `python`, or `py -3`) as `knowledge.python`; every command uses that.
- **Git for Windows** — required on Windows. Claude Code's Bash tool runs through Git Bash there, and the commands use its `dirname`, `mktemp`, `od`, `tr`, `tar` and `/dev/urandom`. WSL 2 Ubuntu needs nothing extra.
- **GitHub MCP server** — optional. `/notion-dev:init` patches the entry into `.mcp.json`; when present, commands prefer it for the operations it supports (PR create, metadata reads, merge) and fall back to `gh`.
- **Codex GitHub app** — optional. Powers the PR review loop's Codex rounds. Without it, `/notion-dev:ticket` and `/notion-dev:finalize` fall back to a combined independent internal review ([reviewer recovery](references/reviewer-recovery.md)) — merges still happen, but without cross-model review.
- **Notion MCP** — **required**. `/notion-dev:init` patches the entry into `.mcp.json`.
- `git` on the standard PATH.

## Install

This plugin ships from the [pure-dev](https://github.com/forhas/pure-dev) marketplace. Pick one of the paths below.

### Option 1: Install directly from GitHub (recommended)

Inside Claude Code:

```
/plugin marketplace add forhas/pure-dev
/plugin install notion-dev@pure-dev
/plugin install cs@pure-dev
```

`cs` is optional but recommended: its window shows where each project stands. After installing it,
run `/reload-plugins` and then `/cs:setup` once per machine.

(For a private repo, Claude Code reuses your existing git credential helper — HTTPS via `gh auth login` or SSH via `ssh-agent`. See [Plugin marketplaces — private repositories](https://docs.claude.com/en/docs/claude-code/plugin-marketplaces#private-repositories).)

Pin to a tag or branch with `@ref`:
```
/plugin marketplace add forhas/pure-dev@<tag>
```

### Option 2: Install from a local clone

```bash
git clone git@github.com:forhas/pure-dev.git
cd pure-dev
```

Then inside Claude Code:

```
/plugin marketplace add /absolute/path/to/pure-dev
/plugin install notion-dev@pure-dev
/plugin install cs@pure-dev
```

Best when you're actively editing the plugin — changes to command and skill files are picked up when Claude Code reloads (run `/reload-plugins` after edits that affect skill loading).

### Option 3: Load without registering (quick test)

Start Claude Code with an ephemeral plugin path:

```bash
claude --plugin-dir /absolute/path/to/pure-dev/plugins/notion-dev
```

Useful for one-off testing without adding the marketplace to your user config. The flag is per-invocation; nothing is persisted.

### Verify the install

```
/plugin list                # confirms "notion-dev" is installed and enabled
/plugin validate .          # from inside the repo root, checks the manifest
```

If commands don't show up, run `/reload-plugins` or restart Claude Code.

### Update

`/plugin marketplace update pure-dev`, then `/plugin` → **Installed** → notion-dev → **Update now**
(or `claude plugin update notion-dev@pure-dev` in a shell). The new version loads after
`/reload-plugins` or in the next session. Read the [`CHANGELOG.md`](CHANGELOG.md) entry first: a
major version says what to do.

### Uninstall

```
/plugin uninstall notion-dev@pure-dev
/plugin marketplace remove pure-dev
```

## `--non-interactive` and the stop guard

`--non-interactive` means two things, not one: the run never **asks** you anything, and it never
**hands back**. It does not stop between phases to announce what it is about to do next, so one
invocation carries the work through to its final report or to one of the stop conditions the
command names.

**The second half is enforced by a `Stop` hook this plugin ships** (`hooks/stop-guard.sh`), not
by instructions alone. 0.28.1 shipped it as instructions and a run stopped mid-`Phase 8` anyway,
then quoted the rule it had just broken when asked why — ending a turn is the *absence* of an
action, so only the harness can gate it. The guard blocks the stop while the project has a live
`--non-interactive` run marker **that belongs to the stopping session**, and names the phase to
resume at. Ownership comes from a second hook: a `SessionStart` hook
(`hooks/session-env.sh`) publishes the session id as `NOTION_DEV_SESSION_ID`, the run stamps it
into its marker, and the guard matches the two. That hook also captures the primary checkout as
`NOTION_DEV_PRIMARY_ROOT`, because on the no-argument resume path the session is launched inside
the ticket worktree and Phase 9 deletes it mid-run — after which nothing derived from where the
session started can still find the markers. Both halves are needed — without the
`SessionStart` half every marker records an empty owner and the guard skips all of them.

It is bounded in both directions so it can never wedge a session: at most **3 blocks per marker per
session** — so up to six across a run that spends the cap in Phase 1 and again later, in two
disjoint windows, because the two marker shapes below count separately — and it ignores a marker more than **2 hours** stale — the same threshold
`/notion-dev:ticket` already uses, and for the same reason: a heartbeat is written *between*
units of work, never inside one, so the window has to exceed the longest single build task,
verify command or reviewer round. A shorter window looks safer and is not: a Phase 7 review loop
routinely runs past it, so the guard would go quiet at exactly the boundary it exists to cover.
An abandoned run still blocks nobody, because a marker can only ever block the session that
created it. It fails open on anything unexpected, and it blocks **only the session that
owns the run** — a second parallel ticket, or an interactive session in the same checkout, is
never refused its stop. It never fires on an interactive run at all, since those end a turn to
ask, which is correct; and it does not cover `/notion-dev:finalize`, which writes no run
marker.

**The whole of `/notion-dev:ticket` carries a marker, including Phase 1.** Two shapes do that
work. From Phase 2 on it is `runs/<KEY>-<id>.json`, written once the ticket id is known. Phase 1
cannot use that name — the id is not resolved until the ticket is fetched, and the argument may
be a page id, a UUID, a URL or a logical key — so the preconditions gate writes
`runs/preflight-<session>-<invocation>.json` instead — keyed by the session id, which is what
scopes the guard's counter, plus a per-invocation token, which is what stops a second ticket run
in the same session inheriting the first one's spent counter — and Phase 2.1 deletes it the
moment it writes the other. Every stop before that handover writes `state: stopped` into the
preflight marker first, which is what lets a documented hard abort — the epic guard, the
`held elsewhere` ownership check, the under-spec gate — actually stop. Before 0.30.0 the
preconditions gate, the fetch, knowledge retrieval, the resume protocol and the clarification
gate were all unguarded.

## Configuration

`.claude/notion-dev.config.json` is git-tracked and validated by `schema/notion-dev.config.schema.json`. Reference the schema via `$schema` for editor-level validation.

Key fields:

- `project.{key, name}` — ticket ID prefix (e.g. `STO`) and short project name (used in worktree naming).
- `ticketSystem` — the Notion ticket-database config: `databaseId` (required) plus optional property-name overrides and `statusMap` / `typeMap` / `staticProperties` (defaults for new tickets, never a filter) / `scopeProperties` (the project pin for a database shared by several projects: also set on new tickets; a fetch of a page with another value is refused, and epic search filters by it). Assignee support adds `assigneeProperty` (the People column, default `"Assignee"`) and `defaultAssignee` (a user id, email, or display name; `""` means create-task prompts each run). `/notion-dev:init` sets both. Epic support adds `parentTaskProperty` (the self-referential Relation linking a ticket to its Epic container page, default `"Parent task"`), `epicMarkerProperty` (the Checkbox that marks a page as an Epic container, default `"Is Epic"` — the **sole** signal used to identify epics; carrying an `Epic` select value alone never makes a page a container), and `creationDateProperty` (default `"Creation Date"`, tolerating either a `Date` property the plugin writes at creation or a `Created time` property Notion auto-fills). All three are absence-tolerant, and each also tolerates a wrong live type by degrading exactly as it does for absence. `epicMarkerProperty` is stricter than a skipped write: when it is unusable — **absent, or present but not a Checkbox** — epics cannot be identified at all, so epic discovery and every epic-aware guard degrade to treating every page as "not an epic" rather than guess from shape, and no operation queries the property. `findEpics` likewise returns `null` when `Parent task` is unusable: epic containers need both columns, so discovery never reports a container that could not actually take children.
- `knowledge.dir` — directory for the knowledge bundle, whose root concept is the per-epic markdown brief (default `knowledge`). See "Knowledge bundle".
- `knowledge.retrieveBudget` — `--max-tokens` passed to `iwe retrieve` (integer ≥ 1000, default `8000`): the bundle's share of a run's context.
- `knowledge.warnBytes` — per-concept size above which `knowledge.py check` warns; never fails (default `8192`).
- `knowledge.extraTypes` — client-specific concept type directories `check` accepts beyond the canonical set (default `[]`, e.g. `["commitment", "node"]`).
- `knowledge.python` — the Python 3 interpreter every notion-dev command runs `scripts/knowledge.py` with (default `python3`). Written by `/notion-dev:init` from its probe: `python3`, `python`, or `py -3` on Windows, where `python3` does not resolve.
- `inputSources` — enabled source adapters: any of `"prompt"`, `"existing-ticket"`, `"notion-page"`.
- `git.{baseBranch, prTargetBranch, mergeStrategy, preMergeChecks, postMergeHooks}` — git-flow config; `preMergeChecks` runs as a merge gate inside the review loop (`notion-dev:review-and-merge`). `postMergeHooks` is set to `["notion-dev:knowledge"]` by `/notion-dev:init` (the knowledge-bundle capture hook).
- `dependencies.{superpowers, featureDev}` — retired in 2.0.0: no command needs either plugin, init no longer writes the block, and an existing one is ignored.
- `worktree.prefix` — template for worktree directory names. Tokens: `{name}`, `{key}`, `{id}`. Default: `"{name}-{key}-{id}"`. Worktrees are created at `<parent-of-repo>/<repo-name>-worktrees/<prefix>`; the `-worktrees` container is what cleanup's `rmdir` removes once the last worktree is gone.

- `verify.steps[]` — ordered list of `{ name, cmd, retries }` commands run after implementation and before PR.
- `reviewer` — PR reviewer selection: `"codex"` (default) or `"copilot"`. Set during `/notion-dev:init`; can be changed by re-running that command.
- `ticketSystem.statusMap.{done, cancelled}` — **read-only** entries (defaults `"Done"` / `"Cancelled"`). Together with `implemented` they form the *resolved set*: the statuses that count as finished when deciding whether an Epic's children are all done and the Epic should close. No plugin command ever moves a ticket into these states — they exist purely so the Epic-close check understands your board. `/notion-dev:init` asks which of your live Status options belong in the set.
- `reviewsCap` — maximum external review rounds on the lean path; default **3**, with explicit positive values honored. Internal review has two full/two delta attempts per invocation, including failed attempts. No budget waives required work. Init and review never rewrite this key.
- `ticketSystem.typeMap.internal` — the Type label (default `Internal`) that puts a ticket on the light `internal` lane ([lanes](references/lanes.md)); `/notion-dev:init` checks it exists among the Type options.
- `lanes.highRiskPaths` — hand-edited forward-slash globs (`**` crosses directories); an `internal` ticket whose diff matches one is upgraded to `product` before review. Default `[]`.
- `phases.splitReview` — hand-edited; `true` (default): a `product` build ends at the open PR and a fresh session reviews and merges it; `false`: the build session reviews and merges too.
- `models.<role>` — hand-edited `{model, effort}` per run-epic session role (`build-product`, `build-internal`, `review-product`, `review-internal`, `record`, `exploration`, `scout`, `fact-check`); a missing role keeps the default in `scripts/roles.py`.
- `parallel.{maxConcurrent, hotFiles}` — hand-edited `run-epic --parallel` limits: at most `maxConcurrent` (default 2) live phase sessions, and two tickets whose surfaces both reach a `hotFiles` glob (lockfiles, manifests) never run together. Merges stay serialized by the merge turn.
- `specSources` — hand-edited, optional: external specs cited from tickets and checked by the reviewer; see [Review against an external spec](#review-against-an-external-spec-specsources).
- `sources[]` — the project card's external sources (`name`, `rank`, `authoritativeFor`, `read`, `review`); `/notion-dev:init` adds them, and you may edit them by hand. See [Sources](#sources).
- `priorityOrder[]` — hand-edited ranking, in your words, for the next steps `/notion-dev:status` recommends. See [Sources](#sources).
- `catchup.{days, commits}` — hand-edited window the record step scans for merges no record saw: first-parent merges within `days` (default 30) and the newest `commits` (default 200), whichever is fewer.
- `convergence` — hand-edited epic-convergence knobs, preserved by init like `reviewsCap`: `nonGoalDestination` (`backlog` default, `related`, or `epic:<KEY>-<n>`), `rateWindow` (3) and `rateThreshold` (1.0) for the follow-up circuit breaker, `fileThresholdLines` (800) for filing criterion 3, `briefBudget` (150 lines) and `prBodyBudget` (3000 characters); also `failureModeClasses` / `failureModeReference`, `figureUnits`, `generatedPaths`, `destinations` (label → destination rules), `metaDestination` (backlog) and `briefRetrieveShare` (0.5 of `knowledge.retrieveBudget`). See [scope](references/scope.md).

### Reviewer configuration

The PR review loop uses your configured reviewer. Both options fall back to the local fresh-agent review loop if unavailable.

- **Codex** (`"codex"`, the default): Requires the **Codex GitHub app** to be installed. Codex reviews are triggered by an `@codex review` comment on the PR.
- **Copilot** (`"copilot"`): Requires GitHub Copilot code review to be enabled on your repository or organization. Copilot reviews are requested via the REST API.

Projects upgraded from earlier versions of notion-dev (whose config predates the `reviewer` key) will be prompted to choose a reviewer the next time you run `/notion-dev:ticket` or `/notion-dev:finalize`; that choice applies to the current run only. To persist it, re-run `/notion-dev:init` — the review loop never writes the config itself.

Secrets never belong in this file; MCP auth handles credentials.

External review waits at most 15 minutes per lean round before authorized local fallback;
late feedback is still checked before merge. Required approvals are never waived. The same
combined independent code/completeness seat performs fallback, without another overlapping
reviewer. Edit `.claude/notion-dev.config.json` only when you want an explicit `reviewsCap`.

## Review against an external spec: `specSources`

For a project whose rules live in a spec the code must implement exactly (a protocol, an RFC, an
API contract), keep the spec out of the ticket: the ticket **cites** it by ID and the reviewer
checks the diff against the cited text. **Off by default; nothing changes unless the key is set.**

```json
"specSources": [{
  "name": "tree",
  "path": "spec/last-tree",
  "citation": "\\[([A-Z][A-Z0-9_]+)\\]",
  "resolve": ["{python}", "tools/tree_graph.py", "show", "{id}", "--root", "{path}"]
}]
```

- `path`: where the pinned spec lives, relative to the repository (a submodule or a folder). Its
  `git rev-parse HEAD` is recorded with the sections. A submodule is initialised in the ticket
  worktree by `claim`.
- `citation`: a regex over the ticket text; group 1 is the ID.
- `resolve`: an argv array run from the worktree root, never a shell string. It prints the text of
  one ID. `{id}` and `{path}` are substituted inside an element; an element that is exactly
  `{python}` is your `knowledge.python`. A section over 64 KB, cited sections over 512 KB in
  all, or a call over 30 s stops `review-inputs`; nothing is truncated.
- The key is read from the worktree's **committed** config, so commit it like the rest of the file.

Write requirements that cite and state the obligation (`Implement [S_WITHDRAW]: refuse above the
daily limit`), with acceptance criteria as named tests. At review time `workflow.py review-inputs`
prints `specs` (the IDs found per source, and the revision); an empty `ids` means the citation
matched nothing. A cited ID that does not resolve stops it. The reviewer then reports, in its
code review, requirements the diff misses, code that contradicts a section, and behaviour no
cited section covers. Bumping the spec pin changes the head, so earlier review inputs go stale and
the next review re-resolves.

**A bad citation stops early (3.4.0).** When a ticket is claimed, every ID it cites is resolved
before anything is built; one that does not resolve stops the run and leaves no worktree. If the
spec submodule could not be initialised in that worktree, the claim warns that no citation was
checked and continues; the review still checks them.

**After you update the spec (3.4.0).** Run `/notion-dev:new-info --spec-drift`. It compares each
section cited by an open epic's unresolved tickets between the last checked version and the one on your
target branch, and marks every affected epic `Re-scope pending`, with the usual per-epic
approval. The first run only records the current version; pass `--since <rev>` (a commit of your
repository) to compare from there. Both versions are read from git, so `resolve` must read the
spec from `{path}`. Tickets outside an epic are not checked. The checked commit is kept in
`.claude/notion-dev.spec-checked.json`, committed by the command.

## Ticket system

- `/notion-dev:init` offers to create a new Notion database with the exact schema, or validate/patch an existing one.
- Required properties: `Name` (title), `ID` (number or unique-id), `Status` (select/status), `Type` (select), `PR` (URL).
- Optional: `Assignee` (People) — `/notion-dev:create-task` assigns new tickets to a configured default, or prompts you to pick a workspace user when no default is set.
- Optional: `Creation Date` (Date, or a `Created time` property) — set when a ticket is created.
- Optional: `Parent task` (self-referential Relation) — links a ticket to its Epic container. Required for Epics; without it — or with a same-named column that is **not a self-referential Relation**, which behaves identically (this includes a Relation pointing at a *different* database: the right type, still unusable) — Epic grouping degrades to the `Epic` select tag alone.
- Optional: `Is Epic` (Checkbox) — set automatically by `/notion-dev:create-task` (via `createEpic`) on the container page it creates; never set by hand. This is the **only** thing that makes a page an Epic — carrying an `Epic` select value, or having children, is not enough. Required for Epics; without it — or with a same-named column of any other type, which behaves identically — epics cannot be identified at all and Epic grouping degrades to the `Epic` select tag alone. It must be a **Checkbox**. `/notion-dev:init` reports Epic containers unavailable when no correctly-typed checkbox could be bound at all; if it binds a differently-named checkbox instead, **the marker slot resolves normally** and the mistyped `Is Epic` column is reported as a note. (Epic containers being available needs both slots — the marker *and* `Parent task` — so a resolved marker alone does not settle it.)
- Status options: `Backlog`, `In Progress`, `Implemented`. (The plugin only ever sets `In Progress` — on a started ticket and on its Epic — and `Implemented`; add `Delivered` or other shipped states yourself if you run a release flow — the plugin doesn't manage them. It *reads* `Done` and `Cancelled` for the Epic-close check — see `statusMap` above.)
- Type options: `Feature`, `Bug`, `Improvement`, `Research`.

## Epics

An **Epic** is a container page in the same ticket database identified by an explicit marker: its `Is Epic` checkbox is `true`, and its own `Parent task` is empty (an epic has no parent of its own). Children point back at it via `Parent task` and typically share the same `Epic` select value, for visual grouping in database views — but that select value is display metadata, not identity. A ticket that merely carries an `Epic` select value — with no children, or even with an ordinary Sub-items child — is **not** a container unless `Is Epic` is checked.

This marker exists because shape alone is ambiguous: on a database upgraded to use Notion's native Sub-items relation for `Parent task`, a legacy `Epic`-tagged *ticket* that picks up an ordinary sub-item satisfies every structural signal an Epic does (empty parent, Epic tag, a child) without actually being one. Only `Is Epic` tells them apart.

- **Missions always get one.** When `/notion-dev:create-task` breaks a request into multiple tickets, it reuses a matching Epic page or creates one, and parents every task to it.
- **Single tickets are offered attachment only when an existing Epic plausibly matches** the work — an incident, feature, or investigation already underway. With no plausible match there is no prompt, so routine single-ticket runs stay quiet.
- **Most review findings never become tickets.** When a review turns up work the ticket did not plan for, the flow triages it: `absorb` (do it now, in this PR — the default), `file` (its own ticket, only for genuinely separate work meeting the documented filing criteria), or `drop` (recorded with a rationale, never built). Absorbed work is gated: `/notion-dev:ticket` will not merge while an `absorb` item is outstanding. Only `file` items become real tickets, and they land under the same Epic.
- **A ticket closes against what it said it would do.** The `## Acceptance Criteria` you wrote are checked at merge, not assumed: each needs independent evidence, resolved against current source/test artifacts. Unmet mandatory criteria block merge; `file` or `drop` never waive them. Verified met criteria get their Notion to-do boxes ticked; unknown/unmet ones remain unticked. Reducing criteria requires an explicit authorized scope change. The same completeness gate reports any claim in the change that names something absent, and any stated caveat carrying no triage label.
- **`/notion-dev:ticket` refuses to implement an Epic** and lists its children instead — a container is not implementable work.
- **`/notion-dev:ticket` reads its Epic's brief before planning.** A starting ticket reads the brief at `<knowledge.dir>/epic/<KEY>-<n>-<slug>.md` — the epic's root concept in the knowledge bundle — via the `notion-dev:knowledge` skill's `retrieve`, once per run: why the epic exists, where it stands, what is waiting on whom, what is next, and any linked concepts iwe expands in. This is context: background for its reasoning, never requirements; the ticket body stays the single source of truth for what to build. The Notion epic page is written on every resolution but no longer read. See "Knowledge bundle" below.

**`## Next` is kept true by the plugin, not by hand.** Its three lists partition the epic's
unresolved children: the numbered list (item 1 is the next ticket a session can start), an
`In progress:` line (claimed tickets, with the date each was claimed), and `Blocked:` (held by an
open thread). A ticket run marks the brief when it starts (`docs(epic): … start`), when it stops
with a worktree left behind (`… stop`, which also adds an open-thread bullet naming the worktree
and how to resume), and when it resolves (`… after`); `/notion-dev:create-task` marks a new child
(`… create`); and any read that finds the brief apart from Notion repairs it on the next write
(`… refresh`). Nothing polls Notion.

**One writer at a time on the primary checkout.** Every section that commits from the primary
checkout takes a directory lock at `.claude/notion-dev/locks/primary/` (self-ignored). A stuck
lock older than 60 minutes is broken and reported. Run reports list any wait.

**Running two sessions on one epic.** Open a second terminal in the same checkout and run
`/notion-dev:next-task <epic>` in each. Each session claims its ticket by creating
the worktree, records a run marker under `.claude/notion-dev/runs/`, and moves the ticket to
the brief's `In progress:` line; the other session's next read excludes it. A ticket already
`In Progress` with no worktree here is reported as held elsewhere; a worktree whose marker says
`running` with a heartbeat under two hours is held by a live session; `stopped` or stale
markers resume. Two sessions merging into the same base take the merge turn one at a time: the
second is rebased onto the latest base inside its turn, re-verified and rechecked before it merges
(`review-and-merge`'s `references/merge-turn.md`); a conflicting rebase stops instead of merging. A ticket left
`In Progress` with no worktree here now aborts in non-interactive mode (`held elsewhere`)
instead of proceeding. Same machine only.

**Each session works inside its own worktree.** After the claim, a run moves its session into
the ticket worktree (Claude Code's `EnterWorktree`), so each tab shows its own ticket branch
and Claude Code itself refuses git aimed at the shared primary checkout. Before recording it
returns (`ExitWorktree`, keep), and cleanup deletes the worktree with `workflow.py
remove-worktree`, which refuses while the session is still inside it or while it holds any
uncommitted work (submodules included). It forces only the one case git always refuses, a clean
worktree with a populated submodule.
The primary stays on the configured base: preflight refuses to start a run while it is on any
other branch, because that branch would be every other tab's branch too. One platform per run:
a run claimed from Windows resumes from Windows and one claimed from WSL from WSL, since each
git writes worktree links the other cannot follow. Recording recovery for an already-merged PR
(`resume-pr --merged`) is exempt, since binding it opens no worktree; if a worktree the other
platform created still exists, its removal fails here and is finished from that platform.

An Epic page carries four sections:

| Section | Content |
|---|---|
| `## Overview` | What the initiative or incident is. Written once, at creation. |
| `## Tasks` | Each child with its status: `- [x] [STO-67] Fix stale index — Implemented`. **Refreshed only when a child resolves**, so between resolutions it lags — the live view is Notion's `Parent task` relation column. |
| `## Resolution Log` | Append-only history. Every time a child resolves, a divider and a dated entry are added with what was done, follow-ups filed and dropped, how many tasks remain, and what's next. |
| `## Notes` | Append-only, written by `/notion-dev:new-info`: one dated entry per fact routed to this epic — the fact, the brief it changed, what it cleared and what it unblocked. |

When the last unresolved child resolves and no filing has failed, the Epic's own status moves to `Implemented`. A follow-up you decline at the filing prompt is recorded as a **drop** — a decision, which closes work rather than blocking the Epic indefinitely.

### Knowledge bundle

Every project keeps one shared knowledge bundle in the repo, rooted at `knowledge.dir` (default `knowledge`), owned by the `notion-dev:knowledge` skill and validated by `scripts/knowledge.py` and `iwe`. It holds OKF v0.2 concepts — one fact per markdown file, frontmatter validated against a shipped schema (`type`, `title`, `description`, `status`, `sources`, and more) — under canonical type directories (`ticket/`, `decision/`, `gotcha/`, `component/`, `spec/`, `domain/`, `release/`, plus any client directories declared in `knowledge.extraTypes`), an `index.md` catalog, and an append-only `log.md`. `scripts/knowledge.py` also carries the `next` subcommand (renders a brief's `## Next` region from live state) and `lock` (takes, releases, and reports on the primary-checkout lock).

**The epic brief is the epic's root concept**, at `<knowledge.dir>/epic/<KEY>-<n>-<slug>.md`. It carries the same six sections as before — `Why`, `Goal`, `Where we stand`, `Open threads`, `Decisions & constraints`, `Next` — and a soft budget of 120 lines, plus OKF frontmatter; bullets under `Decisions & constraints` and `Open threads` link to other concepts instead of restating them.

- **Two writers, one commit path.** Every resolution — `/notion-dev:ticket` and `/notion-dev:finalize` alike — writes the bundle twice, under the same git assertions and straight to the base branch. The record step's `notion-dev:epic-doc` `record` rewrites the **brief** and its catalog bullet (`docs(epic): <KEY>-<n> after <ticket key>`); the post-merge hook's `notion-dev:knowledge` `capture` writes the **concepts** a merge evidenced, plus the index and log entries for them (`docs(knowledge): capture <KEY>-<n>`). `/notion-dev:knowledge capture <ticket-id> <merge-sha>` re-runs the second by hand when the hook was skipped or failed.
- **Valid until superseded.** No `stale_after`, no reconciled clock, no scheduled sweep. A concept stays `stable` until a later fact deprecates it (`status: deprecated`, `superseded_by: <new path>`); knowledge changes only when new information arrives — a merge (`capture`) or a fact (`/notion-dev:knowledge capture --fact`, driven by `/notion-dev:new-info`).
- **One retrieve per run.** `/notion-dev:ticket` reads the bundle exactly once, via the `notion-dev:knowledge` skill's `retrieve(<epic-id>, <ticket-title>?, <ticket-id>?)`: it assembles the epic's root concept plus everything `iwe retrieve --expand-references` pulls in, budgeted by `knowledge.retrieveBudget`, and returns `KNOWLEDGE_CONTEXT` for the run — background for the run's reasoning, never requirements. `iwe` missing or a failed retrieve degrades to the brief alone (`partial:knowledge-retrieve`); the run still proceeds. A capture that pushes a concept past that budget reports which one (a `WARNING:` line); it blocks and prunes nothing.
- **The hook.** `git.postMergeHooks: ["notion-dev:knowledge"]` (set by `/notion-dev:init`) is what runs `capture` after every merge. `check` gates every write — a failing check means nothing is committed.
- **New information.** Claude offers facts itself at a stopping point on one card and you answer `yes` (3.6.0); `run-epic` launches the record on your yes. `/notion-dev:new-info "<fact>"` routes a fact learned between resolutions — a deployment, an approval, a customer decision — to every brief it affects: it clears the open thread the fact satisfies, adds or replaces the constraint, recomputes `Next`, and shows you the diff per epic before committing it to the epic branch (`--non-interactive` applies; `--pr` lands through one reviewed pull request). The Notion epic gets a dated `Notes` entry; each ticket the fact unblocked gets a comment. Tickets are never edited — a requirement the fact contradicts is flagged for you. The same fact reaches the knowledge bundle through `capture --fact`.
- **Existing clients migrate.** `/notion-dev:knowledge migrate [--apply]` moves a client's own bundle implementation onto this schema: without `--apply` it prints the complete diff and writes nothing; with `--apply` it rewrites the bundle, updates the config, and prints a removal checklist for the client's now-redundant code. See `docs/superpowers/specs/2026-09-14-knowledge-bundle-design.md` §13 for the full per-client removal inventory.

**A note on Notion Sub-items.** `/notion-dev:init` can create the `Parent task` relation for you, but the Notion API cannot enable Notion's native *Sub-items* feature — so an API-created relation renders as an ordinary relation column rather than nested sub-rows. Grouping and every plugin behavior work identically either way. For the native nested rendering, enable Sub-items in the Notion UI **before** running `/notion-dev:init`, and init will bind to it instead of creating its own.

## Runtime issue log

When a command or skill hits something unexpected — a configured property missing from your Notion database, an MCP outage, a review that degraded, a step that aborted — the plugin records it in:

```
.claude/notion-dev/notion-dev-issues.md
```

This is automatic. You do not run anything to produce it, and it never interrupts a command: a failure to write the log never fails the run. The file lives in a self-ignored directory, so it never dirties `git status` and never lands in a PR.

**If the plugin misbehaves, send that whole file to whoever maintains the plugin.** It carries identifiers only — property names, command and phase names, a stripped MCP error class/shape (never the raw error text), config shape, plugin version — and never ticket titles, ticket bodies, diffs, PR contents, user ids, or email addresses.

Repeat problems are deduplicated: the same issue collapses to one entry with an occurrence count and a last-seen timestamp, so the file grows with distinct problems rather than with runs. There is no rotation — nothing is ever discarded.

**One caveat worth understanding.** The plugin has no background process. An entry gets written because a running agent recorded it, so quiet degradations are captured well while abrupt failures — a killed process, an interrupt — may leave nothing behind. A short file is not proof that nothing went wrong.

## Input sources

| Source | Ref format | Notes |
|---|---|---|
| `prompt` | free text | Default; used when no source prefix is given. |
| `existing-ticket` | ticket id or `PREFIX-n` | Fetches the configured ticket system; useful for elaborating thin tickets. |
| `notion-page` | Notion URL or page id | Read any Notion page as seed input. Requires Notion MCP. |

Add a new source by creating `skills/input-source/<name>.md` matching the output shape in `skills/input-source/SKILL.md`.

## Layout

```
.
├── .claude-plugin/plugin.json   # plugin manifest
├── agents/                      # reviewer, reviewer-light, scout, fact-checker
├── commands/                    # slash commands (init, create-task, ticket, finalize, next-task, run-epic, new-info, knowledge, status, align)
├── hooks/                       # hooks.json and its scripts:
│   ├── session-env.sh           #   SessionStart: session id, primary checkout, card provider
│   ├── stop-guard.sh            #   Stop: the --non-interactive stop guard
│   ├── new-info-hook.sh         #   PreToolUse on Skill + UserPromptSubmit: the new-info offer guard
│   └── tickets-hook.sh          #   PostToolUse on Notion tools: keeps the ticket list
├── references/                  # phase and step references — deliberately NOT under commands/, where every .md registers as a slash command
├── skills/
│   ├── ticket-system/           # Notion ticket operations: SKILL.md dispatcher + references/
│   ├── input-source/            # input adapters (prompt, existing-ticket, notion-page)
│   ├── ticket-interviewer/      # depth-calibrated requirements interview (used by create-task)
│   ├── task-breakdown/          # single-vs-mission split analysis (used by create-task)
│   ├── review-and-merge/        # PR review loop: external rounds, local fallback, merge gates
│   ├── epic-update/             # records a resolved ticket against its epic
│   ├── epic-doc/                # per-epic markdown brief: rewritten at resolution, noted by new-info
│   ├── knowledge/               # the OKF knowledge bundle: retrieve, capture, curate, migrate
│   ├── session-closeout/        # zero-tails gate before any final report
│   └── issue-log/               # durable, redacted runtime deviation log
├── scripts/                     # standard-library Python helpers: workflow, coordinator, knowledge, …
│   ├── card.py                  #   the project card provider (and `publish`)
│   ├── facts_card.py            #   the facts for the cs window's review
│   ├── align.py                 #   checks and reports the fixes picked in the cs window
│   ├── tickets.py               #   the on-disk ticket list
│   ├── slack_source.py          #   the Slack source: read, set-token, resolve
│   └── migrate.py               #   the 3.x config and state migration init runs
├── schema/                      # notion-dev.config, card.v1 and facts-card.v1 schemas
├── CHANGELOG.md
├── LICENSE
└── README.md
```

## More

- [`CHANGELOG.md`](CHANGELOG.md) — what changed in each release, and upgrade notes.
- [`references/`](references/) — how each phase, review and recording step works.
- [`schema/notion-dev.config.schema.json`](schema/notion-dev.config.schema.json) — every config key.

## Credits

`skills/review-and-merge/` and `skills/session-closeout/` were originally adapted from the since-retired `quick-dev` plugin.

## License

MIT
