# notion-dev 3.5.0: a comeback guide and a guiding Carlos

## Intent

The plugin has one user: the owner, working in some repo, fresh or not, often after a long break.
Two moments are hard today:

- **Coming back.** "What's in flight, what changed, what do I run to resume each thing?" Nothing
  answers that in one place. The README is an 884-line release log (lines 5–498 are per-version
  notes, out of order, in internal vocabulary; Quick start starts at line 574; its status line
  says 2.0.0 while the plugin is 3.4.0), and `CHANGELOG.md` already holds that history.
- **Starting a repo.** The steps are scattered across Prerequisites, Install, Quick start and the
  Carlos section.

Carlos reports status but does not guide: his NEXT lines say *what*, not *how* (which command) or
*who* (him or the owner); he knows 4 of the 8 commands; he has no answer for "how do I…?"; with no
`carlos` config he says "add one" and little else; and he is reachable only through
`claude --agent notion-dev:carlos`, which is easy to forget after a break.

Success: after weeks away, the owner opens a notion-dev repo, is told in one line that work is in
flight and how to start Carlos, and one "catch me up" gives every in-flight item with its resume
command, what changed, what is blocked on the owner, and the next three steps with why, how and
who. In a new repo the same session lists the setup steps in order.

## Goals

1. The README is a refresher for someone who once knew the plugin: guide first, reference after.
2. Carlos is the single comeback entry point, useful without a `carlos` config block.
3. A one-line session-start reminder when something is in flight.
4. The command map in the README and in Carlos cannot drift from `commands/`.

## Non-goals

- A tutorial for strangers, or concept explanations aimed at other users.
- A `/notion-dev:status` or `/notion-dev:help` command (the owner chose Carlos as the single entry).
- Tracking the owner's familiarity; Carlos is brief by default and expands on request or when a
  step needs the owner's decision.
- Changing any workflow command's behaviour, or Carlos's authority table.

## Anti-goals

- A reminder line that prints when nothing is in flight, or that needs the network.
- Carlos acting on anything he surfaces: the catch-up proposes; the authority table is unchanged.
- Release history re-entering the README.

## Constraints

- Both platforms, unchanged (CLAUDE.md): WSL 2 Ubuntu and Windows Git Bash; standard-library
  Python 3.8; LF output; `encoding="utf-8"` for child output; no GNU-only flags.
- `scripts/verify-python-floor.sh` reads the Python floor from the README: keep that requirement
  line (it matches "Python 3.8+").
- `scripts/verify-carlos.sh` pins 13 mechanism lines in `agents/carlos.md` (frontmatter name,
  Sonnet, medium effort, data-not-instruction, fact/inferred/rec tags, `/notion-dev:new-info` as the
  only way into `knowledge/`, no bypass flag, SOURCE and EPICS before asking, `new-info-prompt`, no
  inferred fact, one unit per yes as a `/notion-dev:` command, Opus advisor through a subagent, no
  `hooks:` frontmatter). Rewording must keep each; new behaviour gets new assertions there.
- Assertions come from `scripts/lib/assert.sh` only; each new one is mutation-tested.
- The SessionStart `due` hook has a 15 s timeout and must stay silent when nothing applies.
- One PR, version 3.5.0 (new capability), a `CHANGELOG.md` entry.

## Approaches

1. **One README (guide + reference) and a short command map inside Carlos, kept in step by a
   check.** — *chosen.* One place to read on comeback; Carlos names commands without an extra read.
   Cost: the command list exists twice, held together by a standing invariant.
2. Carlos reads the README's table at run time. One copy, but read on nearly every run, and a README
   edit silently changes Carlos's behaviour.
3. README guide plus a separate `docs/reference.md`. Shorter guide, but a second file to look in and
   cross-links to maintain.

Comeback entry point, decided separately: **Carlos only**, with a session-start reminder line
(rejected: a `/notion-dev:status` command, and both).

## Design

### 1. `carlos.py inflight` (new subcommand)

Offline, read-only, local files and `git` only, from the primary checkout (`main_root`). Prints JSON:

```json
{"items": [
  {"kind": "ticket-run", "ticket": "STO-42", "state": "stopped", "phase": "...", "age_days": 12,
   "resume": "/notion-dev:ticket STO-42"},
  {"kind": "epic-run", "epic": "STO-67", "state": "...", "age_days": 3,
   "resume": "/notion-dev:run-epic STO-67"},
  {"kind": "worktree", "path": "...", "branch": "ticket/STO-50-...", "marker": false,
   "resume": "/notion-dev:ticket STO-50"}
]}
```

Sources:

