# Shared post-merge record routine

Ticket and finalize execute this routine inline, once per merged ticket, using the existing
runtime journal. No generic record agent, new investigation, or duplicated finalize path.
For a recording-only fresh conversation begin with `workflow.py resume-view --state <state>`;
adopt ownership through finalize, confirm MERGED, then consume record-next. Do not import the
implementation conversation or reset the journal. Keep canonical technical facts by reference.
Execute epic brief refresh inline with the lifecycle planner, not a delegated dependency scan.
`python3` denotes configured `knowledge.python` (`references/runtime.md`, Platform).
It runs from the primary: a session that entered the ticket worktree first calls
`ExitWorktree` with `action: "keep"` (lean-intake's Session placement).

## 1. Establish facts and authority before writes

Record runtime stage `record` and update the owned marker. At completion, use stage `closeout`
for the workspace pass so provider/cleanup time is not charged to implementation or review.
Confirm the PR is MERGED using GitHub; capture full merge SHA, actual base, strategy, merged
timestamp and URL. Load the retained ticket metadata, structured independent review,
verification receipts and compact technical decisions. Do not reconstruct them from chat.
A missing review on merged-PR recovery remains unknown; do not infer all AC met from MERGED.

Resolve any interactive FILED follow-up decisions BEFORE acquiring the primary lock. Pass only
approved FILED items to creation; ABSORBED, DROPPED and externally BLOCKED items are not new tickets.
Missing/unknown filing history cannot mean no follow-ups. Preserve it and reconcile the PR record.

Save immutable `record-facts.json` beside runtime state with observed facts only; requirements,
review and verification are not in it (`record-plan --review-worker` selects them):
```json
{
 "ticket":"<key>","ticket_url":"<url>","pr_url":"<url>","merge_sha":"<full SHA>",
 "base":"<actual base>","strategy":"<strategy>","merged_at":"<timestamp>",
 "epic":"<page id or null>","followups":[],
 "knowledge_delta":[{"fact":"<new durable fact>","evidence":"<source/commit reference>"}],
 "worktree":"<owned worktree>","branch":"<owned branch>","hooks":["<configured skills in order>"],
 "epic_url":"<actual epic URL or null>","brief_path":"<actual brief path or null>",
 "project_root":"<primary checkout>","knowledge_dir":"<configured bundle path>"
}
```
An empty knowledge delta is legitimate; do not invent a knowledge change to fill a field.
Store additional approved filing decisions and existing outcome reports by reference.
Fields describe observed facts, not fabricated placeholders.

Acquire `knowledge.py lock take --run <invocation> --section record --wait 3600`.
On failure stop with the actual lock owner/cause. Report stale-lock recovery.
Pass `LOCK_HELD: true` to invoked skills; they must not take/release it again.

**Catch up first, under that lock.** `git fetch origin <base>`, then
`workflow.py catch-up --project "$REPO_ROOT"` (configured `knowledge.python`). It lists the
first-parent commits of `origin/<base>` inside a bounded window (reported as `bound`) that no
`Notion-Dev-Recorded:` trailer in that window names by merge sha, runs `knowledge.py touched` on
each (`touched`), and returns `notes` for merges with no ticket and for a window the commit cap
truncated (`bound.truncated`); both go into the result `notes`. Hand those merges and their
touched concepts to the knowledge hook beside this ticket's own delta, and carry `notes` into the
result `notes`; never open a ticket here. Pass this ticket's merge SHA and every merge it listed
to `workflow.py knowledge-commit` as `--recorded <sha>` (a ticket key may follow; only the sha
excludes): that trailer is what stops a re-listing.
Remain in the primary checkout for recording/cleanup. Always release after the routine unless
an unconfirmed live writer could still perform side effects; then preserve the lock and report.

## 2. Plan, execute and reconcile operations

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" record-plan --state "$RUNTIME_STATE" --facts <record-facts.json> --review-worker <final-accepted-id>
```
Read the recording contract (record-next, record-view, record-receipt, record-run, the
ticket-status/resolution builders) through `workflow.py guide --stage record`. It reuses this
journal; no new scheduler or provider authority. The plan archives full named evidence by
content identity; provider views keep every requirement verdict, audit, evidence reference,
release obligation and accepted claim correction. Each source file is limited to 4 MiB: larger
inputs require scoped evidence, never silent truncation. Keep these private artifacts outside
commits; do not copy entire logs or secrets into provider pages.

The final accepted review's `recording` fields supply the canonical technical delta, claim
corrections and release obligations. Reconcile them before planning, not after delayed chat
arrives. Do not substitute a stale author summary for those accepted corrections.

Take one operation at a time with `record-next --state "$RUNTIME_STATE" --begin`; for an
operation's frozen data use:
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" record-input --state "$RUNTIME_STATE" --operation <id> --begin
```
It verifies the saved payload against the plan/journal and returns that same data; with
`--begin`, execute is durably journaled as `--outcome attempted` BEFORE the provider call. Use
the returned data for the authorized write; never reopen the source files to construct it.
Without `--begin`, record-input is read-only; `--field <name>` retrieves one top-level field,
including after confirmation. Do not combine --field with --begin: an attempt must receive its
complete input. Downstream epic/brief steps use the frozen review/requirements fields from
ticket-resolution, never the original evidence.

- **skip:** the same payload is already confirmed; consume the receipt.
- **execute:** perform the authorized write using the returned data, target and digest.
- **reconcile:** a previous response was lost or execution interrupted. Read the affected
  Notion section, merge/hook receipt or Git state. Confirm only when the intended effect exists.
  Record failed only after proving no effect occurred; then a retry may execute. Unknown stays
  unknown-outcome and requires resolution, never a blind retry.

After a response/readback confirms the effect: `workflow.py record-outcome --state
"$RUNTIME_STATE" --operation <id> --outcome confirmed --provider-id <receipt>`. It looks up the
frozen target and digest; do not copy them by hand. Use failed or unknown-outcome with the
observed cause/readback when appropriate. When an operation returns `reconcile` or unknown
outcome, a readback does not match, or an effect preceded begin, read
`references/record-recovery.md` first.
Never pipe provider input through head/tail or a character limit. If the view is too large,
inspect its scoped fields first and plan smaller complete write payloads; never truncate evidence.
On resume consume existing frozen payloads without regenerating them. Replanning changed
evidence fails closed, including after confirmation. Do not reset or silently rebind an
attempted/confirmed identity. Changed intent needs an explicitly reconciled new operation
revision, not a report-format repair.

Multi-write steps and EACH configured hook are child operations. Declare the COMPLETE set first
with `workflow.py record-children --state "$RUNTIME_STATE" --parent <id> --writes <writes.json>`
(shapes in the guide); a single late child uses `workflow.py record-child --parent <planned-id>
--name <stable-name> --target <actual-target> --payload <literal-input.json>`. Declare
completeness append, AC update and merged section separately unless the adapter truly performs
one atomic provider call. All children must exist and be confirmed before their required parent
can confirm; a partial interruption resumes only unfinished children. `record-input --begin` on
such a parent returns `action: children`, never permission to perform a second parent write.
The child ID is `<planned-id>:child:<stable-name>`. Names match
`[A-Za-z0-9][A-Za-z0-9._-]{0,79}`; choose semantic names (e.g. `merged-section`, `hook-01`)
once and retain them on resume. No nested children or IDs invented from display names.
Derive each child payload from frozen record-input data, not live evidence paths, and execute
it through record-input like its parent; do not run effects first because a parent requires
children. Use actual epic/local targets, not the ticket URL for every kind; real UTF-8 JSON files or
`--payload -` / `--writes -` on stdin (native Windows Python cannot open /dev/fd paths).
Children inherit their parent's required/best-effort policy: only knowledge-delta and
epic-brief are best-effort; unknown IDs remain required. Failed optional children stay visible in ISSUES and unresolved
operations, but do not block resolution. The parent confirms only after all children are
confirmed or explicitly not applicable; never hide partial effects behind a confirmed parent.

## 3. Operation meanings and order

**Host-mediated operations:** planning reads are allowed BEFORE begin. For epic-record, read
the live epic/filing inputs first, declare the complete provider write set, then begin each child
before dispatch. For a configured Skill hook, declare a child with `host_call.name: "Skill"`
and the exact configured `input` (skill and arguments). Begin before invoking Skill, capture that
exchange, then verify the hook's actual git/provider effects before confirmation. The Skill
launch acknowledgement alone is not completion. Dynamic provider writes inside an adapter must
follow its write-ahead plan; an outer Skill receipt does not certify unobserved nested effects.

Write the final Notion Implementation/review narrative here from accepted facts. Preserve
unrelated content and human edits; the review phase deferred these writes to avoid invalidating
its own frozen source. Keep required explanations concise and consistent with the corrected
code/docs/PR claims; do not invent new rationale during recording.

1. **ticket-status:** ticket-system `updateStatus(id, "implemented")`. Never advance to deployed/
   released. Re-read status to confirm; use the configured status map.
2. **ticket-resolution:** reuse the adapter operation references already loaded. Preserve
   `Implementation`; append its Completeness evidence once, refresh AC only from matching
   independently verified verdicts, and upsert `Merged` with merge/PR/base/test/review facts.
   Check existing sections for this exact PR/SHA before appending. Retain unmet/unknown verdicts,
   release obligations and approved scope decisions. Batch compatible provider updates where
   the adapter supports it, without replacing unrelated/user-edited content.
   Unsupported/ambiguous page structures use
   the ticket-system adapter with the same complete child journal, not a guessed replacement.
3. **epic-record:** invoke epic-update with retained ticket/epic identity, REVIEW_REPORT,
   approved FILING_DECISIONS, REPO_ROOT and LOCK_HELD. With no FILED items, take its short
   resolution-only path; do not load follow-up interview/creation instructions. Capture
   EPIC_REPORT and actual created ticket URLs. Missing epic is an explicit no-op (always on the
   `internal` lane). Complete approved findings use its `approved-followup.md` builder path, not
   the general create-task command or another interview. Preserve dedup, exact provenance,
   journaling and readback. Unknown answers or historical failures use the existing recovery path.
4. **cleanup:** first confirm MERGED and check the exact owned worktree/branch. Preserve a
   surviving PLAN/context artifact outside it. Do not force-remove dirty work or another
   session's checkout. From outside it (after `ExitWorktree` keep), remove the owned clean
   worktree with `workflow.py remove-worktree --project "$REPO_ROOT" --worktree "$WORKTREE"`,
   then the merged local ticket branch;
   verify/delete only its authorized remote branch. From primary, checkout the actual base and
   pull --ff-only. If pull fails, inspect and report primary changes before doing anything else;
   never stash/discard someone else's work. The helper removes only the empty worktrees container
   (rmdir), never a recursive deletion of the parent. The run marker remains live through recording.
5. **knowledge-delta:** the supplied delta is already the technical synthesis. Preserve it as
   the input to the configured knowledge hook; this step itself performs no duplicate capture.
   Empty or hook-not-configured is stated explicitly, not passed off as a capture. On the
   `internal` lane capture only what the session learned about the system; else state it empty.
6. **post-merge-hooks:** run configured skills in order, with one journal child operation each.
   Before EACH hook require primary branch == base, merge SHA ancestor of HEAD, and HEAD ==
   origin/base after fetch. Missing prerequisites skip/record the failure, never run on an
   assumed checkout. Supply ticket metadata/body, merge facts and knowledge_delta. For
   notion-dev:knowledge call capture once with that delta; validate it against the merge and
   affected concepts, without synthesizing it again. An arbitrary hook with unknown external
   outcome must not be rerun automatically.
7. **epic-brief:** invoke epic-doc record with EPIC_REPORT, REVIEW_REPORT, completeness report,
   completion-closeout and a small facts-based DRAFT_REPORT, LOCK_HELD, base and merge SHA.
   Pass every required name explicitly, including absent/unknown signals. It owns the brief,
   live child/dependency refresh, concurrency-safe commit/push and meaningful NEXT output.
   Never copy the full review narrative into knowledge and then again into the brief.

Before each provider write read the current target revision where needed. Preserve concurrent
edits; a stale full-page replacement is not a valid batch optimization. All knowledge/epic commits
use their existing safe write path, exact pathspecs and bounded rejected-push convergence.
Never force-push. A confirmed merge does not imply successful recording.

## 4. Close the record

Save one `record-result.json` with these eight outcomes:
`EPIC-REPORT`, `TICKET-RECORD`, `CLEANUP`, `CLEANUP-STEPS`, `HOOKS`,
`EPIC-DOC-RECORD`, `EPIC-DOC-NEXT`, `ISSUES`.
Generate `workflow.py record-summary --state "$RUNTIME_STATE"` from the operation journal
first; use its facts and attach the actual epic/knowledge output references. A missing field
is repaired from receipts, not by repeating the operation. Preserve failures and skip reasons.

Sweep unexpected issues once.
Runtime summary is the canonical operational measurement; do not ask another model to tally it.

**Cross-epic facts.** A fact this run established that changes an epic other than this
ticket's (the ticket's own epic is recorded above) is never written by this routine: never
write another epic's brief or Notion page here, and
never invoke `/notion-dev:new-info` through the Skill tool. Collect only a fact with evidence;
an inference without any stays in context.md. The final report carries
one `NEW-INFO:` block, `NEW-INFO: none` when empty, otherwise per fact:

