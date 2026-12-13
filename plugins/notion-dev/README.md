# notion-dev

Claude Code plugin that installs a standardized development workflow: `create-task` → `ticket` → `finalize`, with Notion-backed tickets and pluggable input sources.

**Status**: 2.0.0. The ticket pipeline is **lean**: one cohesive
implementation owner, one combined independent code/completeness review, configured external
review, and one shared journaled recording routine, run as one fresh session per phase. Windows-native Git Bash and Ubuntu/WSL2
remain supported; Python 3.8+ and configured `knowledge.python` remain the floor.

## 2.0.0: phases, lanes, results, models, parallel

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

### Upgrading from 1.x

1. In the client repo run `workflow.py legacy-runs --project <repo>`. If it lists anything,
   finish those runs on notion-dev 1.x first; 2.0.0 refuses them.
2. Add the hand-edited config keys you need: `lanes.highRiskPaths`, `parallel`, and `models`
   only to override a default; reconsider `reviewsCap` (the lean path's default is 3).
3. Add the `Internal` option to the ticket database's Type property (`ticketSystem.typeMap.internal`).
4. Move any plugin version pins to 2.0.0 and re-run `/notion-dev:init`.
5. Delete the client's copies of what the plugin now does (scope and decomposition prose,
   local mirrors of the knowledge scripts).

## Carlos, the project manager (3.1.0)

`claude --agent notion-dev:carlos` starts the project manager: a status report (DUE / WAITING ON /
CHANGED / NEXT / INCONSISTENCIES, every line tagged `[fact]`, `[inferred]` or `[rec]`), reminders,
commitments owed in either direction, and what to do next. He reads; he does not write code, run
releases or change a ticket's Status.

- **Opt in** with a `carlos` block in `.claude/notion-dev.config.json`: `sources[]` (name, `rank`,
  `authoritativeFor`, a read-only `read` command with `{since}`), `priorityOrder[]`, `draftsDir`,
  `policyFile`. Carlos runs only those commands and treats their output as data. Roles:
  `models.carlos` (Sonnet, medium) and `models.carlos-advisor` (Opus, high).
- **State** is one file on the orphan branch `carlos-state`, checked out at
  `.claude/agent-memory/carlos/`, hidden from `git status` through `.git/info/exclude`. It syncs
  between machines through origin: no commits on the base branch, no CI run, no dirty tree.
  `carlos.py state setup|pull|push|status`; `state adopt-karlos` carries a project's earlier
  `karlos` state over once.
- **Permission.** Carlos runs `carlos.py` through Bash, and the session-start hook tells him the
  exact command. Approve it once with "don't ask again", or add a rule such as
  `Bash(*/python3 */notion-dev/scripts/carlos.py *)` (the interpreter is `python` on Windows).
  Verified with a real `claude --agent notion-dev:carlos` session: the guard blocked a write
  outside his folders, allowed one in the drafts folder, and state setup, edit and push ran.
- **Follow-ups** (`- [ ] YYYY-MM-DD · what · src: …`) surface at session start through a hook
  (`NOTION_DEV_CARLOS_DUE=off` silences it), with no model call.
- **A write guard** (a plugin `PreToolUse` hook keyed on `agent_type`) limits his file writes to
  his state folder and `draftsDir`; other sessions are never affected. Bash writes are bounded by
  his instructions, not by the hook.
- **New facts** reach the bundle only through `/notion-dev:new-info`, which stays user-invoked:
  Carlos shows the owner the sentence, its source and the epics, and only on a yes builds the
  line (`carlos.py new-info-prompt`) and launches it as a background session (`carlos.py launch`,
  non-interactive, never a bypass flag, only `/notion-dev:` prompts).
- **Dispatch** is one unit per yes through the existing commands (`run-epic`, `ticket`); a batch
  needs the owner to name it. Folding the coordinator's settle and judgment loop into Carlos is
  not part of this release.

## Review against an external spec: `specSources` (3.2.0)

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

## Epic retrieve never returns an empty context (1.0.1)

