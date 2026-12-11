# notion-dev 2 — Carlos, phase sessions, and a knowledge lifecycle

Date: 2026-12-05. Baseline: notion-dev 1.0.0 (`e509dff`), quick-dev 0.15.2.
Status: approved design, decision by decision, in one maintainer session.

## 1. Intent

The owner develops alone on two client projects with notion-dev: **BTC-Gateway**
(`~/win-home/dev/playza/BTC-Gateway`, Windows-native Claude Code via Git Bash, customer Talles,
email) and **LAST** (`~/dev/oinc/LAST/smart-contracts-foundry`, WSL 2 Ubuntu, CEO Saar, Slack).
They want one plugin that is the way they work on a project — not a ticket executor they route
around. Today the plugin is bypassed (BTC merged 18 of 44 November PRs and 14 of 15 December PRs
without a ticket, including fund-path product fixes in release-readiness rounds 2–7, #171–177),
projects grow parallel solutions (BTC's Karlos agent and `/release` writing `knowledge/` directly;
LAST's 1,476-line `mirror.py` and Slack allowlist; both CLAUDE.md files patching plugin behaviour
in "Scope and Decomposition" sections), and runs are context-expensive.

Root causes found (evidence in §3):

1. The only unit of work is a Notion ticket and the only door a slash command; sessions start as
   conversations, so conversational, exploratory and internal work never enters.
2. Nothing owns "the project" above tickets (stakeholders, commitments, priorities, sources), so
   each project filled the gap differently — duplication and competing sources of truth.
3. Process weight is fixed per entry point, not per risk.
4. Long multi-ticket sessions, model wake-ups, and Opus-everywhere dominate cost; instruction
   weight (half of it legacy) is secondary but real.
5. The knowledge bundle has no completion state, so it grows and truncates its own retrieves.

## 2. Goals, non-goals, anti-goals

**Goals.** One entry point (Carlos) for all work on a project, including noticing new facts and getting them into the bundle on the owner's yes; one owner per kind of information;
process proportional to what a change touches; every unit of work in a fresh, focused session that
returns a small structured result; the cheapest model that holds quality per role; a bundle that
stays current and small without manual cleanup; project specifics as data and declared extensions,
not forks or CLAUDE.md patches; both platforms unchanged.

**Non-goals.** Per-project plugins. A plugin for projects without code (owner: none expected).
BC-Gateway. Fable in defaults. Cross-machine session dispatch. A second ticket system.

**Anti-goals** (fail even if it works): Carlos implementing work in his own context; any store with
two writers; a project needing to edit plugin files or copy plugin rules into CLAUDE.md; savings
quoted as results before they are measured; history loaded into routine sessions.

## 3. Constraints and measured baseline

Constraints: every instruction runs unchanged on WSL 2 Ubuntu and Windows Git Bash (repo
CLAUDE.md, "Both platforms"); `knowledge.python` key, never literal `python3`; LF output;
harness rules of `scripts/lib/assert.sh`; one version bump per PR; owner on Claude Max (`claude
--bg` sessions bill the plan; `claude -p` in WSL bills `ANTHROPIC_API_KEY` — never use it).

Claude Code facts (docs, verified 2026-12-05): plugin agents support `model`, `effort`, `tools`,
`skills`, `memory`, `omitClaudeMd`, `maxTurns`, `autoCompactWindow`; they **ignore** `hooks`,
`mcpServers`, `permissionMode`, `initialPrompt` — ship hooks in the plugin's `hooks/hooks.json`
(hooks receive the agent name as `agent_type`). `claude --agent <name>` runs the main session as an
agent; `omitClaudeMd` is ignored there. The `agent` settings key sets a default main-session agent.
`claude --model`, `--effort` exist. Background-session facts are in
`docs/superpowers/specs/2026-11-03-epic-coordinator-design.md` facts 3–13 (WSL and Windows, 8/8).

Baseline (measured on BTC 1.0.0 tickets STO-206/STO-208, 2026-11-08, real usage fields):

| Measure | Value |
|---|---|
| Session shape | 12+ tickets in one 36-day session, 16 compactions |
| Context carried from earlier tickets | 27–32% of each ticket's input |
| STO-208 | 286M input tokens, peak 943k context, 582 requests |
| Wake-driven requests (STO-208) | 490 of 582 triggered by background notifications |
| Review | 147 review subagents = 834M = 43% of the session's Opus input; STO-208 review+merge 53% of main thread |
| Recording (STO-206) | 41% of the ticket, run at 470–600k context |
| Models | 99.5% Opus input; no dispatch names a model |
| Instruction load, ticket default path | ~264 KB (~66k tok, estimate); 3–4% of input by attribution |
| Coordinator handoff | the only saved report fails `report-view` (BOM + drifted CLOSEOUT) → 8 problems |
| Karlos status report | Sonnet, 6 requests, 450k input, 65k floor |

Knowledge (measured, `iwe` 0.19.1): with `-k` the `--lexical` seed only ranks inside the key set;
a title sharing no term with the brief returns **0 bytes, exit 0** — no epic context, no degrade
(`skills/knowledge/references/retrieve.md:38-39`; the "root is never trimmed" claim at :41 is
false). Every BTC epic retrieve is truncated at 8000 (STO-142 1/18 docs). `--filter` applies to
seeds, not reference expansions. Backlinks are 6.7–8.3% of retrieve bytes; `index.md`/`log.md`
add one per concept. BTC tracked bundle 379K→1,097K (Sep→Dec), `log.md` 165 KB out of date order;
73 ticket concepts, 5/6 closed epics and met commitments all `stable`; LAST tombstones 74 KB (27%).
`iwe` ignores dot-directories.

## 4. Decisions (all approved)

| # | Decision | Alternatives rejected | Why |
|---|---|---|---|
| D1 | **One plugin, layered**: Carlos front door → work lanes → project memory → runtime | two plugins (PM + dev); Carlos project-local | never installed apart; boundary between plugins is where truth conflicts; local Carlos duplicates per project |
| D2 | **One owner per kind of information, pointers elsewhere; derived state computed** | everything in bundle; Notion as hub | copies drift (stale `released: no` in 4 BTC epics); Notion MCP least reliable |
| D3 | **Carlos is the single "what next" authority and dispatcher**; work runs in fresh background sessions; `run-epic` folds into Carlos; one unit per yes by default, batch on explicit approval | advisor only; dispatcher without coordinator | one authority; run-epic's purpose was handing off between-ticket judgment |
| D4 | **Four lanes by what a change touches**, all tracked in Notion | everything full ticket; untracked lane | ceremony matched to risk; Carlos stays sighted |
| D5 | **One fresh session per phase** (build → review+merge → record) + checked handoff, escalation, measurement | session per ticket; ticket + split recording | review and recording ran at 300–900k context |
| D6 | **Model and effort by role** (table §5.6); Fable out of defaults | Opus everywhere | 99.5% Opus; review structure |
| D7 | **Active + archive tiers; completion archives; automatic consolidation at epic close**; retroactive one-time migration per client | delete history; status-only | iwe filter leaks via expansion; history stays reachable |
| D8 | **Mechanism in plugin; project = data + settings + policy file + declared extensions**; connectors Gmail, Docs, Drive (gws), Slack, Notion | per-project copies | duplication; CLAUDE.md patches |
| D9 | **Onboarding = discover, draft, correct**; unknowns surface lazily | full interview; learn-as-you-go | owner's time on correcting, not dictating |
| D10 | **Slim to per-phase budgets; scripts for deterministic prose; retire legacy flows and quick-dev** | keep legacy; keep quick-dev | 406 KB legacy, 5 forks, unused flows |
| D11 | **1.0.1 retrieve fix now; 2.0 engine → 2.1 knowledge → 2.2 Carlos; BTC pilots, LAST dry-runs first** | big bang | each release gated by a measured run |

## 5. Design

### 5.1 Layers

```
Carlos (agent, main session)          — status, priorities, stakeholders, dispatch, judgment
  └ lanes: product · internal · exploration · runbook
      └ phase sessions (claude --bg): build → review+merge → record
          └ project memory: Notion (state) · git (shipped) · bundle (learned) · channels (said)
              └ runtime: scripts (stdlib Python), locks, worktrees, results, waits
```

### 5.2 Information ownership (D2)

| Kind | Sole owner | Writer | Others hold |
|---|---|---|---|
| Ticket state, membership, `Blocked by` | Notion | phase sessions, runbooks via result | IDs |
| What merged / shipped | git, tags, CI | merges, `/release` tags | SHAs, tag names |
| What was said | the channel (mail, Slack, Docs, Notion pages) | — | permalink / message id; verbatim quote only for decisive messages on channels that lose history |
| What was learned: decisions, components, gotchas, stakeholder profiles, commitments (with source pointer), project policy | knowledge bundle | the single write path (`capture`, `new-info`, consolidation) | links |
| Reminders, waits, cursors, last report | Carlos state (state branch) | Carlos | — |
| Release ledger, "released: no", epic progress | **computed** from git tags + Notion | script | — |

Nothing else writes `knowledge/`. `/release` Step 10 and `/maintain` Step 13 return facts in their
result; the record step writes them.

### 5.3 Carlos (D3, D8)

*Status (2026-12-11): shipped as notion-dev 3.1.0 (the "2.2" of D11 became 3.1 after 2.1 and 3.0
took other contents). In 3.1.0: the agent, state, due hook, write guard, `carlos.sources[]`
config, new-info proposals and one-unit launches. Not in 3.1.0: absorbing the coordinator's settle
and judgment loop, batch approval and the Opus-advisor delegation as code (the agent asks an
Opus subagent in prose). Project sources are config-declared read commands, not per-source skills.*

Ships as plugin agent `notion-dev:carlos`, run with `claude --agent notion-dev:carlos` (the
project may set it as the default `agent`). Model Sonnet, effort medium; an Opus advisor subagent
(effort high) for prioritisation trade-offs, outcome judgment when a deterministic check fails,
risk and architecture questions.

Generic in the plugin: role, report format (BTC's DUE/WAITING ON/CHANGED/NEXT/INCONSISTENCIES with
`[fact|inferred|rec]` tags is the starting template), source ranking mechanism, authority table,
reminders, state format, dispatch and judgment. Project-specific, read from the project: stakeholder
profiles (bundle), priority order and source allowlists (config), project policy (policy file).

Authority:

| Freely | With the owner's yes | Never |
|---|---|---|
| read every allowlisted source; keep state; draft messages; propose tickets; create internal/product tickets via create-task after a `file` judgment; launch one unit of work; propose a fact | launch a batch; send a message to a stakeholder; relay an approval into a running session; apply a proposed fact | edit code/config/tests; change a Notion Status itself; write `knowledge/` except through the write path; implement work in his own context |

Write guard: plugin `hooks/hooks.json` PreToolUse keyed on `agent_type == carlos` (frontmatter
hooks are ignored for plugin agents) — writes limited to his state dir and drafts dir.
State: `MEMORY.md` (BTC's sections: Follow-ups, Waiting on, Open items, Open questions, Cursors,
Last report) on a `carlos-state` branch worktree, synced by a stdlib script replacing
`karlos-state.js`; a SessionStart hook prints due follow-ups (replacing `karlos-due.js`).

New information (2026-12-09, owner's decision). Carlos is the one agent that identifies new facts
(a reply from a stakeholder, a deployment, a decision) while he reads his sources, so he writes them
into the bundle, but never by himself. For each fact he shows the owner the sentence, its source
(permalink, message id or commit) and the epics it probably touches, and asks. On a yes he launches
one fresh background session whose prompt is the `/notion-dev:new-info "<fact>" --epic <id>…`
line, plus `--non-interactive`: exactly the launch `run-epic` already makes, where the owner's yes
in front of the shown fact and source is the confirmation (`new-info`'s own Apply / Skip / Revise
gate does not run, so Carlos names the epics with `--epic` and the owner sees that scope in the
proposal). The command stays user-invoked. Several facts go in one prompt, as `new-info` already
takes. When no epic takes a fact, the bundle-only save keeps it. Carlos never proposes a fact he
inferred rather than found in a source, and he reads the run's result. `new-info` stays the write
path 5.2 names, so Carlos writes nothing to `knowledge/` himself; he holds the proposal until the
yes and records only a pointer to it in his state.

Dispatch: Carlos absorbs `run-epic`'s coordinator (`scripts/coordinator.py`: shim resolution on
Windows, `claude --bg` launch, resume-by-id after stop+rm, settle detection). Judgment between
units is deterministic first (merged, CI green on base, Notion done, follow-ups filed, recording
outcomes landed, workspace clean — all by script); the advisor is consulted only when a check fails.
Batch approval: the owner names the batch ("these three", "this epic until done or something needs
me"); Carlos stops only for approvals and escalations.

Ordering: one ranking, project-configured (BTC: customer-committed deliverables and their release →
dated promises → fund-loss/data-leak → epic Next → rest); dependency order inside an epic is a hard
constraint, not a priority. `next-task` executes Carlos's pick.

### 5.4 Lanes (D4)

Carlos classifies by what will change (paths and kind), partly deterministically from the
project's declared `highRiskPaths`.

| Lane | When | Process |
|---|---|---|
| product | changes product behaviour or touches high-risk paths | full: ticket (interview only when confidence is low), epic brief, build → review+merge → record phases |
| internal | tooling, CI, docs, ops scripts, dev box | Notion ticket typed `internal`, filed to `metaDestination`; no interview, no epic brief; one session build+review (light review), recording by script; capture only if something was learned |
| exploration | questions, investigation | fresh read-only session returning findings; promoted to a ticket when code is about to change, lane chosen by what will change (an adopt step takes over an existing branch) |
| runbook | `/release`, `/maintain`, other project commands | project command launched by Carlos; returns the standard result; facts recorded through the write path |

### 5.5 Sessions, results, parallel (D5)

- **Launch**: `claude --bg` with explicit `--model`/`--effort` per role, on the machine Carlos runs
  on (long batches: run Carlos on the dev box). Never `claude -p`, never a bypass flag.
- **Packet**: ticket id, lane, phase, approvals. The session fetches its own ticket and runs one
  retrieve; Carlos never pastes context.
- **Phases (product lane)**: build ends when the PR is open; review+merge resumes at the first
  incomplete review stage (today's `finalize` resume points); record runs mostly as scripts plus a
  small fresh session. Internal lane: build+review in one session, record by script.
- **Checked handoff**: build cannot end until a script verifies `context.md` has decisions and
  rejected-alternatives sections listing every non-obvious choice in the diff (the script checks
  section presence and non-emptiness; listing quality is the model's).
- **Escalation**: a finding that disputes a design choice resumes the build session by id for that
  question only.
- **Result**: a script writes JSON (~1 KB, UTF-8 without BOM, schema-versioned): `outcome`,
  `phase`, `ticket`, `pr`, `merge_sha`, `ci`, `followups[]`, `facts[]`, `blocked[]`,
  `approvals_needed[]`, `notes` (≤ 500 chars). Carlos reads only this. Replaces markdown
  `save-report` + `report-view` parsing.
- **Waiting**: a script blocks until the session's state changes and returns one line; no model
  polling (replaces 540 s wait slices and the 60 s `gh run list` loop).
- **Parallel**: tickets run together only with no `Blocked by` relation and disjoint declared
  `surface` plus project `hotFiles`; default concurrency 2; one worktree per ticket (exists);
  merges serialized by a merge-turn lock with rebase onto the latest base and re-verify before
  merge. Restores the rebase-at-merge-gate the README still promises.
- **When a session needs the owner** (owner's choice): short questions and approvals go through
  Carlos — the session stops with `questions[]`/`approvals_needed[]` in its result, Carlos asks in
  his session and resumes that session by id with the answers. For an open-ended exchange (a ticket
  interview, a design discussion) Carlos tells the owner which session to `claude attach` to; the
  owner talks to it directly and Carlos still reads only its final result. Before 2.2 the
  coordinator plays Carlos's relay role.
- **Measurement gate**: during the BTC field test compare review rounds and fix-induced findings
  against the historical review ledger; if quality drops, a per-project config switch merges review
  back into the build session.

### 5.6 Models and delegation (D6)

Criteria in order: script if deterministic → strongest model on the last gate before product code
merges → Opus for open-ended, Sonnet for bounded, Haiku for mechanical → escalate once on a signal
(low confidence, failed check), never retry on the same model → effort explicit per role.
In 2.0 a failure's remediation resumes on the next tier (`roles.escalate`: haiku → sonnet → opus,
then effort one step up to at most `high`; Fable is never escalated into), with no higher tier the
coordinator refuses and the owner decides, and a non-failure resume (`remediate --relay`: a
transient stop, a user decision, a declined approval, recording recovery) keeps the tier.

| Role | Model / effort |
|---|---|
| Carlos | Sonnet, medium |
| Carlos's advisor | Opus, high |
| Build, product lane | Opus, high |
| Build, internal lane | Sonnet, high |
| Independent review, product | Opus, high |
| Independent review, internal | Sonnet, high |
| Fixing review findings | same as the lane's build |
| Record | Sonnet, medium |
| Exploration | Opus, high |
| Scouts, Notion summarisation | Haiku |
| Fact-evidence checks | Sonnet |

Overrides per project in config (`models.<role>`). Review workers become plugin agents with fixed
model/effort/tools, `omitClaudeMd: true`, and a packet; findings go to a file and the session sees
counts by severity. `reviewsCap` revisited per project (BTC has 15; default 3).

### 5.7 Knowledge lifecycle (D7)

- **Retrieve** (1.0.1): no `--lexical` with `-k` on the epic-root retrieve; `--backlinks false`;
  `index.md`/`log.md` excluded from the export; an empty or truncated result is a failure taking
  the degrade path and an issue signature. The invocation moves from prose into `knowledge.py`.
- **States**: `stable` → `archived` (completion: ticket merged, epic closed, commitment met,
  release superseded, decision superseded). Archive = `knowledge/.archive/` (ignored by iwe).
  Active concepts refer to archived ones in plain text, never links; a script rewrites links at
  archive time. A separate on-demand history lookup runs iwe against `.archive/`.
- **No per-ticket concepts**; ticket learnings go to component/decision/gotcha concepts.
- **Current truth**: capture rewrites the statement; no `## Updates` sections; history in git.
- **`log.md` retired** (git commit messages are the log; capture idempotency via `git log --grep`);
  **`index.md` generated** from frontmatter.
- **check**: fails when an open epic's retrieve would truncate; rejects `file:line` anchors.
- **Every merge passes the record step** (all lanes), so `applies_to` re-checks never skip a PR.
- **Consolidation**: at epic close, a Sonnet pass over concepts the epic touched merges near
  duplicates, rewrites to current truth and archives history; applied automatically as a normal
  knowledge commit; Carlos lists the changes in his next report. Semantic, not BM25 (`iwe stats
  similarity -t 0.8` finds 0 pairs in both bundles).
- **Retroactive**: once per client, the same rules over the whole bundle, as one PR with a summary.

### 5.8 Shared vs project-local (D8)

| What | Where | Examples |
|---|---|---|
| mechanism | plugin | Carlos, lanes, sessions, review, record, knowledge engine, model defaults, connectors |
| who/what the project is | bundle | `stakeholder/*` (role, authority, background, channel, how to present), commitments, decisions |
| machine-read settings | `.claude/notion-dev.config.json` | Notion ids, verify steps, `highRiskPaths`, `hotFiles`, source allowlists, `models`, priority order, `reviewsCap` |
| prose policy | one project policy file, loaded only by steps that use it | failure-mode classes, "stop and ask <stakeholder> on a contract gap", domain filing rules |
| project code | repo `.claude/` | runbooks, `security-gate`, edit hooks |

- Rules both CLAUDE.md files state become plugin defaults (figures cite an artifact; meta routing;
  release obligations as a computed view; ask the owning stakeholder on a spec gap; independent
  review seats as fresh agents); both "Scope and Decomposition" sections are deleted.
- CLAUDE.md keeps only what every session needs; coding rules move to path-scoped `.claude/rules/`.
- Extension contract: runbooks return the standard result; pre-merge checks return PASS/FAIL plus a
  findings file in the plugin's format and read config via a script (not `sed`); connectors return
  items `{id, date, from, to, text, permalink}`; project code never writes `knowledge/` or a Notion
  status.
- Connectors: Gmail, Google Docs, Google Drive through the `gws` CLI (both platforms); Slack
  through the official Slack plugin's MCP; Notion pages through the Notion MCP (read live, cite by
  URL — LAST's `.mirror/` goes). Each project's config allowlists what Carlos may read; credentials
  stay per user. Decisive verbatim quotes (LAST `.record/`) remain allowed for channels that lose
  history.
- Updates touch project data only through versioned migrations; reconfigure preserves keys.

### 5.9 Onboarding and updates (D9)

`/notion-dev:init` = deterministic setup (platform, python, iwe, Notion discovery, verify steps from
Makefile/package.json/CI) + Carlos onboarding: discover (remotes, collaborators, Notion epics,
CLAUDE.md, bundle, existing PM agent, correspondents and channels with frequency, linked docs) →
draft (stakeholders, sources, priorities, risks, lanes) → ask only what discovery could not answer →
owner corrects the draft once → write config, stakeholder concepts, policy file, Carlos state.
Unknowns become Carlos open questions raised when first relevant. Re-running `init` re-checks only
changes. A new person in an allowlisted channel becomes an open question, never an automatic
profile. A SessionStart check compares the installed plugin version with the project's recorded one,
runs versioned migrations, and Carlos reports what changed; it replaces BTC's `plugin-pin.js` and
both CI tarball pins (CI fetches the recorded version).

### 5.10 Slimming (D10)

- Per-phase instruction budgets, enforced by a harness that measures the whole load chain a phase
  reads (not entry files). The first figures here (build ≤ 60 KB, review ≤ 40 KB, record ≤ 30 KB)
  were unmeasured estimates: measured, the chains were 205,630 / 120,923 / 135,308 B. On
  2026-12-06 the owner chose one targeted slimming of the files every phase loads whole (a short
  phase-closeout reference, a config reference reduced to what `notion_config.py` cannot apply,
  ticket-system reads scoped to the operation's router row, `refreshEpicTasks` split out of the
  creation manual), then a **measured ratchet**: caps are the post-slimming totals rounded up to
  the next 1,024 B — build ≤ 195,584 B, review ≤ 109,568 B, record ≤ 148,480 B
  (`scripts/verify-load-budget.sh`) — raised only with a stated reason in the PR. The scoping
  made the chain count the operation references each phase reads (`fetch-ticket.md`,
  `write-ops.md`, `list-children.md`, `refresh-tasks.md`), which it had missed, so the locked
  totals are honest rather than lower than the estimates. Carlos ≤ 30 KB stays an estimate until Carlos ships (2.2).
- Scripts replace: issue-log writing, Notion config resolution, brief start refresh, session-closeout
  enumeration (judgment stays), pre-merge gate and GitHub API steps, the lock/pull wrapper, init
  discovery, all polling.
- Rare paths to references (init existing-database branch, create-task mission path, new-info
  `--pr`/`--route`) and README history prose (~27 KB) to `CHANGELOG.md`: **dropped from 2.0**
  (2026-12-06). Those files are in no phase session's load chain, so moving text out of them saves
  no measured byte; the per-phase caps above are the measured ratchet the owner chose instead.
- Repeated caveats stated once in one runtime reference; stale claims fixed (new-info
  preconditions, ~33 "Phase N" pointers).
- Retired: `references/legacy/`, `flow-triage`, `plan-review`, `local-code-review`,
  `--flow=superpowers|feature-dev`, pre-schema-5 resume paths, `next-task`'s legacy copy, the
  `run-epic` command (folded into Carlos in 2.2; see §5.11), and the **quick-dev plugin** (its `review-and-merge`
  and `session-closeout` become repo-local maintainer skills; `verify-mirror.sh` and the repo
  CLAUDE.md mirror/both-plugins rules change accordingly).

### 5.11 Before Carlos exists (2.0, 2.1) — builder-check answer, maintainer's call

The dispatch layer is built once, in 2.0, inside `scripts/coordinator.py`; 2.2 hands it to Carlos.
Until then `run-epic` stays (retired in 2.2, not 2.0) and is extended to chain the three phase
sessions per ticket and read the JSON result. In 2.0 the coordinator launches units of a confirmed
epic only; a backlog ticket runs inline via `/notion-dev:ticket <key>` (one session, on the
session's model). Per-role launch for epic-less tickets moves to 2.1, with the Carlos front door
(amended 2026-12-06 at the final 2.0 review). In 2.0 the lane is computed at intake from the ticket type and the
project's `highRiskPaths` (product if any predicted path matches), with an explicit `--lane` override.
Approvals keep `run-epic`'s relay. Nothing built for 2.0 is thrown away in 2.2.

### 5.12 Merges outside any lane — builder-check answer, maintainer's call

Every record step, and every Carlos status report, runs a catch-up script: merges on the base since
the last recorded merge that have no record get the `applies_to` re-check and knowledge capture
automatically; a merge with no Notion ticket is reported (Carlos: under INCONSISTENCIES, with a
proposed retroactive `internal` ticket the owner approves). This keeps the bundle current even when
work bypasses the plugin, and makes "PRs merged without a ticket" a counted, visible number.

## 6. Delivery (D11)

| Release | Contents | Gate before the next |
|---|---|---|
| **1.0.1** | retrieve fix (§5.7 first bullet) | ships alone: live client bug |
| **2.0.0** | lanes, phase sessions, checked handoff, escalation, JSON result, script waits, parallel safety, models by role, review agents, slimming, retirements | dry-run on LAST, then BTC field test |
| **2.1.0** | knowledge lifecycle incl. retroactive migration | dry-run LAST, then BTC |
| **2.2.0** | Carlos (incl. proposing facts, applied on the owner's yes), connectors, onboarding, dispatch/judgment (run-epic folded in) | dry-run LAST, then BTC |

Each release is measured against §3 on the pilot: input per ticket, Opus share, review rounds,
fix-induced findings, truncated retrieves, PRs merged without a ticket. Estimates in this document
(≈30% from fresh tickets, 30–40% more on long review loops from phases, 15–20% from model routing,
bundle ≈1.1 MB → ≈0.55 MB) are hypotheses, not results; re-measure at each merge gate.

**Dry-run** means real runs on real, low-stakes tickets in the current LAST repo and its Notion
(owner's choice), not a no-write mode. That repo is obsolete — LAST is being re-specified and will
restart as a new project that gets the plugin through normal onboarding later — so it is a safe
proving ground, not a client to maintain. Proposed dry-run tickets, typed `internal` or kept small,
under one "notion-dev 2 dry run" epic so the team can tell them apart:

| Release | Ticket | Exercises |
|---|---|---|
| 2.0 | Repoint `scripts/knowledge/check.sh:16` and `.github/workflows/knowledge-check.yml:37` off the stale `notion-dev-v0.26.0` pin | internal lane, one session, scripted record |
| 2.0 | A NatSpec correction on one `src/` contract function | product lane (high-risk path), three phase sessions, `security-gate` on the extension contract, escalation path |
| 2.0 | Run the first two concurrently | parallel compatibility check, merge-turn lock, rebase and re-verify |
| 2.1 | Retroactive lifecycle migration of LAST's bundle (tombstones, Updates, `log.md`) | migration PR, archive tier, budget check |
| 2.2 | Exploration: why worktree builds hang (`lib/` submodules uninitialised, issue-log `unexpected:worktree-submodules-uninitialized`) → promoted to a fix | exploration lane, promotion, lane choice by what changes |
| 2.2 | Carlos onboarding on LAST (Saar, Slack, non-technical presentation) and one status report | discovery and draft, Slack connector and allowlist, stakeholder profile |

The exploration ticket moved to the 2.2 gate (2026-12-06): the exploration lane ships with 2.2,
so the 2.0 LAST dry-run uses the three remaining 2.0 rows. Part C of the plan sets LAST's
`convergence.metaDestination` to `epic:<dry-run epic>`, so internal tickets the run files land
inside the dry-run epic.

The new LAST project's onboarding may read the old repo's active knowledge as a discovery source
(a path to a predecessor bundle; no new mechanism beyond reading another `knowledge/` dir).

Client move-over: one PR per client per release. For the old LAST repo this is dry-run cleanup only. BTC 2.2.0 removes the local Karlos
(`.claude/agents/project-manager.md`, `scripts/claude/karlos-*.js`, the `karlos-due` SessionStart
hook, `.gitignore` entries, CLAUDE.md routing line) after migrating his `MEMORY.md` into Carlos's
state. LAST loses `scripts/knowledge/mirror.py`, `check.sh`'s gate, `.okf/sources.yaml` (becomes
connector config), stale v0.26.0 pins. Both lose "Scope and Decomposition"; `security-gate` adopts
the extension contract. Before 2.0 lands on a client, its move-over checks no legacy-schema run is
in progress.

## 7. Left to the builder

PR breakdown within each release (one PR per release unless a technical dependency forces more);
exact JSON and config schemas; script names and module layout; harness design per repo rules;
how the archive history lookup is exposed; Carlos's report wording; the default `metaDestination`
for internal tickets when a project has none; whether the `agent` settings key also captures
`claude --bg` launches (verify; Carlos must launch phase sessions with an explicit non-Carlos agent
or none); the `memory` directory a plugin agent gets and how the state branch maps to it.

## 8. Risks

- Phase handoff loses tacit reasoning (mitigated: checked handoff, escalation, measurement switch).
- `claude --bg` behaviour on Windows beyond the measured 8 checks; resume-by-id timing (wait for
  pid exit after `claude stop`).
- Consolidation merges wrongly (mitigated: commits, archive is reversible, Carlos reports).
- Notion MCP failures on large epics (LAST logged 5): judgment reads must tolerate partial reads.
- Breaking 2.0 while BTC is customer-active: pilot only with non-urgent tickets; LAST dry-run first.
- Dry-run tickets in LAST's shared Notion are visible to the team (accepted by the owner).
