# notion-dev changelog

History moved out of the live instructions: a phase session loads what it runs, not how the
plugin got there. Newest first.

## 5.0.0

Tickets are issues in the project's GitHub repository. Notion is gone.

**What breaks, and what to do**

- **A project whose tickets are in Notion stops working** until they are moved: `/notion-dev:setup --from-notion` (README, Moving from
  Notion). A project that stays on Notion needs 4.x, and one machine has one version for all projects (README, Staying on Notion).
- **Finish open runs before the update.** A ticket that is only stopped cannot go on with 5.0.0: after the move, clear it under **Fixes** in
  `cs`; its branch stays. Then `/notion-dev:work <epic> --all` goes on with an epic run that was stopped.
- **Commands have new names.** `create-task` is now `/notion-dev:new`; `ticket`, `next-task`, `finalize` and `run-epic` are
  `/notion-dev:work`; `init` is `/notion-dev:setup`. The old ones are deleted.
- **Everybody who can read the repository can read its tickets.** Setup says who that is, and asks first when the repository is public.
- **The settings changed.** `tickets` replaces `ticketSystem` and `inputSources`; the move writes it. The Notion MCP server is no longer used.
- The `cs` window needs cs 3.0.0.

**New**

- **`/notion-dev:work <key>` finds out by itself** whether to start, go on, review or record. Before it starts a ticket that is blocked, on hold or not
  accepted it asks once. Unattended, it passes such tickets over and says why.
- **`/notion-dev:new`** looks for duplicates, drafts a ticket or an epic, and makes it after one yes. A stopped epic can be finished later.
- **Stages worked out from the issue**: To decide, Needs detail, Can start, Blocked, On hold, In progress, Merged not delivered, Delivered, Done, Dropped.
- **You accept tickets.** A ticket that somebody else wrote, or whose text changed since you agreed, waits under To decide.
- **Delivery.** In a project that delivers, a merged ticket waits until `tickets deliver` names its release.
- **The `tickets` command** lists and changes tickets from every session, for you and for a project's own skills, and `tickets rpc` takes JSON.
- **The epic's issue holds the plan**: goal, "Done when" and the order. The brief keeps the knowledge only.
- **One session per ticket, on all machines.** The claim is on GitHub. A second machine says where the ticket runs and can take it over.
- **Commits that were not pushed are named before the work**, not after the merge: setup offers to push its settings, and an unattended run
  stops before it claims. Setup also checks that git itself reaches GitHub, and proposes the check that the README or `tests/` shows.
- **`work <epic> --all`**: its sessions may write their run files in the main checkout, so a ticket gets past its build. They stay there
  and do not enter the ticket's worktree, because Claude Code asks about that even in mode `auto`. A session that ended with a
  question is no longer taken for a permission prompt; a session that stays blocked ends the run with the line to attach
  to it; and the last message is short. The merge gate does not stop over the footer that Claude Code puts below a pull request, nor
  over citations of the reviewer that nobody resolved: that is now a step before the merge.
- The wait for Codex ends with its answer, also when it comes as an edit, and no longer with its "Running" comment.
- Follow-ups that the goal does not need wait under To decide instead of growing the epic.

**Removed:** the commands above, the skills for Notion, the interview before a ticket, and the hook that copied Notion's answers.

## 4.2.1

- A review in the `cs` window gets up to 150,000 characters of mail and chat (was 60,000), still newest first
  and at most 30 days back.
- When older messages do not fit, the line says how far back the source was read: "Slack: read back to
  Dec 14 (size limit). 150 older messages or threads were not read."

## 4.2.0

The `cs` window (cs 2.0.0) sorts a project into matters, and needs more than the card had:

- `scripts/facts_card.py` prints tickets, epics, unfinished runs, pull requests and what the sources say
  (`schema/facts-card.v1.schema.json`). The `SessionStart` hook publishes it beside the card.
- `sources[].review` is a new optional command: whole messages, each marked `sent`, `received` or `draft`. `slack_source.py
  read --blocks` is that command for Slack; `/notion-dev:init` adds it and helps to write one for email.
  Without it the window says that it cannot tell a draft from a sent message.
- `/notion-dev:align <file>` applies the ticket, epic, run and knowledge fixes picked in the window, each one checked again first.
- `workflow.py dismiss-run` clears the record of a run whose pull request is merged and whose ticket is done.

The project card is no longer in the `cs` window; `cs card` prints it.

## 4.1.1

A project card that could not read a source, or whose section raised, now writes it to the repo's
issue log (`card:source-failed`, `card:section-failed`, once a day). The card showed the warning and
left no record, so the plugin author never learned of it. Source names and output are not recorded.

## 4.1.0

`/notion-dev:status` now reads Slack in full (`slack_source.py read --full`, added by the command;
no config change): whole message texts (not attachments or files) instead of the first 120 characters, grouped by thread with a
link, mentions as names, and new replies in threads up to 30 days older than the period. The output
is bounded and says what it left out. The project card is unchanged.

## 4.0.0

**Breaking: Carlos is retired.** Nothing wrote to his state but the owner, so he went stale and
had to be told what each session did. The **project card** replaces him: computed from the files,
git, Notion's mirrored ticket list and the project's sources at the moment you look, so nothing
has to be kept up to date. The card shows in the window of `cs`, the session tracker that now
ships from this marketplace as its own plugin. `/notion-dev:status` is the conversation that
starts from the same card.

**Upgrading from 3.x.**

1. Update the plugin: `/plugin marketplace update pure-dev`, then `/plugin` → Installed →
   notion-dev → Update now (or `claude plugin update notion-dev@pure-dev` in a shell).
2. `/plugin install cs@pure-dev`, `/reload-plugins`, then `/cs:setup` once per machine. It also
   moves a standalone `cs` install over.
3. Re-run `/notion-dev:init` in each project. Until then every command stops with "run
   /notion-dev:init to migrate". Init moves the config and offers each of Carlos's open items as a
   `cs` note, a ticket or a drop, then removes his state worktree and branch on your yes.
4. Commit `.claude/notion-dev.config.json`. Delete nothing by hand.