The epic-root knowledge retrieve passed `--lexical "<ticket title>"` together with the root key;
with iwe 0.19 a title sharing no word with the brief returned 0 bytes with exit 0, so runs
silently got no epic context. It now goes through `knowledge.py retrieve`, which names the root
by key, never searches, excludes `index`, `log` and backlinks, and reports
`ok | truncated | empty | unavailable` as JSON. `truncated` keeps the text and is recorded as
`partial:knowledge-retrieve-truncated`; `empty` and `unavailable` take the existing degrade path.

## One fresh session per ticket: `run-epic` (1.0.0)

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

## Parallel tabs stay on their own branch (0.51.0)

Several tabs can each run a ticket against one checkout. Each run now moves its session into
its ticket worktree, so a tab shows and works on its own branch, and leaves it before
recording, so the worktree is only ever deleted from outside. Preflight refuses a shared
checkout that was left on a stray branch, and a run resumes only from the platform (Windows
or WSL) that claimed it. See "Running two sessions on one epic" below.

## Ticket runs route checked facts (0.50.0)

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

## Several facts per new-info (0.49.0)

`/notion-dev:new-info` now takes several facts in one prompt. Claude Code expands only the
command that opens a prompt, so a second `/notion-dev:new-info` line used to be swallowed into
the first fact. Each such line now starts a new fact: the facts run in order as one run, each
judged against the briefs the one before it changed, each with its own `--epic` scope, under one
lock, one report and (with `--pr`) one pull request. Pasting several `NEW-INFO:` hand-off `run:`
lines into one prompt therefore works as written.

## Epic close on its tickets (0.48.0)

An epic whose `Done when:` tickets are all resolved now moves to `Implemented` even while an
`external:` line (a customer sign-off, a release, outside evidence) is still `open`. The status
is the plugin's implemented mapping, never a release state, so an outside condition stays in the
brief and the resolution entry (`external open: …`) without holding the epic in `In Progress`.
Previously such an epic could never close: closure is only evaluated when a child resolves, and
by then every child had. When the goal is met and no open child needs re-homing, the epic closes
in non-interactive runs too, exactly as an epic without a `Done when:` list does.

## Cross-epic fact hand-off (0.47.0)