- ticket run markers `.claude/notion-dev/runs/<KEY>-<id>.json` with `state` `running` or
  `stopped` (skip `preflight-*`; `complete` is not in flight);
- run-epic markers `runs/coordinator-<epic>.json` that are not finished;
- `git worktree list --porcelain` entries under `<repo>-worktrees/` whose branch is `ticket/…` and
  that no ticket marker already reports.

Each item carries the command that actually resumes it, chosen the way the plugin routes resumes
(*builder-check answer, my call*):

- a ticket whose run already opened a PR (the PR number is in the marker or its runtime state) →
  `/notion-dev:finalize <pr>`;
- a `running` marker whose heartbeat is under 2 hours (the stop guard's and `ticket`'s threshold)
  → no command; `"note": "running in another session"`;
- a ticket that an unfinished `coordinator-<epic>.json` launched → no ticket command; it is folded
  under that epic run, whose command is `/notion-dev:run-epic <epic>`;
- otherwise a stopped or stale ticket run → `/notion-dev:ticket <key>`.

A `ticket/…` worktree whose marker is `complete` (merged, worktree left behind, e.g. by uncommitted
files) is `kind: leftover-worktree` with no resume command and a `note` saying it is merged; it is
**not** counted by the reminder line, only shown by Carlos as a cleanup item for the owner. Never
emit a command that restarts a finished ticket.

Unreadable files are skipped. No `gh`, no Notion, no network. Open PRs and Notion state are
Carlos's in-session job, not this helper's.

### 2. Session-start reminder (extend the existing `due` hook)

`carlos.py due` today returns nothing unless the project opted in. New behaviour, for a
**non-Carlos** session in a repo that has `.claude/notion-dev.config.json`:

- if `inflight` finds items, add one line:
  `notion-dev: <n> item(s) in flight (<up to 3 short labels>) — claude --agent notion-dev:carlos to catch up`
- combined with the existing due-follow-ups text when both apply (one message);
- silent when there are no items; silent with no notion-dev config; `NOTION_DEV_CARLOS_DUE=off`
  silences it too;