- **Project card** (`scripts/card.py`, card JSON v1 in `schema/card.v1.schema.json`): In flight
  (the `inflight` listing moved from `carlos.py`, unchanged), Waiting (an epic run that waits on an
  approval or an answer), Epics (each open brief's next ticket, `In progress:`, `Blocked:`),
  Tickets (open tickets of no briefed epic, and none an epic line shows; `tickets as of <date>`, stale after 7 days), Done since
  (first-parent commits on `origin/<base>` after a 10 s `git fetch`, and tickets resolved since),
  and Sources (`N new` and the newest three lines per source). Read-only, offline except `git
  fetch` and the sources; a failing section is one `warn` line and the rest still shows.
- **Card provider pointer.** `card.py publish` writes `.claude/notion-dev/card-provider.json`
  (self-ignored), which is how `cs` finds the card. The `SessionStart` hook rewrites it after a
  plugin update or a `knowledge.python` change; `/notion-dev:init` writes it too.
- **On-disk ticket list** (`scripts/tickets.py`, `.claude/notion-dev/tickets.json`). A
  `PostToolUse` hook on `notion-fetch`, `notion-query-data-sources`, `notion-create-pages` and
  `notion-update-page` upserts the configured database's tickets from each tool response; a full
  query also sets `synced` and drops tickets no longer returned. Nothing writes it by instruction.
  A response it cannot read changes nothing and logs `unexpected:ticket-list-unparseable`; the hook
  never fails the call.
- **Per-project sources.** `carlos.sources[]` and `carlos.priorityOrder[]` move to top-level
  `sources[]` and `priorityOrder[]`. A source's `read` command takes `{since}` (`YYYY-MM-DD`),
  `{python}` (`knowledge.python`) and `{plugin}` (the plugin's scripts folder, so configs survive
  updates). Contract: one line per item, newest first, no output when nothing is new, exit 0. The
  card runs each from the main checkout, in parallel, 15 s each, under Git for Windows' `bash.exe`
  on Windows (located from `git --exec-path`, never System32's WSL launcher); a failure keeps its
  reason up to 400 characters, so a fix command survives.
- **Slack source** (`scripts/slack_source.py`): `read` (channels and DMs, thread replies included,
  one line per message, inside a 12 s deadline, honouring `Retry-After`), `set-token` (stdin,
  never echoed; checked with `auth.test`; stored at `~/.claude/notion-dev/slack-<team>.token`, mode
  600 where supported) and `resolve` (`#channel` and `@person` to ids, used by init). A Slack app
  **user** token with `channels:history`, `groups:history`, `im:history`, `mpim:history`,
  `channels:read`, `groups:read`, `im:read`, `users:read`. `set-token` refuses a Git Bash (mintty)
  terminal that would echo the token and prints a `read -rs` pipeline instead. Redirects are not
  followed, so the token never leaves for another host.
- **`/notion-dev:status`** replaces the agent: a command with no state. It runs one full ticket
  query with no status filter, the card, each source in full and the open briefs' `## Next` and
  `## Open threads`, then reports IN FLIGHT, BLOCKED ON YOU, DUE, WAITING ON, DONE SINCE, NEXT (top
  3, with why, command and who) and INCONSISTENCIES, ordered by `priorityOrder`. Dated notes come
  from `cs card` when `cs` is installed; without it the report says DUE has none. New facts from
  sources go on the `--offer` card.
- **`/notion-dev:init`** gains four steps after the existing ones: sources (none, email, Slack via
  `resolve`; prints the `set-token` command and the scopes when no token exists, then smoke-tests
  each source), the ticket list (one full query), the card provider, and a `cs` check that prints
  `/plugin install cs@pure-dev` and `/cs:setup` when `cs` is not enabled.
- **3.x migration** (`scripts/migrate.py check|plan|apply-config|drop-sources|unexclude`), run by
  init on a 3.x config, each step shown first and applied on the owner's yes: the config keys move
  (`draftsDir`, `policyFile` and `models.carlos*` dropped); each unchecked follow-up and open item
  in Carlos's memory becomes a `cs add … --due …` note (run from the project), a `create-task` line, or is
  dropped; sources that repeat a card section are offered for removal; the `carlos-state` worktree
  is removed (uncommitted notes committed first, never `--force`), then the branch, local and
  remote, each on its own yes; the stale `.git/info/exclude` line goes. Every other command,
  `next-task` included, refuses a 3.x config and names init. Background git never opens a Git
  Credential Manager window (`GCM_INTERACTIVE=never`).
- **Removed:** `agents/carlos.md`; `scripts/carlos.py` (state, due, guard, launch, new-info prompt,
  adopt-karlos); `hooks/carlos-hook.sh` and its `SessionStart` and `PreToolUse` entries; the "N
  items in flight" startup line and `NOTION_DEV_CARLOS_DUE`; the `carlos-state` branch mechanism;
  the `models.carlos*` roles; Carlos in `offer.md`, `new-info.md`, the schema and the README.
- Harnesses: `verify-card.sh` replaces `verify-carlos.sh`; new `verify-slack-source.sh`,
  `verify-migration.sh` and `verify-cs.sh`; `verify-retirement.sh` fails on any live file that
  still names Carlos.
- README: the guide is rewritten around coming back to a project with `cs` and the card; new
  Project card, Sources, Ticket list and Upgrading from 3.x sections.

## 3.6.1

- The new-info guard no longer refuses the card because of an old run marker. A run whose PR
  merged without `finalize` left its marker `running`, and the guard read it as a live run for
  days, sending the owner back to pasting `/notion-dev:new-info` lines. Now only a live
  **non-interactive** run refuses (nobody is there to answer the card), and a marker untouched
  for two hours is stale — the same rule `stop-guard.sh` and the run-epic coordinator use. An interactive run
  may offer facts mid-ticket; the card still needs the owner's plain yes.

## 3.6.0

- `new-info` is reachable from any session, four paths: typed by the owner; `--offer` then a
  guarded `--apply <card>` (Claude's own offer at a stopping point); `--route` from a ticket run's
  record; a Carlos or `run-epic` background launch on the owner's explicit yes. Claude lists the facts it
  holds on one card (`offer.py`) and the owner answers a plain `yes`; anything else, such as
  `yes but ...`, is not a yes. A fact Claude worked out rather than heard is checked independently
  first.
- A `PreToolUse` guard on `Skill` vets a model-started `new-info` call (`--offer`, `--apply <card>`)
  against the card, and a `UserPromptSubmit` hook records whether the owner's latest prompt is a
  plain yes, only in repos with `.claude/notion-dev.config.json`. Both run through
  `hooks/new-info-hook.sh`, which probes for a real Python 3.
- With uncommitted work the record waits for the owner's commit, and the session ends on the branch
  it started on.
- Carlos checks each fact before proposing it and shows a `CHECK:` line; when the check cannot
  finish he proposes none of those facts and keeps them in `## Open items` with the cause.
- A fact whose evidence the read-only checker cannot reach (an email, chat or meeting, or Notion
  state without a captured snapshot) is `unverifiable`, no longer `unsupported`: it is shown with
  its source and your yes decides it, on a card, in Carlos's `CHECK:` line, or at new-info's gate
  in an interactive ticket run (a non-interactive one hands it off). `unsupported` now means the
  evidence the checker reached contradicts or does not show the fact, and a contradiction in any
  reachable evidence wins over evidence out of reach.
- `offer.py card` takes the accepted fact-check (`--state`, `--worker`) and refuses a card whose
  source, verdict, citation or wording is not the check's (the wording checked, or its narrowed
  wording), or that drops a checked fact.
- A `no` or a correction cancels the card even when it already waits for a commit, so a withdrawn
  fact never lands, and one that names a fact on an older waiting card cancels that card too;
  only the facts a `no` names are declined, so the rest of a cancelled card can be offered again;
  `offer.py pending` lists the waiting cards at each stopping point.
- The prompt hook stores only whether your latest prompt was a plain yes, and when, never its
  text, and prunes session folders idle for 14 days.
- The `knowledge` and `epic-doc` skill descriptions and `capture.md` say a fact from the conversation
  is recorded only through `/notion-dev:new-info --offer`, never by invoking `capture` or `note`
  directly.

## 3.5.2

- The ticket-system styling reference names callout colors the way `notion-create-pages` accepts
  them (`orange_bg`, `red_bg`, `blue_bg`, `green_bg`) instead of the `*_background` form it
  rejects, and says to escape the opening `<` of a placeholder in angle brackets. Harvested from a
  client where `create-task` created a ticket without its Requirements callout color and repaired it
  with a follow-up update.

## 3.5.1

- A reviewer timeout report names the reviewer's repo-side prerequisite first (the Codex GitHub
  app with access to the repository; Copilot code review enabled), and `init` says what Codex
  needs the way it already said what Copilot needs. Harvested from a client where Codex had no
  access and every run paid the full 15-minute round before the local fallback.

## 3.5.0

- `carlos.py inflight` lists what is in flight in a checkout — stopped or live ticket runs, epic
  runs, ticket worktrees, leftover worktrees of merged tickets — each with the command that resumes
  it (`finalize <pr>` once a PR is open, the epic's `run-epic` for a ticket an epic run launched,
  none for a live run). Offline and read-only.
- Any session started in a repo with a notion-dev config prints one line when something is in
  flight, naming `claude --agent notion-dev:carlos`. Silent when nothing is, under
  `NOTION_DEV_CARLOS_DUE=off`, and in sessions the plugin launches: every `run-epic` and Carlos
  launch now passes `--settings` with `env.NOTION_DEV_LAUNCHED` (measured reaching a `--bg`
  session's SessionStart hook under WSL 2 and from Git Bash on Windows,
  `probe-background-sessions.sh env`).
- Carlos guides: IN FLIGHT and BLOCKED ON YOU sections; every NEXT line carries why, the exact
  command and who acts; a full catch-up also after a break of over 7 days or with no state; a
  new-repo mode that walks to `/notion-dev:init`; "how do I …" answers from a command map; useful
  without a `carlos` block.
- The README is a comeback guide plus reference; the release notes it carried moved here, below.
  `verify-guide.sh` keeps its command table and Carlos's map in step with `commands/`.

## 3.4.0

- A claim resolves every ID the ticket cites through `specSources`: a bad one stops before
  anything is built, and the run records each section's digest (#120). A spec submodule that could
  not be initialised gives a warning instead.
- `/notion-dev:new-info --spec-drift` flags every open epic whose unresolved tickets cite a section that
  changed since the last checked version of the spec (#121).
- A project without `specSources` behaves as before.

## 3.3.2

- `run-epic` also launches and resumes follow-up sessions with `worktree.bgIsolation: "none"`:
  a whole ticket run records itself in the primary checkout (#112). Build sessions keep isolation.

## 3.3.1

- `run-epic` also launches and resumes `new-info` sessions with `worktree.bgIsolation: "none"`:
  they record the confirmed fact in the primary checkout (#112).

## 3.3.0

- A capture that pushes a concept out of the epic root's budgeted retrieve now says which
  (`knowledge-commit --epic-root`). A warning only: nothing is blocked or pruned (#113).
- `knowledge.py retrieve` no longer returns `deprecated` or `draft` concepts. The documented
  `status: stable` filter narrowed the seed only, so reference expansion pulled them back in.
- An `internal`-lane ticket that has an epic now updates that epic's brief; it writes no
  epic-page entry unless it files approved follow-ups (#108).
- `run-epic` launches and resumes record sessions with `worktree.bgIsolation: "none"`, so a
  background record session can write the primary checkout (#112).

## 3.2.1

- `await-ci` reports `none` for a merge commit whose files every push workflow's `paths` /
  `paths-ignore` filter excludes, instead of `pending` until the coordinator escalates. Only literal
  globs with `*` and `**` are evaluated, only for a commit sha and only when `git.mergeStrategy`
  is squash or merge; anything else counts as CI (#107).
- A title read back from Notion compares equal to the written one despite markdown escaping
  (`Foo.\_bar`, `\[KEY-1\]`), in `update_properties` readback and `record-discrepancy` (#109).

## 3.2.0

`specSources`: an opt-in way to review a diff against an external specification (an RFC, an API
contract, a protocol spec in a submodule). **No behavior change unless `specSources` is set**: a
project without the key runs no new code, command, prompt, input or packet field, and its
`review-inputs` output, manifest and review packet keep their exact shapes (pinned by
`scripts/tests/test_spec_sources.py` and `scripts/verify-spec-sources.sh`).

With the key, `workflow.py review-inputs` finds the IDs the ticket cites (the `citation` regex),
resolves each through the project's own `resolve` command (an argv array, no shell), and freezes the
text with the spec's pinned revision as the review input `specsource-<name>`. The reviewer's result
contract then carries `spec_rules`: check the diff against every cited section and report a
requirement the diff does not implement, code that contradicts a section, and behaviour no cited
section covers. A cited ID that does not resolve stops `review-inputs`. Setup is in the README.

Deferred: recording the cited IDs in the requirements inventory at intake (tracked in #120), and
detecting that the spec moved under open epics, a re-scope trigger (tracked in #121).

## 3.1.1

Fix: a git read that fails inside `carlos.py` (for example git refusing a repository it does not
trust) is no longer reported as an unresolved sync conflict. Only unmerged files found by a read
that succeeded count as one (#117).

## 3.1.0

Carlos, the project manager agent (`claude --agent notion-dev:carlos`; design in the notion-dev 2
spec §5.3). `scripts/carlos.py` holds the mechanisms: state on the `carlos-state` branch worktree,
due follow-ups at session start, a write guard keyed on `agent_type`, `new-info-prompt` and
`launch` for owner-approved background sessions, and `state adopt-karlos` to carry a project's
earlier local agent over. The `carlos` config block declares the project's sources (read-only
commands with a rank), priority order and drafts folder; `models.carlos` and
`models.carlos-advisor` set his roles. New facts still reach the bundle only through
`/notion-dev:new-info`, on the owner's yes.

## 3.0.2

Fixes from the 3.0.1 field test and the first triage of the older client logs. `claim` runs under
`MSYS_NO_PATHCONV=1`, so a ticket title starting with `/` no longer reaches the branch slug as a path,
and initialises submodules in a new worktree (a failure is a warning, never fatal). `init` records
`knowledge.python` when `python3` is not the usable interpreter. The record builder accepts inline
`<code>` spans, writes colored headings as `<h2 color>` block tags and finds them again. Premises under
a block-tag heading are read and end at the next one. A page with two `Tasks` headings is not refreshed.
The budget approval prompt asks for the phrase as the whole message. `release-metrics.py` takes
`--workflow`.

## 3.0.1

Fixes from the LAST dry run. A PR body that is the build's render plus the host's session link is
adopted as the frozen body, so the merge gate and the review check no longer disagree. A create call
the host sends with `allow_async` false binds its receipt. Headings are written as `<h2 color>` block
tags. `init` adds `.mcp.json` to its commit only when git does not ignore it.

## 3.0.0

Breaking. `ticketSystem.staticProperties` now only sets values on new tickets. It no longer
filters epic search or refuses pages: a project that shares its database moves that entry to the
new `ticketSystem.scopeProperties`. While a config has `staticProperties` and no such key (`{}` is an answer),
`notion_config.py resolve` returns a warning. Also: a bundle-only fact with nothing to cite uses
`<knowledge.dir>/log.md`, and a refused knowledge commit reports what the hook printed.

## 2.1.0

`new-info` saves a fact that no epic takes to the knowledge bundle (`references/bundle-only.md`):
asked **Save** / **Skip** interactively, saved unasked under `--non-interactive` and for checked
routed facts. Before, such a fact was dropped.

## 2.0.0

Breaking. Legacy flows, schema 1-4 runs (`workflow.py legacy-runs` lists the unfinished ones to
finish on 1.x) and the `quick-dev` plugin are retired. Added: product/internal lanes
(`lanes.highRiskPaths`); one fresh session per phase with a checked handoff
(`handoff-check`, `phases.splitReview`); strict JSON results; per-role models and effort,
escalation and owner relay in the coordinator (`models.<role>`); script waits (`await-review`,
`await-ci`); parallel batches (`parallel.maxConcurrent`, `hotFiles`) with a merge turn;
the `reviewer`, `reviewer-light`, `scout` and `fact-checker` agents; `catch-up` of merges that
bypassed the workflow; scripts for issue log, closeout, config, primary sync and the PR gate;
`scripts/analysis/release-metrics.py` to measure a release against the spec baseline. Savings
are unmeasured estimates until that field test runs. Slimming:

- Instruction slimming, measured over each phase's whole load chain by `scripts/load_chain.py`
  and locked as a ratchet (build ≤ 195,584 B, review ≤ 109,568 B, record ≤ 148,480 B; the first
  60/40/30 KB budgets were unmeasured estimates). Phase sessions run the closeout from
  `session-closeout/references/phase-closeout.md` instead of the whole skill; ticket-system's
  `config.md` keeps only what `notion_config.py resolve` cannot apply; ticket-system loads only
  the references the requested operation's router row names, and `refreshEpicTasks` moved
  from `create-ops.md` to its own `refresh-tasks.md`.
- Schema 1–4 runtimes and pre-0.36 build flows are refused (finish them with 1.x), so their
  compatibility text left the live files: record-facts evidence paths, version-2 plans,
  `ticket-source` raw-fetch binding, `--file` review preparation for schema 3/4, the legacy
  `runtime.py record-op`/`wait` callers, and hook checkpoints from legacy recovery.
- Recording recovery (`record-reconcile`, `record-discrepancy`, `record-observed`) moved from
  `record.md` and `boundaries.md` into `references/record-recovery.md`, read only when an
  operation does not simply confirm.
- The checked-handoff detail moved from `phases.md` into `ticket.md` (build only); the record
  phase's rules live in `finalize.md` and `record.md`.
- The build-flow dependency probe (`references/dependencies.md`, `scripts/dependencies.py`) is
  retired with the flows that needed it; init no longer offers the optional legacy-flow install
  branch or writes `dependencies`, and `new-info --pr` no longer requires
  `superpowers:receiving-code-review` (review-and-merge never used it).
- Pointers to the old numbered `ticket`/`finalize` phases ("Phase 8", "Phase 3.1", …) name the
  lean files instead: `lean-intake.md`, `record.md` and its steps.

### Release notes (moved from the README)


Breaking: legacy flows and pre-schema-5 runs are retired, and so is the `quick-dev` plugin
(its review-and-merge, session-closeout, local-code-review and receiving-code-review live on
as repo-local maintainer skills of this repository).

- **Phases.** A ticket is built, reviewed and merged, then recorded, each in one fresh session
  ([phases](references/phases.md)); the build ends in a checked handoff (`workflow.py
  handoff-check`) the next phase starts from. `phases.splitReview: false` keeps review and merge
  in the build session. In 2.0 the coordinator launches units of a confirmed epic only; a
  backlog ticket runs inline via `/notion-dev:ticket <key>` (one session, on that session's
  model), and per-role launch for epic-less tickets comes in 2.1 with the Carlos front door.
- **Lanes.** A ticket is `product` or `internal` ([lanes](references/lanes.md)); `internal`
  takes a lighter path, and `lanes.highRiskPaths` upgrades it to `product` when its diff
  touches one.
- **Results.** Phase and reviewer output is strict JSON ([result](references/result.md)), not a
  parsed report.
- **Models.** The coordinator picks a model and effort per role (`models.<role>`,
  `scripts/roles.py`), escalates on failure (a remediation resumes the session on the next
  model tier; with none higher, the owner decides; `remediate --relay` keeps the tier for a
  non-failure), and relays the owner's questions and approvals.
  The plugin agents `reviewer`, `reviewer-light`, `scout` and `fact-checker` run on fixed
  models without the project's CLAUDE.md.
- **Waits and parallel.** `await-review` and `await-ci` are script waits, not polling turns.
  `run-epic --parallel` runs up to `parallel.maxConcurrent` tickets, keeps tickets that share a
  `parallel.hotFiles` surface apart, and serializes merges with the merge turn
  (`workflow.py merge-turn take|confirm|release`).
- **Catch-up.** The record step lists merges no record saw (`workflow.py catch-up`).
- **Scripts instead of prose.** Issue log, closeout, config resolution, primary sync and the PR
  gate are scripts.
- **Instruction load** is capped per phase and locked as a ratchet by
  `scripts/verify-load-budget.sh` (build 195,584 B, review 109,568 B, record 148,480 B, measured
  over each phase's whole load chain).

Savings are **unmeasured**. The baseline is the measured 1.0.0 run of two BTC tickets (STO-206
and STO-208, 2026-11-08: 286M input tokens and 582 requests for STO-208, 99.5% Opus input). The
design's expectations (fewer carried tokens from fresh sessions, cheaper review loops, model
routing) are estimates until `scripts/analysis/release-metrics.py` measures a field test:

```bash
python3 scripts/analysis/release-metrics.py --transcripts '~/.claude/projects/<project>/*.jsonl' \
  --project <repo> --since 2026-12-01
```

It prints input tokens, Opus share, requests, peak context, review rounds, later-round findings
(an upper-bound proxy for fix-induced ones: the ledger cannot tell them apart) and PRs merged
without a ticket. A session counts under the ticket of its result file, its subagents with it;
ticket keys need the config's `project.key` prefix (`--key-prefix` overrides).

#### Upgrading from 1.x

1. In the client repo run `workflow.py legacy-runs --project <repo>`. If it lists anything,
   finish those runs on notion-dev 1.x first; 2.0.0 refuses them.
2. Add the hand-edited config keys you need: `lanes.highRiskPaths`, `parallel`, and `models`
   only to override a default; reconsider `reviewsCap` (the lean path's default is 3).
3. Add the `Internal` option to the ticket database's Type property (`ticketSystem.typeMap.internal`).
4. Move any plugin version pins to 2.0.0 and re-run `/notion-dev:init`.
5. Delete the client's copies of what the plugin now does (scope and decomposition prose,
   local mirrors of the knowledge scripts).


## 1.0.1

**Epic retrieve never returns an empty context.**

The epic-root knowledge retrieve passed `--lexical "<ticket title>"` together with the root key;
with iwe 0.19 a title sharing no word with the brief returned 0 bytes with exit 0, so runs
silently got no epic context. It now goes through `knowledge.py retrieve`, which names the root
by key, never searches, excludes `index`, `log` and backlinks, and reports
`ok | truncated | empty | unavailable` as JSON. `truncated` keeps the text and is recorded as
`partial:knowledge-retrieve-truncated`; `empty` and `unavailable` take the existing degrade path.

## 1.0.0

**One fresh session per ticket: `run-epic`.**

**Breaking:** `/notion-dev:next-task` resolves exactly one ticket. `--depth` is gone — running
several tickets in one session exhausted its context window, and a model cannot compact its own
session — and passing it stops with a pointer to the replacement.

`/notion-dev:run-epic <epic>` drives a whole epic instead. It is a coordinator session that
launches every ticket as `/notion-dev:next-task <epic> --non-interactive` in its **own fresh
background session** (`claude --bg`), so each ticket starts with an empty context and you can
watch any of them live with `claude attach <id>`. Between tickets the coordinator holds each
outcome to one standard — merged, CI green on the base, Notion done, every follow-up filed,
every recording outcome landed, the workspace clean — checked from its source rather than from
the report. An open item goes back to the ticket's own session (resumed under its own id, at
most twice per ticket); a defect in the work just shipped gets its follow-up ticket before the
next one. It never edits code, Notion or tracked files itself, never passes a permission-bypass
flag, and never launches with `claude -p`. On Windows an npm `claude.cmd` shim is never run through
cmd.exe (which would re-parse every prompt): the coordinator reads the shim and runs the
`claude.exe` (or `node cli.js`) it names, with the arguments untouched; a shim it cannot read is
refused with install guidance.

Interactive by default: when a ticket stops for an approval, the coordinator shows you the
request and relays the phrase you type into that ticket's session, recording which of your
messages it came from; a fact a ticket handed off for confirmation is shown with its source,
and your yes launches `new-info` for it. `--non-interactive` never asks: an escalation ends the
run with its cause and `/notion-dev:run-epic <epic>`, which resumes the run from its state.
`next-task`, `ticket`, `finalize` and `new-info` also write a schema-1 JSON result under
`.claude/notion-dev/results/` (`workflow.py result-write`; `references/result.md`), which is what the
coordinator reads (`coordinator.py result-view`).

`--parallel` runs compatible tickets at once: `coordinator.py compatible` batches the tickets with
no `Blocked by` relation and disjoint declared surfaces (a ticket's `## Surface`; `parallel.hotFiles`
counts as shared; none declared runs alone), at most `parallel.maxConcurrent` (default 2) live
phase sessions. Merges stay one at a time: review-and-merge takes the merge turn
(`workflow.py merge-turn`), rebases onto the latest base, re-verifies, merges and releases it.
Every wait — a session, a review, the merge turn — blocks inside a script that prints one line.

The background-session behaviour this rests on was measured on Claude Code 2.1.317 by
`scripts/analysis/probe-background-sessions.sh` in the plugin's repository — 8 of 8 checks under
WSL 2, and 8 of 8 from Git Bash on Windows (Claude Code 2.1.306, npm install).

Claude Code refuses a `--bg` session's edits in the primary checkout. `run-epic` therefore
launches and resumes the sessions that record there, a **record** phase, a `new-info` session and
a follow-up session (a whole ticket run), with
`--settings '{"worktree": {"bgIsolation": "none"}}'`; no project setting changes. One you start
yourself with `claude --bg` is not covered: pass the same `--settings`. A build session keeps
isolation: in a measured run (WSL 2, Claude Code 2.1.346) it wrote the epic brief in the primary
checkout with shell commands, which were not refused, while a `Write` or `Edit` there is. The
setting is measured under WSL 2 and from Git Bash on Windows (the script's `iso` checks).

## 0.51.0

**Parallel tabs stay on their own branch.**

Several tabs can each run a ticket against one checkout. Each run now moves its session into
its ticket worktree, so a tab shows and works on its own branch, and leaves it before
recording, so the worktree is only ever deleted from outside. Preflight refuses a shared
checkout that was left on a stray branch, and a run resumes only from the platform (Windows
or WSL) that claimed it. See "Running two sessions on one epic" below.

## 0.50.0

**Ticket runs route checked facts.**

A ticket run that establishes a fact about another epic no longer only hands it to you to
paste. It writes the facts out and has a fresh, read-only worker check each one against its
evidence, with nothing from the run's own reasoning: `supported`, `narrowed` or `unsupported`,
and `reproducible` (git, a pull request, a file at a commit, a read-only command, Notion
state) or `human` (a decision, commitment, approval or someone's statement).
`workflow.py fact-route` then decides, by fixed rules, and binds the decision to the run so an
edited route file is refused:

- a reproducible fact the check supported is routed through `/notion-dev:new-info --route`
  with no prompt;
- a human-sourced fact is routed only in an interactive run, through new-info's per-epic
  gate, which shows it with its source so you confirm it there;
- anything unsupported, with unknown epics, human-sourced in a non-interactive run, or past
  3 per run is handed off as before, with the reason.

The slash command itself stays user-invoked, or a `run-epic` launch on the user's explicit yes:
the ticket run's record step is the only automatic path, and every routed Notion note names its source.

## 0.49.0

**Several facts per new-info.**

`/notion-dev:new-info` now takes several facts in one prompt. Claude Code expands only the
command that opens a prompt, so a second `/notion-dev:new-info` line used to be swallowed into
the first fact. Each such line now starts a new fact: the facts run in order as one run, each
judged against the briefs the one before it changed, each with its own `--epic` scope, under one
lock, one report and (with `--pr`) one pull request. Pasting several `NEW-INFO:` hand-off `run:`
lines into one prompt therefore works as written.

## 0.48.0

**Epic close on its tickets.**

An epic whose `Done when:` tickets are all resolved now moves to `Implemented` even while an
`external:` line (a customer sign-off, a release, outside evidence) is still `open`. The status
is the plugin's implemented mapping, never a release state, so an outside condition stays in the
brief and the resolution entry (`external open: …`) without holding the epic in `In Progress`.
Previously such an epic could never close: closure is only evaluated when a child resolves, and
by then every child had. When the goal is met and no open child needs re-homing, the epic closes
in non-interactive runs too, exactly as an epic without a `Done when:` list does.

## 0.47.0

**Cross-epic fact hand-off.**

`/notion-dev:new-info` stays user-invoked (or a `run-epic` launch on the user's explicit yes): it writes to every affected epic and the bundle is
read as true until superseded, so a fact a session inferred must not reach every brief
unconfirmed. A ticket or finalize run now ends its report with a `NEW-INFO:` block instead —
each fact it established about another epic, with its evidence and the exact
`/notion-dev:new-info` command to run — and its closeout lists each one as awaiting you.

## 0.46.0

**Epic start status.**

Starting a child ticket now also moves its Epic container to `In Progress` (ticket-system
`startEpic`), so an epic no longer sits in `Backlog` while its children are being worked. A
resolution that leaves the epic open repairs one an earlier start left behind. An epic already
in the resolved set is never reopened; the run reports it instead.

## 0.45.1

**Genericity boundary repairs.**

Project references stay inside the project, generated-path counts handle literal Unicode
Git paths, and meta-work cannot route back to its product epic. Fold scans distinguish
prerequisites from proposed merges and retain approval/requirement boundaries. Pending spec
changes veto epic closure. Decomposition follows coherent deliverables, not file counts or
copied histories. No new config keys, review rounds or mandatory provider scans.
See [the recheck and client transfer report](../../docs/audits/2026-09-29-notion-dev-genericity.md).

## 0.45.0

**Generic convergence.**

0.44.0's convergence rules carried one project type's shape; every project-specific part is now a
`convergence` config value or a project file, with a neutral fallback. The design review reads the
project's failure-mode classes (`failureModeClasses` or `failureModeReference`); PR-body figures
use the project's `figureUnits` and accept a `(spec: …)` citation for specified parameters;
filing criterion 3 is measured by `workflow.py changed-lines`, excluding `generatedPaths`; a
follow-up's destination is computed from its labels (`destinations`, then meta-work →
`metaDestination`, then `blocks_goal`), so a finding that gates a launch keeps a parent; and the
brief budget also counts against `knowledge.retrieveBudget` (`briefRetrieveShare`). New generic
mechanisms: declared fold targets are checked at intake (`workflow.py fold-scan`), follow-ups
carry `surface`, `Blocked by` and `lands_with`, and a `Re-scope pending` thread written on a spec
or decision change triggers the re-scope pass. Release vocabulary covers deployments and
internal consumers. See [scope](references/scope.md). Savings stay unmeasured.

## 0.44.0

**Epic convergence.**

Small epics stop expanding. A brief's `## Goal` may carry a `Done when:` list; when its ticket
items hold the epic is goal-complete (`knowledge.py epic-goal`), `## Next` stops recommending
children and the open ones are offered as one user-confirmed re-home batch. An `external:`
condition (a sign-off, a release) is recorded but never holds the epic short of `Implemented`:
a merge is not a deployment. Every filed follow-up states
`blocks_goal`; non-goal work goes to `convergence.nonGoalDestination` (default backlog), not the
epic. `judge-findings` refuses filing a ticket's own gap, a sibling instance, docs of changed
code or same-epic rework, and requires a real size threshold for "too large". Follow-ups
separate cited verified facts from premises and hypotheses, and a run checks each premise
(`runtime.py premises`) before planning, stopping on a moot ticket. A follow-up rate above the
threshold turns next-task into a re-scope recommendation. PR-body figures cite an artifact or
fail rendering, a claim rewritten twice cannot be rewritten a third time, briefs carry a
release-obligation ledger and a line budget, and claim-only start refreshes no longer commit.
The evaluation fixture gains a sibling defect a one-site fix misses. See
[scope](references/scope.md). Savings are unmeasured until the next three epics are compared.

## 0.43.0

**Execution and convergence.**

The live two-client investigation drove portable UTF-8 follow-up files, a producer-status
check-and-commit gate for knowledge, immediate consumption of ready worker results, and a
clean-baseline mutation preflight. Typed delta preparation checks a current correction
worksheet before spending another review: retired claims are searched across tracked files
and current PR/source inputs, with explicit justification for retained occurrences.
Stage guides route existing contracts; long approval stops offer an evidence-preserving
fresh-conversation handoff. Existing budgets, independent review and freshness checks remain.
Already-created pages with a text discrepancy have a narrow, user-authorized non-replay
recovery path; ordinary receipt matching is unchanged. No client-specific rules or provider
credentials are added. Live token/time savings still require the next real-ticket run.

## 0.42.1

**Review boundary repairs.**

- Schema-5 completeness requires typed inputs at raw runtime dispatch and at merge, not
  only in the workflow wrapper. Older untyped schema-5 reviews need a current typed review;
  existing history and budgets are retained. Schema-1–4 compatibility is unchanged.
- Correction approval can explicitly name obsolete inputs with `budget-request --remove-input`.
  Dispatch must remove exactly that approved set; prior snapshots remain available for review.
  Mandatory inputs and sources still in the current typed manifest cannot be removed.

These are correctness repairs, not measured token or runtime savings.

## 0.42.0

**Scoped lifecycle and current review evidence.**

- `knowledge.py retrieval-plan` requests no sibling bodies for start/stop/record/create;
  selection checks candidates progressively and never calls unknown dependencies ready.
- `workflow.py resume-view` supports a fresh conversation using the original runtime,
  findings, budgets and recording journal. Ownership and approval do not transfer with text.
- `review-inputs` derives the current diff and reads the live PR through `gh`; Notion specs
  use actual host captures. `review-check` binds pre-merge freshness to the accepted worker.
- Named PR facts avoid positional corrections; optional numerical facts compute arithmetic
  while preserving population/window limitations. Review still checks the source and inference.
- Fully specified approved follow-ups use a scoped renderer and the existing ticket adapter,
  preserving provenance, deduplication, write-ahead journaling and readback without an interview.

No review/test budget reduction or client-specific paths. Windows Git Bash and Ubuntu WSL2 use
the same configured Python commands. Live token/time savings remain to be measured; offline
regressions establish retrieval/evidence behavior, not a promise of a sub-200K ticket.

## 0.41.0

**Complete review accounting and bounded recovery.**

- Compact indexes and lossless pages expose every finding; result-hash-bound dispositions
  precede acceptance, another review or merge. No more judging a clipped findings prefix.
- Contract 5 explicitly separates mandatory, advisory and unknown findings. Independently
  classified advisory-only results can pass without cosmetic full-review loops; requirement,
  claim, validation, freshness and correction gates remain mandatory. Old packets keep their contracts.
- Exhausted review budgets do not reset on `finalize`. One extra bounded correction review
  requires a fresh actual user approval, scoped to the current run/head/inputs. Attempts and
  authorization evidence remain durable. See `references/review-accounting.md`.

## 0.40.0

**Review convergence and recording recovery.**

- `workflow.py review-prepare` verifies the committed revision before dispatching full/delta
  review. Declare generated reports with `verify.steps[].outputs` or `--output STEP=PATH`;
  reviewers cite immutable archives with revision/command provenance, not mutable coverage files.
- `record-reconcile` binds an already-landed Notion write to its actual call and fresh readback.
  Narrow serialization differences can be reconciled without undoing/replaying provider writes;
  Notion reformatting requires an explicit adapter judgment. Ambiguous outcomes still stop.
- Delta review reuses applicable evidence; empirical claims reference measured results rather
  than repeating speculative test histories. Required validation/review remains intact.
- Ticket recording omits duplicate requirement paragraphs. Knowledge uses accepted deltas;
  complete reviewed follow-ups avoid a second proxy interview; epic recording labels unexamined
  dependencies pending rather than fetching every sibling. Selection still verifies candidates live.

These changes address observed workflow failures; real-ticket token/time savings remain unmeasured.
Both native Windows Git Bash and Ubuntu/WSL2 use the same configured-interpreter commands.

## 0.39.0

**Scoped execution.**

Delta packets include exact changed-input diffs. Worker packets supply submission skeletons,
publication commands and canonical result locations, with an explicit host-return route when
worker report writes are prohibited. Scoped consume/result views avoid global-state discovery.
PR bodies render from stable implementation facts; review status stays in its canonical result.
Common ticket recording derives mapped status, exact AC ticks and resolution sections from
accepted evidence and real live captures. Other host writes accept flat recipes through the
same journal. No provider credentials, new agents or weaker merge gates. Existing packets and
resumptions retain their contracts. See [recording commands](references/boundaries.md).
Sanitized failure-shape regressions cover these mechanisms; live token/time savings remain
unmeasured until the next real ticket. Native Windows Git Bash and Ubuntu/WSL2 are both required.

## 0.38.0

**Deterministic boundaries.**

New lean invocations use schema 5: actual Claude Code tool exchanges supply full-ticket
captures; accepted worker IDs supply recording facts; scoped recording operations bind host
calls or run explicitly planned local hooks after journaling. New delta workers can reference
unchanged judgments instead of reauthoring a complete report. Existing schema 1–4 runs and
already-prepared contracts keep their protocols and budgets. See
[`references/boundaries.md`](references/boundaries.md) for commands, trust boundaries and
measurement. These mechanisms are regression-tested, not a claim of measured live savings.

## 0.37.0

**Efficient handoffs.**

The lean architecture stays intact. New contracts use structured correction verdicts, preserve
resolved evidence before deltas, inherit unchanged named inputs, and carry independently reviewed
corrections at unchanged code/dependencies. New invocations require a full authoritative Notion
fetch receipt immediately before merge; this is host-captured evidence, not provider attestation
(`blocked` on the provider).

Knowledge, epic and ticket skills load operation-specific references. `next-task` selects from
the brief/live children before ticket-scoped knowledge retrieval. Recording deduplicates frozen
evidence, carries canonical accepted claims, declares independently recoverable writes, and uses
one outcome/validated-completion interface. No additional agent or review stage is introduced.
Existing invocations/packets retain their contracts. See [handoff design and measurement](references/handoffs.md).

## 0.36.1

**Lean workflow.**

Patch 0.36.1 closes three recording/review gaps: provider inputs consume frozen evidence,
new review contracts enforce claims/caveats/triage audits, and stable child operations inherit
their parent's completion policy. Already-dispatched workers retain their original contract.
No additional review stage is introduced; live-ticket token/time savings remain unmeasured.

`next-task → ticket → implementation/validation → review-and-merge → shared record`.
`finalize` resumes that same sequence at its first incomplete stage. 2.0.0 retired the
`--flow=superpowers|feature-dev` overrides and pre-schema-5 runs: each stops before any write,
and `workflow.py legacy-runs --project <repo>` lists unfinished ones for notion-dev 1.x to finish.

New workers receive a generated result contract; invalid output is repaired before publication.
Questions use durable runtime state, one waiter owns each worker, and safe yield permits host
delivery. Current-head verification receipts are shared across validation, review and closeout.
The reviewer returns both code-quality and whole-ticket requirement evidence; scoped deltas
reuse unaffected evidence. Two full/two delta attempts are enforced; unresolved mandatory work
still blocks merge. The lean external-review default is three rounds (explicit reviewsCap wins).

Recording uses immutable payloads and a journal: confirmed work skips, uncertain writes reconcile
before retry, and malformed reports never re-execute provider operations. Follow-up creation
instructions load only when filing/recovery requires them. No disposable client project is needed
to update; actual speed/token improvement must be measured on real tickets, not inferred from
instruction size or unit tests. See [runtime](references/runtime.md) and
[recording](references/record.md).

## 0.34.0

**Reliability fixes.**

Runtime state locks release on process death without stale-PID guessing, while live
holders remain protected. Terminal-sweep corrections receive an explicit hash-bound
code verdict from the already-budgeted independent completeness worker, including on
its first pass. No extra agent round or weaker requirement gate is introduced.
See [runtime protocol and legacy lock recovery](references/runtime.md).

## 0.33.0

**Review convergence and scoped handoffs.**

Review-and-merge stabilizes the base, version and mutating pre-merge checks before
completeness. Bounded independent correction reviews can reuse applicable evidence
after a small fix or late rebase; they still return every requirement verdict and
must stop for broad changes, stale inputs, or unresolved mandatory work. The runtime
limits correction attempts to two; the workflow retains its two-full-pass bound.

Workers receive a file-based context packet with frozen inputs instead of another
inline inventory. Implementation and whole-branch reviewers from both build flows
participate in the durable lifecycle; pending delivery cannot silently drop a reviewer.
`next-task` hands off artifact references and preserves resumed ticket state.

These are generic notion-dev changes, not client-project patches. Python 3.8+, the
configured interpreter, explicit Git Bash resolution on Windows, and Bash on Ubuntu
WSL2 remain supported. No check of external or live state, and no check following a
code or environment change, is served from a cache; a deterministic check may reuse
its successful output only on unchanged inputs. Actual token/time savings require a
measured Claude Code canary; this release does not claim the <200K target has already
been achieved. See [rollout and measurement](references/convergence.md).

## 0.32.0

**Runtime reliability and evidence.**

Ticket/finalize runs now retain per-invocation lifecycle state and timing under
`.claude/notion-dev/runtime/`. Background agents publish durable results; pending
delivery is not failure, and cancellation must be confirmed before recovery.
Mandatory prerequisites outside AC also gate readiness. Merge requires a consumed,
current independent completeness result with resolved evidence for every mandatory
requirement; degraded or stale checks stop with the work preserved.

The standard-library helpers `scripts/runtime.py` and `scripts/telemetry.py` use
`knowledge.python`. Verification records real exit status, a log hash and a toolchain
signature, and indexes every receipt with why it is or is not reusable now; reuse is an
explicit `--reuse`, never a silent cache, and a moved revision, an edited log or a
failure is always rerun. Evidence is recorded per requirement as each review result is
consumed, with the source files each receipt depends on, so a second review round reuses
what still applies instead of re-deriving it — the merge gate still requires every
mandatory requirement resolved with intact evidence. Raw JSONL telemetry separates cache
reads, cache creation, uncached input, output and peak context, correlates each child
log to its worker's role, and reports missing and unattributable logs as unknown rather
than absorbing them. See
[the runtime protocol](references/runtime.md). This changes notion-dev's gates.

## 0.20.0

**Worktree container.**
**Changed in 0.20.0.** Before that, worktrees were created directly under the repository's parent directory, with no container — which made cleanup's "remove the worktrees parent directory" step name the directory holding the primary checkout, so it could never succeed. If you have a worktree from an in-flight pre-0.20 run, it is at the old path (`<parent-of-repo>/<prefix>`); finish or remove it by hand (`git worktree remove <path>`), since `/notion-dev:finalize` now resolves the new location.

## 0.13.0

> **Upgrading to `0.13.0`: skim epics that close soon after the upgrade.**
> Before this version, declining a follow-up at the filing prompt recorded a `SKIPPED` entry that blocked the Epic's closure **permanently** — one decline and the Epic could never reach `Implemented`. That is the bug this release fixes: a decline is now a recorded **drop**, and a drop does not block.
>
> The consequence on existing data: an Epic that was stuck behind such a decline will close on its next resolution — including one where the declined item was *genuine outstanding work* someone meant to come back to. Nothing is lost, but nothing is tracked either: that work exists only as a line in the Epic's `## Resolution Log`, never as a ticket.
>
> Both the new `**Follow-ups dropped**` wording and the pre-`0.13.0` `**Follow-ups skipped**` wording are parsed, so older Epics recover normally. To catch anything worth reviving, read the follow-up lines in any Epic that closes shortly after you upgrade, and file what still matters.