`/notion-dev:new-info` stays user-invoked (or a `run-epic` launch on the user's explicit yes): it writes to every affected epic and the bundle is
read as true until superseded, so a fact a session inferred must not reach every brief
unconfirmed. A ticket or finalize run now ends its report with a `NEW-INFO:` block instead —
each fact it established about another epic, with its evidence and the exact
`/notion-dev:new-info` command to run — and its closeout lists each one as awaiting you.

## Epic start status (0.46.0)

Starting a child ticket now also moves its Epic container to `In Progress` (ticket-system
`startEpic`), so an epic no longer sits in `Backlog` while its children are being worked. A
resolution that leaves the epic open repairs one an earlier start left behind. An epic already
in the resolved set is never reopened; the run reports it instead.

## Genericity boundary repairs (0.45.1)

Project references stay inside the project, generated-path counts handle literal Unicode
Git paths, and meta-work cannot route back to its product epic. Fold scans distinguish
prerequisites from proposed merges and retain approval/requirement boundaries. Pending spec
changes veto epic closure. Decomposition follows coherent deliverables, not file counts or
copied histories. No new config keys, review rounds or mandatory provider scans.
See [the recheck and client transfer report](../../docs/audits/2026-09-29-notion-dev-genericity.md).

## Generic convergence (0.45.0)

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

## Epic convergence (0.44.0)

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

## Execution and convergence (0.43.0)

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

## Review boundary repairs (0.42.1)

- Schema-5 completeness requires typed inputs at raw runtime dispatch and at merge, not
  only in the workflow wrapper. Older untyped schema-5 reviews need a current typed review;
  existing history and budgets are retained. Schema-1–4 compatibility is unchanged.
- Correction approval can explicitly name obsolete inputs with `budget-request --remove-input`.
  Dispatch must remove exactly that approved set; prior snapshots remain available for review.
  Mandatory inputs and sources still in the current typed manifest cannot be removed.

These are correctness repairs, not measured token or runtime savings.

## Scoped lifecycle and current review evidence (0.42.0)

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

## Complete review accounting and bounded recovery (0.41.0)

- Compact indexes and lossless pages expose every finding; result-hash-bound dispositions
  precede acceptance, another review or merge. No more judging a clipped findings prefix.
- Contract 5 explicitly separates mandatory, advisory and unknown findings. Independently
  classified advisory-only results can pass without cosmetic full-review loops; requirement,
  claim, validation, freshness and correction gates remain mandatory. Old packets keep their contracts.
- Exhausted review budgets do not reset on `finalize`. One extra bounded correction review
  requires a fresh actual user approval, scoped to the current run/head/inputs. Attempts and
  authorization evidence remain durable. See `references/review-accounting.md`.

## Review convergence and recording recovery (0.40.0)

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

## Scoped execution (0.39.0)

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

## Deterministic boundaries (0.38.0)

New lean invocations use schema 5: actual Claude Code tool exchanges supply full-ticket
captures; accepted worker IDs supply recording facts; scoped recording operations bind host
calls or run explicitly planned local hooks after journaling. New delta workers can reference
unchanged judgments instead of reauthoring a complete report. Existing schema 1–4 runs and
already-prepared contracts keep their protocols and budgets. See
[`references/boundaries.md`](references/boundaries.md) for commands, trust boundaries and
measurement. These mechanisms are regression-tested, not a claim of measured live savings.

## Efficient handoffs (0.37.0)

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

## Lean workflow (0.36.1)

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

The historical release notes below describe earlier releases; the legacy build flows they
mention were removed in 2.0.0. The lean path has behavioral lifecycle, reuse, recording and
command-routing tests.

## Reliability fixes (0.34.0)

Runtime state locks release on process death without stale-PID guessing, while live
holders remain protected. Terminal-sweep corrections receive an explicit hash-bound
code verdict from the already-budgeted independent completeness worker, including on
its first pass. No extra agent round or weaker requirement gate is introduced.
See [runtime protocol and legacy lock recovery](references/runtime.md).

## Review convergence and scoped handoffs (0.33.0)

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

## Runtime reliability and evidence (0.32.0)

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
```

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

### Uninstall

```
/plugin uninstall notion-dev@pure-dev
/plugin marketplace remove pure-dev
```

## Quick start

In a target project:

```
/notion-dev:init
```

Answer the prompts. The plugin will:
1. Patch your `.mcp.json` — always adds the GitHub MCP server (keyed `github`, skipped if already present); also adds the Notion MCP server.
2. Check that GitHub access will work — the `gh` CLI (required by the review loop) plus the GitHub MCP (optional, preferred where supported). Warns if `gh` isn't installed/authenticated.
3. Bootstrap the ticket database (create a new Notion database, or validate an existing one).
4. Detect a verify suite from your project (Foundry / Node / Python / …).
5. Write `.claude/notion-dev.config.json`.
6. Offer to commit.

Then:

```
/notion-dev:create-task Implement rate limiting on /api/messages
# → creates a ticket in the configured system

/notion-dev:ticket STO-42
# → pass the Notion page id/URL or the ticket key
#   (the Notion page id/URL, or STO-42)
# → worktree, cohesive implementation, verify, PR,
#   external + combined independent review, merge, journaled record and cleanup

# If /notion-dev:ticket was interrupted after the PR was opened, resume with:
/notion-dev:finalize 42
# → pass the PR number
# → review loop (Codex or local fallback), merge, update ticket, clean up
```

## Commands

| Command | Purpose |
|---|---|
| `/notion-dev:init` | One-time (or re-runnable) setup. Writes config, patches `.mcp.json`, bootstraps the ticket database. |
| `/notion-dev:create-task` | Produce a well-formed ticket from a prompt, an existing ticket, or a Notion page. Runs a depth-calibrated interview (`notion-dev:ticket-interviewer`) when requirements need refinement, then decides via `notion-dev:task-breakdown` whether the result is one ticket or a multi-task mission (Epic / Phase / Step / Depends-on). Flags: `--non-interactive` (answers its own interview via a fresh subagent grounded in `--context-file`), `--context-file=<path>`, `--epic=<name>`, `--parent=<id>`, `--assignee=<id>`. |
| `/notion-dev:ticket <ticket-id>` | Full implementation cycle, end to end through merge: intake/readiness → worktree → cohesive implementation → verify → PR → external + combined independent review → merge → journaled record. Also accepts the Notion page id/URL. |
| `/notion-dev:finalize <pr-number>` | Standalone resume/review entry point for an already-open ticket PR: review loop (Codex or local fallback) → merge → update ticket → clean up → post-merge hooks. |
| `/notion-dev:run-epic <epic-id>` | Drive a whole epic: each ticket runs as `/notion-dev:next-task` in its own fresh background session (`claude attach <id>` to watch), and the coordinator judges every outcome — merge, CI, Notion status, follow-ups, recording, workspace — before the next. Flags: `--serial` (default), `--parallel` (compatible tickets together, merged one at a time), `--non-interactive`, `| guidance`. See 1.0.0. |
| `/notion-dev:next-task <epic-id>` | Resolve the next ticket of an epic from its markdown brief: read `<knowledge.dir>/epic/<KEY>-<n>-<slug>.md`, pick the recommended next unblocked ticket and run `/notion-dev:ticket` on it — exactly one ticket (`--depth` was removed in 1.0.0; use `run-epic`). Flag: `--non-interactive`. Bootstraps the brief on first use — from an existing `docs/*<KEY>-<n>*.md` plan when one exists (which it then removes), else from the Notion epic. So it can chain into `/notion-dev:ticket`, that command is no longer marked user-only in its frontmatter; its body carries an invocation guard instead. |
| `/notion-dev:new-info <information>` | Route one new fact ("the customer deployed v1.4.2") to every epic brief it affects: judges each brief, shows the proposed diff per epic (Apply / Skip / Revise), commits it straight to the epic branch, appends a dated entry to the Notion epic's `Notes`, and comments on the tickets a cleared thread unblocked. Never edits a ticket's requirements. The same fact reaches the knowledge bundle through `capture --fact`; a fact no epic takes is offered to the bundle alone. Flags: `--epic <id>` (repeatable), `--non-interactive`, `--pr` (land through one reviewed pull request instead). Several facts in one prompt: start each further one on its own line with `/notion-dev:new-info` — they run in order as one run, each with its own `--epic` scope. A ticket run routes the facts it established through `--route` after an independent check (see 0.50.0). |
| `/notion-dev:knowledge capture <ticket-id> <merge-sha> \| migrate [--apply] \| curate` | Person-invoked knowledge-bundle maintenance. `capture` re-runs by hand the post-merge write a ticket run skipped or failed; `migrate` moves an existing client bundle onto the plugin's schema (prints the diff, `--apply` to write, then a removal checklist); `curate` walks near-duplicate concepts and supersedes the losers, one `AskUserQuestion` per cluster. Reading the bundle happens automatically inside `/notion-dev:ticket`, not through this command. |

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

Ticket titles are prefixed with their ticket ID — `[STO-67] Large-Wallet Stale-Index Incident`. The prefix is applied and stripped automatically; you never type it, and branch names are unaffected.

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
- `git.{baseBranch, prTargetBranch, mergeStrategy, preMergeChecks, postMergeHooks}` — git-flow config; `preMergeChecks` runs as a merge gate inside the review loop (`notion-dev:review-and-merge`). `postMergeHooks` is set to `["notion-dev:knowledge"]` by `/notion-dev:init` (the knowledge-bundle capture hook); additional phase-2 hooks (e.g. `hotfix-sync`, `epic-progress-report`) will be appended to it.
- `dependencies.{superpowers, featureDev}` — retired in 2.0.0: no command needs either plugin, init no longer writes the block, and an existing one is ignored.
- `worktree.prefix` — template for worktree directory names. Tokens: `{name}`, `{key}`, `{id}`. Default: `"{name}-{key}-{id}"`. Worktrees are created at `<parent-of-repo>/<repo-name>-worktrees/<prefix>`; the `-worktrees` container is what cleanup's `rmdir` removes once the last worktree is gone.

  **Changed in 0.20.0.** Before that, worktrees were created directly under the repository's parent directory, with no container — which made cleanup's "remove the worktrees parent directory" step name the directory holding the primary checkout, so it could never succeed. If you have a worktree from an in-flight pre-0.20 run, it is at the old path (`<parent-of-repo>/<prefix>`); finish or remove it by hand (`git worktree remove <path>`), since `/notion-dev:finalize` now resolves the new location.
- `verify.steps[]` — ordered list of `{ name, cmd, retries }` commands run after implementation and before PR.
- `reviewer` — PR reviewer selection: `"codex"` (default) or `"copilot"`. Set during `/notion-dev:init`; can be changed by re-running that command.
- `ticketSystem.statusMap.{done, cancelled}` — **read-only** entries (defaults `"Done"` / `"Cancelled"`). Together with `implemented` they form the *resolved set*: the statuses that count as finished when deciding whether an Epic's children are all done and the Epic should close. No plugin command ever moves a ticket into these states — they exist purely so the Epic-close check understands your board. `/notion-dev:init` asks which of your live Status options belong in the set.
- `reviewsCap` — maximum external review rounds on the lean path; default **3**, with explicit positive values honored. Internal review has two full/two delta attempts per invocation, including failed attempts. No budget waives required work. Init and review never rewrite this key.
- `ticketSystem.typeMap.internal` — the Type label (default `Internal`) that puts a ticket on the light `internal` lane ([lanes](references/lanes.md)); `/notion-dev:init` checks it exists among the Type options.
- `lanes.highRiskPaths` — hand-edited forward-slash globs (`**` crosses directories); an `internal` ticket whose diff matches one is upgraded to `product` before review. Default `[]`.
- `phases.splitReview` — hand-edited; `true` (default): a `product` build ends at the open PR and a fresh session reviews and merges it; `false`: the build session reviews and merges too.
- `models.<role>` — hand-edited `{model, effort}` per run-epic session role (`build-product`, `build-internal`, `review-product`, `review-internal`, `record`, `exploration`, `scout`, `fact-check`); a missing role keeps the default in `scripts/roles.py`.
- `parallel.{maxConcurrent, hotFiles}` — hand-edited `run-epic --parallel` limits: at most `maxConcurrent` (default 2) live phase sessions, and two tickets whose surfaces both reach a `hotFiles` glob (lockfiles, manifests) never run together. Merges stay serialized by the merge turn.
- `specSources` — hand-edited, optional: external specs cited from tickets and checked by the reviewer; see [Review against an external spec](#review-against-an-external-spec-specsources-320).
- `catchup.{days, commits}` — hand-edited window the record step scans for merges no record saw: first-parent merges within `days` (default 30) and the newest `commits` (default 200), whichever is fewer.
- `convergence` — hand-edited epic-convergence knobs, preserved by init like `reviewsCap`: `nonGoalDestination` (`backlog` default, `related`, or `epic:<KEY>-<n>`), `rateWindow` (3) and `rateThreshold` (1.0) for the follow-up circuit breaker, `fileThresholdLines` (800) for filing criterion 3, `briefBudget` (150 lines) and `prBodyBudget` (3000 characters); since 0.45.0 also `failureModeClasses` / `failureModeReference`, `figureUnits`, `generatedPaths`, `destinations` (label → destination rules), `metaDestination` (backlog) and `briefRetrieveShare` (0.5 of `knowledge.retrieveBudget`). See [scope](references/scope.md).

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

## Runtime issue log

When a command or skill hits something unexpected — a configured property missing from your Notion database, an MCP outage, a review that degraded, a step that aborted — the plugin records it in:

```
.claude/notion-dev/notion-dev-issues.md
```

This is automatic. You do not run anything to produce it, and it never interrupts a command: a failure to write the log never fails the run. The file lives in a self-ignored directory, so it never dirties `git status` and never lands in a PR.

**If the plugin misbehaves, send that whole file to whoever maintains the plugin.** It carries identifiers only — property names, command and phase names, a stripped MCP error class/shape (never the raw error text), config shape, plugin version — and never ticket titles, ticket bodies, diffs, PR contents, user ids, or email addresses.

Repeat problems are deduplicated: the same issue collapses to one entry with an occurrence count and a last-seen timestamp, so the file grows with distinct problems rather than with runs. There is no rotation — nothing is ever discarded.

**One caveat worth understanding.** The plugin has no background process. An entry gets written because a running agent recorded it, so quiet degradations are captured well while abrupt failures — a killed process, an interrupt — may leave nothing behind. A short file is not proof that nothing went wrong.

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

This marker exists because shape alone is ambiguous: on a database upgraded to use Notion's native Sub-items relation for `Parent task`, a legacy `Epic`-tagged *ticket* that picks up an ordinary sub-item satisfies every structural signal an Epic does (empty parent, Epic tag, a child) without actually being one. Only `Is Epic` tells them apart. As of `0.8.0` (unreleased), no prior version of this plugin has ever created an Epic container, so there is nothing to migrate — every install starts clean with the marker already in place.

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
(`review-and-merge`'s `references/merge-turn.md`); a conflicting rebase stops instead of merging. A worktree carried over from 0.25.0 has no marker and resumes as before. A ticket left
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

- **Two writers, one commit path.** Every resolution — `/notion-dev:ticket` and `/notion-dev:finalize` alike — writes the bundle twice, under the same git assertions and straight to the base branch. Phase 10's `notion-dev:epic-doc` `record` rewrites the **brief** and its catalog bullet (`docs(epic): <KEY>-<n> after <ticket key>`); the post-merge hook's `notion-dev:knowledge` `capture` writes the **concepts** a merge evidenced, plus the index and log entries for them (`docs(knowledge): capture <KEY>-<n>`). `/notion-dev:knowledge capture <ticket-id> <merge-sha>` re-runs the second by hand when the hook was skipped or failed.
- **Valid until superseded.** No `stale_after`, no reconciled clock, no scheduled sweep. A concept stays `stable` until a later fact deprecates it (`status: deprecated`, `superseded_by: <new path>`); knowledge changes only when new information arrives — a merge (`capture`) or a fact (`/notion-dev:knowledge capture --fact`, driven by `/notion-dev:new-info`).
- **One retrieve per run.** `/notion-dev:ticket` reads the bundle exactly once, via the `notion-dev:knowledge` skill's `retrieve(<epic-id>, <ticket-title>?, <ticket-id>?)`: it assembles the epic's root concept plus everything `iwe retrieve --expand-references` pulls in, budgeted by `knowledge.retrieveBudget`, and returns `KNOWLEDGE_CONTEXT` for the run — background for the run's reasoning, never requirements. `iwe` missing or a failed retrieve degrades to the brief alone (`partial:knowledge-retrieve`); the run still proceeds. A capture that pushes a concept past that budget reports which one (a `WARNING:` line); it blocks and prunes nothing.
- **The hook.** `git.postMergeHooks: ["notion-dev:knowledge"]` (set by `/notion-dev:init`) is what runs `capture` after every merge. `check` gates every write — a failing check means nothing is committed.
- **New information.** `/notion-dev:new-info "<fact>"` routes a fact learned between resolutions — a deployment, an approval, a customer decision — to every brief it affects: it clears the open thread the fact satisfies, adds or replaces the constraint, recomputes `Next`, and shows you the diff per epic before committing it to the epic branch (`--non-interactive` applies; `--pr` lands through one reviewed pull request). The Notion epic gets a dated `Notes` entry; each ticket the fact unblocked gets a comment. Tickets are never edited — a requirement the fact contradicts is flagged for you. The same fact reaches the knowledge bundle through `capture --fact`.
- **Existing clients migrate.** `/notion-dev:knowledge migrate [--apply]` moves a client's own bundle implementation onto this schema: without `--apply` it prints the complete diff and writes nothing; with `--apply` it rewrites the bundle, updates the config, and prints a removal checklist for the client's now-redundant code. See `docs/superpowers/specs/2026-09-14-knowledge-bundle-design.md` §13 for the full per-client removal inventory.

> **Upgrading to `0.13.0`: skim epics that close soon after the upgrade.**
> Before this version, declining a follow-up at the filing prompt recorded a `SKIPPED` entry that blocked the Epic's closure **permanently** — one decline and the Epic could never reach `Implemented`. That is the bug this release fixes: a decline is now a recorded **drop**, and a drop does not block.
>
> The consequence on existing data: an Epic that was stuck behind such a decline will close on its next resolution — including one where the declined item was *genuine outstanding work* someone meant to come back to. Nothing is lost, but nothing is tracked either: that work exists only as a line in the Epic's `## Resolution Log`, never as a ticket.
>
> Both the new `**Follow-ups dropped**` wording and the pre-`0.13.0` `**Follow-ups skipped**` wording are parsed, so older Epics recover normally. To catch anything worth reviving, read the follow-up lines in any Epic that closes shortly after you upgrade, and file what still matters.

**A note on Notion Sub-items.** `/notion-dev:init` can create the `Parent task` relation for you, but the Notion API cannot enable Notion's native *Sub-items* feature — so an API-created relation renders as an ordinary relation column rather than nested sub-rows. Grouping and every plugin behavior work identically either way. For the native nested rendering, enable Sub-items in the Notion UI **before** running `/notion-dev:init`, and init will bind to it instead of creating its own.

## Input sources

| Source | Ref format | Notes |
|---|---|---|
| `prompt` | free text | Default; used when no source prefix is given. |
| `existing-ticket` | ticket id or `PREFIX-n` | Fetches the configured ticket system; useful for elaborating thin tickets. |
| `notion-page` | Notion URL or page id | Read any Notion page as seed input. Requires Notion MCP. |

Add a new source by creating `skills/input-source/<name>.md` matching the output shape in `skills/input-source/SKILL.md`.

## Phase-2 seams

`git.postMergeHooks` already carries one hook (`notion-dev:knowledge`, the knowledge-bundle capture). Phase 2 will ship additional skills and commands that append to it:

- `git.postMergeHooks` — skills invoked after merging, run by `/notion-dev:ticket` and `/notion-dev:finalize` as the last step of their cleanup phase, with the primary checkout asserted to be on a freshly pulled base branch. The ticket worktree is already removed by then, so a hook reads the merge from git history, not from a working tree.
- Additional commands planned: `prepare-release`, `hotfix`, `hotfix-sync`, `release-fix`, `resume-merges`, `prod-deploy`.

No v1 refactor required to adopt phase 2.

## Layout

```
.
├── .claude-plugin/
│   ├── plugin.json           # plugin manifest
│   └── marketplace.json      # self-contained single-plugin marketplace
├── commands/                 # slash commands (init, create-task, ticket, finalize, next-task, run-epic, new-info, knowledge)
├── references/               # command reference files — deliberately NOT under commands/, where every .md registers as a slash command
│   └── record.md             # shared inline journaled recording for ticket/finalize
├── skills/
│   ├── ticket-system/        # Notion ticket operations: SKILL.md dispatcher + references/ (config, read-ops, write-ops, styling, create-ops)
│   ├── input-source/         # input adapters (SKILL.md + prompt.md + existing-ticket.md + notion-page.md)
│   ├── ticket-interviewer/   # depth-calibrated requirements interview (used by create-task)
│   ├── task-breakdown/       # single-vs-mission split analysis (used by create-task)
│   ├── review-and-merge/     # PR review loop: Codex rounds, local fallback, merge gates
│   ├── epic-update/          # records a resolved ticket against its epic (used by ticket, finalize)
│   ├── epic-doc/             # per-epic markdown brief: rewritten at resolution, noted by new-info (used by ticket, finalize, next-task, new-info)
│   ├── knowledge/            # the OKF knowledge bundle: retrieve, capture, curate, migrate (used by ticket, finalize, next-task, new-info, knowledge)
│   ├── session-closeout/     # zero-tails gate before any final report (used by ticket, finalize)
│   └── issue-log/            # durable, redacted runtime deviation log (used by all four commands, ticket-system)
├── scripts/
│   ├── coordinator.py        # run-epic's background sessions, state, waits, report parsing and approval relay
│   └── knowledge.py          # bundle shape validator, migrator, and touched-concept finder (used by the knowledge skill)
├── schema/
│   └── notion-dev.config.schema.json
├── LICENSE
└── README.md
```

## Credits

`skills/review-and-merge/` and `skills/session-closeout/` were originally adapted from the since-retired `quick-dev` plugin.

## License

MIT