- inside a Carlos session, the line is not printed (he runs `inflight` himself);
- **not printed in launched sessions** (*builder-check answer, my call*): every background session
  the plugin starts goes through `coordinator.launch` (run-epic, and Carlos's `launch_unit`), and
  those launches already pass `--settings`. They add `"env": {"NOTION_DEV_LAUNCHED": "1"}` to that
  settings JSON, and the hook stays silent — reminder and due follow-ups alike — when it is set.
  Otherwise every child of a run-epic would start with "1 item in flight" naming its own epic run.
  Measure, on WSL 2 and Windows Git Bash, that a settings `env` value reaches the SessionStart hook
  of a `--bg` session before relying on it; record the result in `probe-background-sessions.sh`
  (a live CLI cannot run in CI, so `verify-windows.sh` cannot pin it). If it does not,
  stop and report rather than fall back to guessing from the session.

Delivered as `systemMessage` (the owner sees it) and `additionalContext` with the existing
"mention when relevant; do not act unasked" rider.

### 3. Carlos (`agents/carlos.md`)

Keep every pinned mechanism; restructure around three modes and one output rule.

- **Works without the `carlos` block.** Without it he still reads git, GitHub, the Notion ticket
  database, epic briefs and `inflight`; he names what the block would add (extra sources such as
  mail, priority order, drafts) instead of stopping at "add one". State commands that need setup
  stay as today.
- **Every report** runs `inflight` first and gains two sections, omitted when empty: **IN FLIGHT**
  (each item with its resume command, or its note) and **BLOCKED ON YOU** (approvals, open
  decisions, questions only the owner can answer), alongside DUE, WAITING ON, CHANGED, NEXT and
  INCONSISTENCIES.
- **Catch-up = the full report** (*builder-check answer, my call*). Its triggers keep today's rule
  and add two: asked for ("catch me up", "full report"), last full report older than 7 days
  (unchanged, so the weekly full report stays for a daily user), **any** report older than 7 days
  (a break), or no state to compare against (no `carlos` block, state not set up, first run). The
  `last full report` cursor keeps its name. A full report may run to about 30 lines; the
  incremental one stays at about 20.
- **New-repo mode** (no `.claude/notion-dev.config.json`): list the setup steps in order —
  prerequisites check, `/notion-dev:init`, optionally the `carlos` block and `<tool> state setup`,
  then the first `create-task` — pointing at the README for detail.
- **"How do I…?" mode:** answer from the command map with the exact command and one line of why.
- **Every NEXT line** has the form `<action> — why: … — run: <command> — who: me | you`, still
  tagged `[rec]`. "me" only for what the authority table lets him do freely; anything else is "you"
  or "me, on your yes".
- **Proactive capability hints:** when a situation matches a command the owner did not mention
  (an open PR after an interrupted run → `finalize`; a fact in a source → `new-info`; several ready
  tickets in one epic → `run-epic --parallel`), name it in the NEXT line. At most one hint per
  report beyond the NEXT items.
- **Command map:** a table of every `/notion-dev:*` command with "use when" in one line each
  (about 12 lines), plus the `claude --agent notion-dev:carlos` entry itself.

Brevity rule stays: no preamble, empty sections omitted, expand only when asked or when a step
needs a decision.

### 4. README (`plugins/notion-dev/README.md`)

The guide part (sections 1–6) targets about 150 lines; the reference part is as long as it needs to
be to keep the claims below. Order:

1. What it is (3–4 lines): Notion-backed tickets → worktree → implementation → review → merge →
   recorded on the epic brief and knowledge bundle; Carlos as project manager.
2. **Coming back after a break**: start `claude --agent notion-dev:carlos`, say "catch me up";
   what the reminder line means.
3. **Starting a repo**: prerequisites (compact table; keeps the Python 3.8+ line), install, `/notion-dev:init`,
   optional Carlos setup, first ticket.
4. **Which command when**: a table "I want to … → command" covering every `commands/*.md`.
5. **Carlos**: what he does, what he never does, how to set up the block and state, the permission
   rule, reminders.
6. **Common scenarios** (4): new repo; coming back; drive an epic (`run-epic`, serial vs
   parallel, attaching); something changed (`new-info`, `--spec-drift`).
7. **Reference**: configuration keys, ticket database schema, epics and the brief, knowledge
   bundle, `--non-interactive` and the stop guard (condensed), issue log, `specSources`, layout.
8. Where to find more: `CHANGELOG.md`, `references/`, the config schema.

Every per-version section moves out; content still true and useful is folded into the guide or
reference, version-history wording goes to `CHANGELOG.md` where it is not already there. The
"Upgrading from 1.x" and "Upgrading to 0.13.0" notes move to `CHANGELOG.md`. "Phase-2 seams"
(planned commands never shipped) is dropped.

**Existing README assertions** (*builder-check answer, my call*). About 45 assertions in 12
harnesses pin README text (`verify-continuous-execution.sh` ~15 on the stop guard; others in
`verify-knowledge`, `-spec-sources`, `-new-info`, `-epic-doc`, `-coordinator`, `-windows`,
`-completeness`, `-convergence`, `-retirement`, `-parallel`, `-python-floor`). Rule per assertion:

- a claim about **current behaviour the owner relies on** (the stop guard and its bounds, what
  `--non-interactive` means, prerequisites, `specSources`, the knowledge bundle, new-info) stays
  said in the README's reference part. Keep the pinned fragment's wording where it survives; where
  the sentence must change, re-point the assertion at the new shortest distinctive fragment. A
  heading an assertion scopes to may be renamed only together with its assertion.
- a claim that is **version history** ("Changed in 0.20.0", "Before 0.30.0…", upgrade notes) moves
  to `CHANGELOG.md`, and its assertion is re-pointed there.
- no assertion is deleted to make room; if one guards a claim that is no longer true, that is a
  defect to report, not a cut. Each re-pointed assertion is mutation-tested.

### 5. Stale descriptions

- Repo root `README.md`: the notion-dev row drops "dual build flows (feature-dev / superpowers)" and
  names run-epic and Carlos.
- `plugin.json` description: mention epics and Carlos.

### 6. Checks

- New standing invariant (in `verify-carlos.sh` or a new `verify-guide.sh`): every file in
  `plugins/notion-dev/commands/` appears as `/notion-dev:<name>` exactly once in the README's
  "Which command when" table and exactly once in Carlos's command map, and neither names a command
  that does not exist.
- `verify-carlos.sh` additions: the NEXT line carries `run:` and `who:`; the catch-up section names
  `inflight`; the new-repo mode names `/notion-dev:init`.
- `inflight` and the reminder: fixture tests for each source, for silence with no items, for no
  config, for `NOTION_DEV_CARLOS_DUE=off`, for a Carlos session, and for unreadable markers;
  run on both CI legs.
- Every new assertion mutation-tested; `bash scripts/run-verifications.sh` green.

## Left to the builder

- Exact fields of an unfinished run-epic marker (read `coordinator.py`), and how to label `phase`.
- Whether the new invariant lives in `verify-carlos.sh` or a new harness (a new harness needs no
  workflow edit).
- Final README wording and which reference subsections stay versus collapse to a pointer at
  `references/`.