```
- fact: <one sentence, exactly as it would be routed>
  evidence: <command and output | file:line | external source>
  epics: <KEY>-<n>[, …] | unknown
  route: routed — <outcome> | handed off — <reason>
  run: /notion-dev:new-info "<fact>" [--epic <KEY>-<n>]…
```

`run:` appears only on a handed-off fact; omit `--epic` when epics is `unknown`. Each
handed-off fact is a closeout `blocked:` item awaiting the user's confirmation, unblocked by
running its `run:` line. Several `run:` lines pasted into
one prompt run as one `/notion-dev:new-info` invocation, in order.

Release the lock.

**Route the facts.** With the lock released, when `NEW-INFO:` is non-empty, read
`${CLAUDE_PLUGIN_ROOT}/references/fact-routing.md` once and run it before the closeout. It
checks each fact independently, decides by `workflow.py fact-route`, routes what qualifies
through `/notion-dev:new-info --route`, and fills in every `route:` line.

Caller performs workspace closeout over the finished report and owned
artifacts. Report merge success separately from partial recording, preserving exact unknown/
failed operations and recovery command. Only fully reconciled required record operations permit
`OUTCOME: resolved`; best-effort knowledge/brief failures remain explicit in their outcome fields,
never hidden by that label. Do not load old code-review history to make the final report longer.

After workspace closeout, run `workflow.py complete --state "$RUNTIME_STATE" --marker
"$RUN_MARKER"`. It verifies required recording outcomes, worker accounting, invocation/session
ownership and release of this run's primary writer lock, then sets BOTH phase and state to
complete. Do not use a phase-only marker update or disable the Stop hook. A stopped run must
be explicitly resumed first. Foreign locks are never released by this helper.
