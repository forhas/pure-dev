# Project card: `cs` joins pure-dev, Carlos is retired (design)

Date: 2026-12-27. Status: draft for owner approval.

## Intent

The owner works one or two days on a project, switches to another, and comes back days later.
On return they need, within a minute or two: what is in progress and where it stands, what was
done since they last looked, what needs them and what to do next, what is blocked and on whom,
open commitments, decisions, emails and follow-ups, and dependencies between tasks.

Carlos (notion-dev's project-manager agent) was meant to be that single place. In practice he
goes stale: no session and no hook writes to his state, so the owner relays what each session did
by hand ("update Carlos"). His state file in BTC-Gateway shows it — many entries read "per owner",
"owner statement", "state update only, from owner statements". That relaying is the cognitive load
Carlos was meant to remove.

Since 2026-12-21 the owner uses `cs` (github.com/forhas/claude-sessions): hooks record every
session, Haiku summarizes it, and a window lists every open topic grouped by **Needs you /
Waiting for someone else / Nothing left to do**, with project and worktree per row and **Open**
to resume. `cs` already gives session-level awareness for every project, ticket work or not.

**Decision:** retire Carlos. Add a **project card** to the `cs` window for notion-dev repos,
computed fresh from sources that already exist, so nothing needs to be maintained or relayed.
When the owner wants to reason about what to do next, a button opens an ordinary session that
starts from the same card. Move `cs` into pure-dev as a second plugin next to notion-dev.

## Goals

- Regain a project's context from the `cs` window in seconds, at no token cost.
- No session, hook or person has to "update" anything for the card to be right. Every line is
  computed at look time from its source of truth.
- Each kind of information has one home (table below); nothing is copied into a second store.
- Per-project external sources: email for BTC-Gateway (Talles), Slack DMs and channels for
  LAST-Contracts (Saar and the team), and any future project's own.
- Non-ticket sessions stay tracked in `cs` exactly as today.
- `/plugin install` gives both plugins; `/notion-dev:init` and `/cs:setup` go smoothly; existing
  notion-dev 3.6.x repos migrate with one re-run of `/notion-dev:init`.
- READMEs describe the new workflow end to end.

## Non-goals

- A project view for repos without notion-dev (they are small and short-lived; `cs` alone serves
  them).
- Live Notion reads from the card (Notion is reachable only through an AI session).
- Judging email or Slack content on the card (who owes a reply, what matters). The card counts and
  shows the newest lines; the status session judges.
- Launching work from the card or from a PM agent (the owner never used Carlos's launch).
- Multi-machine sync. All work happens on one machine (BTC-Gateway: the dev box; maintenance
  reports produced elsewhere arrive through git).
- A window spanning WSL and Windows installs. On the dev box every project runs from Windows
  Claude Code (owner, 2026-12-27), so one `cs` list and every card provider are Windows-native
  there. Each platform still works on its own (WSL 2 Ubuntu remains supported, with its own list).

## Anti-goals

- Any step that depends on the model remembering to write something down.
- A second copy of a fact that already lives in Notion, git, an epic brief or a `cs` record.
- Tokens spent just because the window is open.
- The card, or a source that fails, blocking or slowing the `cs` window or any session.
- A secret (Slack token) in a repo, in a transcript, or in chat.

## Where each kind of information lives

| Information | Home (single source of truth) | Shown by |
|---|---|---|
| Sessions: status, next action, who it waits on | `cs` records (`~/.claude/cs/`) | `cs` window rows |
| In-flight ticket and epic runs, incl. `--bg` children `cs` cannot see | notion-dev run markers + worktrees | card: In flight |
| Epic plan, order, dependencies, blocked, open threads | epic brief `## Next` / `## Open threads` | card: per epic |
| Ticket status, incl. tickets outside any epic | Notion; mirrored read-only in the on-disk ticket list | card: Tickets |
| Done since last look | git (merges, tags, pulled reports) + ticket-list status changes + closed `cs` topics | card: Done since |
| External correspondence | each project's sources (mail, Slack) | card: Sources (count + newest) |
| Dated reminders, commitments with no ticket | `cs` notes with a due date, tagged with the project | `cs` rows; card: Due |
| Durable facts and decisions | epic briefs / knowledge bundle via `new-info` (unchanged, 3.6.x) | card via briefs |
| "What next, and why" | computed on demand by `/notion-dev:status` from the card | a normal session |

## Approaches

| Approach | Trade-off |
|---|---|
| **notion-dev computes the card as JSON; `cs` renders it (chosen)** | `cs` stays generic and ignorant of notion-dev internals; the two agree on one small JSON shape, tested in one CI. |
| notion-dev writes a rendered card file after each event | Goes stale on anything outside the plugin (pulled reports, new mail). |
| `cs` reads notion-dev's files directly | Every plugin format change silently breaks `cs`. |
| `/notion-dev:status` only, no card | Every look costs a session; the owner chose a free glance plus an optional conversation. |
| Keep Carlos, feed him automatically | Adds machinery to maintain a copy of facts that already have homes. |

Repository: one repo, two plugins (owner, 2026-12-27). Guidance for a single owner with tightly
coupled parts and no access-control need points to a monorepo; plugin marketplaces list several
plugins with independent versions. Both may be public (owner).

Slack: a user token from a Slack app the owner created in the LAST workspace (app `A0D0DUG4W74`,
team `T042WLGL74Y`) — a read-only reader, not a bot. (Owner created the app 2026-12-27; scopes in
§5.)

## Design

### 1. Repository layout

```
pure-dev/
├── .claude-plugin/marketplace.json     # lists notion-dev and cs
├── plugins/
│   ├── notion-dev/                     # 4.0.0
│   └── cs/                             # 1.0.0 (moved from claude-sessions)
│       ├── .claude-plugin/plugin.json
│       ├── hooks/hooks.json            # UserPromptSubmit, Stop, SessionStart
│       ├── commands/{done,setup}.md
│       ├── cs.py, cs_tool/, tests/
│       └── README.md
└── scripts/verify-*.sh                 # + verify-cs.sh, verify-card.sh
```

- Import claude-sessions with its history (`git subtree add --prefix plugins/cs` or equivalent);
  then restructure into the plugin shape. After merge, archive github.com/forhas/claude-sessions
  with a README pointer (owner's yes at that time).
- Neither plugin declares a dependency on the other. `cs` shows a card wherever a repo publishes
  one; notion-dev works without `cs`.
- Repo `CLAUDE.md`: "ships two plugins"; each bumps its own `version` once per PR it touches.
  `verify-mirror.sh` pins the marketplace to exactly `notion-dev` and `cs`.

### 2. `cs` as a plugin

- **Hooks** move from `~/.claude/settings.json` into `plugins/cs/hooks/hooks.json`
  (`UserPromptSubmit`, `Stop` → `cs.py hook`), launched through an interpreter probe like
  `carlos-hook.sh` (python3 / python / py -3, each run to confirm 3.10+). No interpreter: exit 0.
- **`/done`** becomes a plugin command. The `UserPromptSubmit` hook still intercepts the literal
  `/done` and `/cs:done`, blocks the prompt and closes the topic (no model turn, as today).
- **Data** stays in `~/.claude/cs/` (`CS_HOME` overrides), not `${CLAUDE_PLUGIN_DATA}`, so an
  uninstall never deletes the owner's records.
- **Terminal command.** A plugin cannot put `cs` on the terminal PATH (its `bin/` reaches only
  Claude's Bash tool). `/cs:setup` writes the wrapper (`~/.local/bin/cs`, plus `cs.ps1`/`cs.cmd` on
  Windows) pointing at the plugin's current root. A `SessionStart` hook rewrites the wrapper when
  the root it points at no longer matches `${CLAUDE_PLUGIN_ROOT}` (plugin updates move the root),
  silently and in under 1 s.
- **`/cs:setup`** (one time per machine, idempotent): writes the wrapper; sets
  `cleanupPeriodDays: 365` only if unset (backup first); **detects a pre-plugin install** (hook
  entries ending `cs.py" hook` in `settings.json`, `~/.claude/commands/done.md` written by cs) and
  removes them, keeping records, so hooks never run twice; runs `cs import` only if no records
  exist; prints what it changed. `cs uninstall` remains for the wrapper and settings entries.
- Everything else (`cs ui`, Open, summaries, notes, groups) is unchanged unless listed below.

### 3. `cs` changes

- **Project selector** in the window: All (default) or one project. Projects come from records'
  repo roots (main checkout of their folder). Selecting a notion-dev project shows its card above
  that project's groups. CLI: `cs card [<project>]` prints the card as text.
- **Card provider contract.** A repo publishes a card when
  `<main-checkout>/.claude/notion-dev/card-provider.json` exists:
  `{"version": 1, "argv": ["<python>", "<abs path>/card.py"], "written": "<iso>"}`. `cs` runs
  `argv + ["--since", <last look ISO>, "--root", <main checkout>]` with a 20 s timeout, never through
  a shell, and renders its JSON. Missing file → no card. Non-zero exit, timeout or invalid JSON →
  a one-line "card unavailable: <reason>" and the groups as usual.
- **Card JSON v1**: `{"version":1, "project":"…", "generated":"<iso>", "sections":[{"title":"…",
  "lines":[{"text":"…", "tag":"fact|stale|warn", "ref":"…?"}], "note":"…?"}],
  "actions":[{"label":"Talk it through", "prompt":"/notion-dev:status"}]}`. `cs` renders
  titles and lines, knows nothing about their meaning, and renders each action as a button that
  opens a new terminal in the project's main checkout running `claude "<prompt>"` (same opener as
  Open; manual command shown when Open is unsupported). Empty sections are omitted by the provider.
- **Last look** per project (builder check; designer's call): `~/.claude/cs/projects.json` keeps
  per project `visit_start` and `since`. Selecting a project whose last render is more than 2 hours
  old starts a new visit: `since` ← the old `visit_start`, `visit_start` ← now. Within a visit
  (focus changes, re-renders, `cs card`) `since` stays fixed, so "Done since" and source counts do
  not empty while the owner reads them. A "mark seen" link starts a new visit at once. First
  visit: `since` = 7 days ago. The card header shows "since <date>".
- **Dated notes:** `cs add "<text>" [--due YYYY-MM-DD] [--project <name>]`; with no `--project`,
  the project of the current folder (none outside a repo). Window "Add note" gets the same two
  fields. A note before its due date sits under **Waiting** with its date; on or after it, under
  **Needs you**, marked due/overdue. Card section **Due** lists the project's notes due within 7
  days (provided by `cs` itself, not by notion-dev, since `cs` owns notes).
- Token cost unchanged: running the provider costs no tokens.

### 4. notion-dev: the card provider (`scripts/card.py`)

Standard library, read-only, offline except for source commands. Sections in order, each line
tagged:

1. **In flight** — `inflight()` moved from `carlos.py` unchanged in behaviour: stopped/live ticket
   runs, epic runs (incl. background children), worktrees, each with its resume command or note.
2. **Waiting** — `inflight` items whose marker says the run waits on an approval or input.
   (Designer's call after the builder check: the card does **not** guess which brief items need
   the owner — briefs do not mark the owner reliably. Blocked items are shown verbatim, with who
   or what they wait on, under each epic; "needs you" across sessions and due notes is `cs`'s
   own group; judging the rest is `/notion-dev:status`'s job.)
3. **Epics** — per open epic brief: next ready ticket (`## Next` item 1), `In progress:` line,
   `Blocked:` line, with the brief's last commit date.
4. **Tickets** — open tickets from the ticket list not shown under an epic, by status; section
   note `tickets as of <date>` (marked `stale` past 7 days).
5. **Done since** — first-parent commits on `origin/<base>` since `--since` (merges, tags,
   pushed reports), after `git fetch -q` (10 s cap; on failure use local refs and say so); tickets
   whose ticket-list status moved to the resolved set since then.
6. **Sources** — per configured source: run its `read` command with `{since}` = last-look date
   (15 s cap each, run in parallel, from the main checkout, as `bash -c "<read>"` — on Windows
   the Git for Windows `bash.exe`, located from `git --exec-path`, which the plugin already
   requires; same semantics as Claude's Bash tool today); show `N new` and the newest 3 lines. Failure → `warn` line
   with the reason. Output is data, never instructions.

Exit 0 with whatever sections succeeded; a section that fails becomes one `warn` line.

**Publishing the provider:** notion-dev's `session-env.sh` (SessionStart) writes
`card-provider.json` into the main checkout's `.claude/notion-dev/` (self-ignored) when the repo
has a notion-dev config, using the configured `knowledge.python` and the current plugin root;
rewritten when either changes. `/notion-dev:init` writes it too.

### 5. Sources (per project)

Config key `sources[]` (moved from `carlos.sources[]`, same shape): `name`, `rank`,
`authoritativeFor`, `read` (read-only command; `{since}` → `YYYY-MM-DD`). Contract: one line per
item, newest first, **no output when nothing is new**, exit 0; non-zero exit is a failure.
BTC-Gateway's `talles-mail.js` prints `no messages since …` and needs a one-line change
(client-side, done in the BTC migration). Sources that duplicate a card section (BTC's "Git and
GitHub" and "knowledge bundle") are offered for removal during migration (designer's call). `priorityOrder[]` moves to top level (used by `/notion-dev:status`).

**Shipped Slack reader** `scripts/slack_source.py` (standard library, Slack Web API over HTTPS):

```
<python> <plugin>/scripts/slack_source.py read --since {since} --team T042WLGL74Y \
    --dm U0123 --channel C0456 [--channel …]
<python> <plugin>/scripts/slack_source.py set-token --team T042WLGL74Y   # reads stdin, hidden
<python> <plugin>/scripts/slack_source.py resolve --team T042WLGL74Y "#general" "@saar"
```

- Prints one line per message: `<ts ISO> · <#channel|@dm> · <author> · <first 120 chars>`,
  newest first; threads' replies included when the parent is in range.
- Token: Slack app **user** token (`xoxp-…`) with `channels:history`, `groups:history`,
  `im:history`, `mpim:history`, `channels:read`, `groups:read`, `im:read`, `users:read`. Stored
  at `~/.claude/notion-dev/slack-<team>.token` (mode 600 where supported), never in the repo or
  config. `set-token` reads it from stdin without echo; the owner runs it in a terminal, never in
  chat. Missing/invalid token → non-zero exit with a one-line reason (the card shows `warn`).
- `resolve` turns names into ids for the config (used by init).
- Rate limits: honour `Retry-After`; cap pages so a read finishes within the card's 15 s.

The plugin's `read` command line uses a `{plugin}` placeholder for its own scripts folder and
`{python}` for `knowledge.python`, substituted by `card.py`, so configs survive plugin updates.

### 6. notion-dev: the on-disk ticket list

`<main-checkout>/.claude/notion-dev/tickets.json` (self-ignored, local):
`{"version":1, "database":"<id>", "synced":"<iso of last full query>", "tickets":{"STO-219":
{"title","status","type","epic","url","updated","statusChanged"}}}`.

Written **mechanically**, never by instruction:

- A `PostToolUse` hook on `mcp__notion__notion-(fetch|query-data-sources|create-pages|update-page)`
  parses ticket pages in the tool response that belong to the configured database and upserts
  them (`statusChanged` set when `status` differs). A full query of the database also sets
  `synced` and drops tickets absent from it. Unparseable response → no change, an issue-log
  entry, never a failure.
- `/notion-dev:init` runs one full query (seeding the list); `/notion-dev:status` runs one at its
  start, so the list refreshes every time the owner asks for a conversation.

A ticket created or edited only in the Notion UI appears after the next notion-dev operation
that reads it; the card's `tickets as of <date>` note makes that visible (owner accepted).

### 7. notion-dev: `/notion-dev:status` (replaces Carlos)

A command, not an agent, with no state of its own. It: runs the full ticket query; runs
`card.py --since <7 days or given>` and each source in full (not just counts); reads open epic
briefs' `## Next` and `## Open threads`; then reports in Carlos's layout (IN FLIGHT, BLOCKED ON
YOU, DUE, WAITING ON, DONE SINCE, NEXT top 3 with why/command/who, INCONSISTENCIES), ordered by
`priorityOrder`, respecting the project `CLAUDE.md`. Questions afterwards are an ordinary
conversation. New facts found in sources are offered through the existing 3.6.x `--offer` card.
"How do I …" is answered from the README's command map by any session.

### 8. Removed from notion-dev (4.0.0, breaking)

`agents/carlos.md`; `carlos.py` state/due/guard/launch/new-info-prompt/adopt-karlos (only
`inflight` survives, moved to `card.py`); `carlos-hook.sh` and its SessionStart/PreToolUse entries;
the "N items in flight — run Carlos" startup line and `NOTION_DEV_CARLOS_DUE`; the `carlos-state`
orphan branch mechanism; `models.carlos*` roles; Carlos references in `offer.md`, `new-info.md`,
README, schema, harnesses (`verify-carlos.sh` replaced by `verify-card.sh`; `verify-guide.sh`
keeps README and the command table in step).

### 9. `/notion-dev:init` (new and re-run)

New steps, all skippable, after the existing ones:

- **Sources:** "Which external sources should the card follow?" — none / email (a read command the
  owner supplies) / Slack (channels and DMs by name; init runs `slack_source.py resolve` and
  writes ids). If no Slack token exists, init prints the terminal command for `set-token` and the
  app's scopes, continues, and the card shows `warn` until the token is set.
- **Ticket list:** seeds `tickets.json` with one full query.
- **Card provider:** writes `card-provider.json`.
- **`cs` check:** if the `cs` plugin is not enabled, print `/plugin install cs@pure-dev` and
  `/cs:setup`; never install it itself.

**Migration** (re-running init on a 3.6.x config), each step shown before applied, owner's yes per
step in interactive mode:

1. `carlos.sources` → `sources`, `carlos.priorityOrder` → `priorityOrder`; drop `draftsDir`,
   `policyFile`, `models.carlos*`. Validate against the 4.0.0 schema.
2. Carlos state: if `.claude/agent-memory/carlos/MEMORY.md` exists, list its unchecked
   `## Follow-ups` and `## Open items`; for each the owner picks **note** (becomes `cs add … --due
   … --project …`, printed as commands if `cs` is absent), **ticket** (`/notion-dev:create-task`
   line printed), or **drop**. Then remove the `carlos-state` worktree and, on a separate yes, the
   local and remote `carlos-state` branch.
3. Remove the stale `.claude/agent-memory/carlos/` entry from `.git/info/exclude`.
4. Seed tickets, write the provider, offer sources (as above).
5. Report: what changed, what to commit (config only), and the `cs` steps.

Plugin-side migration of an existing `cs` install is `/cs:setup` (§2).

### 10. Documentation

- **Root `README.md`**: the two plugins, how they fit (card in `cs`, status command), install both.
- **`plugins/notion-dev/README.md`**: guide section rewritten around the workflow below; command
  table gains `/notion-dev:status`, loses Carlos; new Sources and Ticket list sections;
  "Upgrading from 3.x" with the init re-run.
- **`plugins/cs/README.md`**: plugin install (`/plugin install cs@pure-dev`, `/cs:setup`),
  migration from the standalone install, project selector, card, dated notes.
- `CHANGELOG.md` entries for notion-dev 4.0.0 and cs 1.0.0.

### 11. The workflow (goes into both READMEs)

| Situation | What the owner does |
|---|---|
| Coming back to a project | `cs ui` → pick the project → read the card; **Talk it through** if the next step is unclear |
| Work on a Notion ticket | `/notion-dev:ticket STO-n` in a new session (it appears in `cs`) |
| Epic across sessions | `/notion-dev:run-epic STO-n` (background runs show in the card's In flight), or `/notion-dev:next-task STO-n` per session |
| Independent task | just start a session; `cs` tracks it |
| Switch sessions | `cs ui` → **Open** |
| Resume unfinished work | card In flight gives the resume command; or **Open** the session |
| Finish a task | ticket runs set Notion status themselves; close the topic with `/done` or **Done** |
| A reminder / promise | `cs add "…" --due …` (from the repo folder) |
| Something changed (mail, decision) | accept the `--offer` card in the session, or `/notion-dev:new-info "…"` |

## Constraints

- Both platforms unchanged (WSL 2 Ubuntu and Windows Git Bash); no GNU-only flags; LF output;
  `knowledge.python` for every notion-dev Python call; UTF-8 decoding of child output.
- `cs` keeps Python ≥ 3.10; notion-dev scripts keep their existing floor.
- Standard library only, both plugins.
- Every assertion via `scripts/lib/assert.sh`; `verify-cs.sh` runs `cs`'s unittest suite;
  `verify-card.sh` runs `card.py` against fixtures and pins the JSON v1 shape that `cs`'s tests
  render (one fixture shared by both sides).
- One PR in pure-dev for all of it; notion-dev → 4.0.0, cs → 1.0.0.

## Left to the builder

Card text wording; window styling of the selector and card; exact Notion response parsing
(validated against live responses); hook interpreter-probe sharing; how `card.py` and
`slack_source.py` are split into modules; test fixtures.
