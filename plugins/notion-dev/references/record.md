# Shared post-merge record routine

run-ticket and finish-run run this routine inline, once per merged ticket, on the existing runtime
journal: no record agent, new investigation or imported implementation conversation, and
never a journal reset. Keep canonical technical facts by reference. Run the epic brief refresh
inline with the lifecycle planner, not a delegated dependency scan. It runs from the
primary: a session that entered the ticket worktree first calls
`ExitWorktree` with `action: "keep"` (lean-intake's Session placement).

## 1. Establish facts and authority before writes

Record runtime stage `record` and update the owned marker; use stage `closeout` for the
workspace pass.
Confirm the PR is MERGED using GitHub; capture full merge SHA, actual base, strategy, merged
timestamp and URL. Load the retained ticket metadata, structured independent review,
verification receipts and compact technical decisions. Do not reconstruct them from chat.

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

Acquire `knowledge.py lock take --run <invocation> --section record --wait 3600`.
On failure stop with the actual lock owner/cause. Report stale-lock recovery.
Pass `LOCK_HELD: true` to invoked skills; they must not take/release it again.

**Catch up first, under that lock.** `git fetch origin <base>`, then
`workflow.py catch-up --project "$REPO_ROOT"` (configured `knowledge.python`). It lists the
first-parent commits of `origin/<base>` in a bounded window (`bound`) that no
`Notion-Dev-Recorded:` trailer in that window names by sha, runs `knowledge.py touched` on
each (`touched`), and `notes` ticketless merges and a capped window
(`bound.truncated`). The result `notes` take the count ("N merges without a ticket") and the
cap, never the list. Hand those merges and their
touched concepts to the knowledge hook beside this ticket's own delta; never open a ticket
here. Pass this ticket's merge SHA and every merge it listed
to `workflow.py knowledge-commit` as `--recorded <sha>` (a ticket key may follow; only the sha
excludes); that trailer stops a re-listing.
Always release after the routine unless
an unconfirmed live writer could still perform side effects; then preserve the lock and report.

## 2. Plan, execute and reconcile operations

A merged PR with no surviving review worker (`resume-pr --merged`) is planned without
`--review-worker`: coverage is recorded as unknown, never read into the merge or the PR text.
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" record-plan --state "$RUNTIME_STATE" --facts <record-facts.json> --review-worker <final-accepted-id>
```
Read the recording contract (record-next, record-view, record-receipt, record-run, the
ticket-status/resolution builders) through `workflow.py guide --stage record`; no new
scheduler or provider authority. Each source file is limited to 4 MiB: larger
inputs require scoped evidence, never silent truncation. Keep these private artifacts outside
commits; do not copy entire logs or secrets into tickets.

The final accepted review's `recording` fields supply the canonical technical delta, claim
corrections and release obligations. Reconcile them before planning, not after delayed chat
arrives. Do not substitute a stale author summary for those accepted corrections.

Take one operation at a time with `record-next --state "$RUNTIME_STATE" --begin`: it returns
the operation and its frozen data, already begun. Use `record-input --begin` only for a named
operation not obtained through record-next — never both on one operation (the second sees
`attempted` and answers `reconcile`):
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" record-input --state "$RUNTIME_STATE" --operation <id> --begin
```
`--begin` durably journals execute as `--outcome attempted` BEFORE the provider call.
Use the returned data for the authorized write; never reopen the source files to construct it.
Without `--begin`, record-input is read-only; `--field <name>` retrieves one top-level field,
including after confirmation. Do not combine --field with --begin: an attempt must receive its
complete input. Downstream epic/brief steps use the frozen review/requirements fields from
ticket-resolution, never the original evidence.

- **skip:** the same payload is already confirmed; consume the receipt.
- **execute:** perform the authorized write using the returned data, target and digest.
- **reconcile:** a previous response was lost or execution interrupted. Read the affected
  merge/hook receipt or Git state. Confirm only when the intended effect exists.
  Record failed only after proving no effect occurred; then a retry may execute. Unknown stays
  unknown-outcome and requires resolution, never a blind retry.

After a response/readback confirms the effect: `workflow.py record-outcome --state
"$RUNTIME_STATE" --operation <id> --outcome confirmed --provider-id <receipt>`. It looks up the
frozen target and digest; do not copy them by hand. Use failed or unknown-outcome with the
observed cause/readback when appropriate. An effect found before its begin: `record-observed
--receipt <evidence>`, then reconcile. A host call that ran with other arguments cannot be
confirmed or repeated; report it.

**A ticket change is made by the script, never by you.** `record-next` returns it with `executor:
record-run`: run `workflow.py record-run --state "$RUNTIME_STATE" --operation <id>`, which begins it,
makes it on GitHub and records the outcome.
- **Exit 0:** confirmed. "No change": it was so already, or somebody closed the ticket and it stays so.
  "Not ticked": the owner reworded these criteria; tell them.
- **Exit 1:** refused, with the `reason`. Never run it again by yourself; go on with `record-next`, which
  names it at the end as `refused`. Report the reason and what is not on the ticket. `record-run` once
  its cause is gone; if it never will be, the owner ends the run with `dismiss-run`.
- **Exit 2:** the `error` names GitHub or a lock? Run the same command again, for a rate limit after the
  time it names; nothing is made twice. Still so: stop the run, journal as it is. Any other: report it.

An unresolved `<KEY>:<run>:pr:<n>` is the pull request's link: repeat `workflow.py ticket-pr`.
Never pipe provider input through head/tail or a character limit. If the view is too large,
inspect its scoped fields first and plan smaller complete write payloads.
On resume consume existing frozen payloads without regenerating them. Replanning changed
evidence fails closed, including after confirmation. Do not reset or silently rebind an
attempted/confirmed identity. Changed intent needs an explicitly reconciled new operation
revision, not a report-format repair.

Multi-write steps and EACH configured hook are child operations. Declare the COMPLETE set first
with `workflow.py record-children --state "$RUNTIME_STATE" --parent <id> --writes <writes.json>`
(shapes in the guide); a single late child uses `workflow.py record-child --parent <planned-id>
--name <stable-name> --target <actual-target> --payload <literal-input.json>`. All children must exist and be confirmed before their required parent
can confirm; a partial interruption resumes only unfinished children. `record-input --begin` on
such a parent returns `action: children`, never permission to perform a second parent write.
The child ID is `<planned-id>:child:<stable-name>`. Names match
`[A-Za-z0-9][A-Za-z0-9._-]{0,79}`; choose semantic names (e.g. `merged-section`, `hook-01`)
once and retain them on resume. No nested children or IDs invented from display names.
Derive each child payload from frozen record-input data, not live evidence paths, and execute
it through record-input like its parent; do not run effects first because a parent requires
children. Use actual epic/local targets, not the ticket URL for every kind; `--payload -` /
`--writes -` read stdin. Children inherit their parent's required/best-effort policy: only
knowledge-delta and epic-brief are best-effort; unknown IDs remain required. Failed optional
children stay visible in ISSUES and unresolved
operations, but do not block resolution. The parent confirms only after all children are
confirmed or explicitly not applicable; never hide partial effects behind a confirmed parent.

## 3. Operation meanings and order

**Planning reads** are allowed BEFORE begin. For epic-record, read the live epic/filing inputs
first, then declare the complete write set as `ticket_call` children. For a configured Skill hook, declare a child with `host_call.name: "Skill"`
and the exact configured `input` (skill and arguments). Begin before invoking Skill, capture that
exchange, then verify the hook's actual git/provider effects before confirmation. The Skill
launch acknowledgement alone is not completion, and does not certify unobserved nested effects.

1. **ticket-status:** `workflow.py record-build --state "$RUNTIME_STATE" --parent <id>` declares it: the
   ticket becomes merged, which also ends its claim. Never deliver it, and never reopen a dropped one.
2. **ticket-resolution:** `record-build` again: one comment for people, from the accepted review, and the
   acceptance criteria that the review verified. Write no comment of your own beside it.
   `criteria_without_a_box` could not be ticked: report them.
3. **epic-record:** invoke epic-update with retained ticket/epic identity, REVIEW_REPORT,
   approved FILING_DECISIONS, REPO_ROOT and LOCK_HELD; its Route section picks the path. Capture
   EPIC_REPORT and actual created ticket URLs. Missing epic is an explicit no-op. On the
   `internal` lane with no approved FILED items, do not invoke it: confirm the operation as
   `no epic-page entry (internal lane)`. When the ticket's parent passes epic-update step 1,
   step 7's EPIC_REPORT is then
   `EPIC-UPDATE: skipped (internal lane)` plus `EPIC: [<KEY>-<n>] <name> · <url>`, else `none`.
4. **cleanup:** first confirm MERGED and check the exact owned worktree/branch. Preserve a
   surviving PLAN/context artifact outside it. Do not force-remove dirty work or another
   session's checkout. From outside it (after `ExitWorktree` keep), remove the owned clean
   worktree with `workflow.py remove-worktree --project "$REPO_ROOT" --worktree "$WORKTREE"`,
   then the merged local ticket branch;
   verify/delete only its authorized remote branch. From primary, checkout the actual base and
   pull --ff-only. If pull fails, inspect and report primary changes before doing anything else;
   never stash/discard someone else's work. The run marker remains live through recording.
5. **knowledge-delta:** the supplied delta is already the technical synthesis. Preserve it as
   the input to the configured knowledge hook; this step itself performs no duplicate capture.
   Empty or hook-not-configured is stated explicitly, not passed off as a capture. On the
   `internal` lane capture only what the session learned about the system; else state it empty.
6. **post-merge-hooks:** run configured skills in order, with one journal child operation each.
   Before EACH hook require primary branch == base, merge SHA ancestor of HEAD, and HEAD ==
   origin/base after fetch. Missing prerequisites skip/record the failure, never run on an
   assumed checkout. Supply ticket metadata/body, merge facts and knowledge_delta. Init always
   configures the knowledge hook: invoke notion-dev:knowledge capture once with that delta;
   validate it against the merge and affected concepts, without synthesizing it again. An
   arbitrary hook with unknown external outcome must not be rerun automatically.
7. **epic-brief:** on both lanes, invoke epic-doc record with EPIC_REPORT, REVIEW_REPORT, completeness report,
   completion-closeout and a small facts-based DRAFT_REPORT, LOCK_HELD, base and merge SHA.
   Pass every required name explicitly, including absent/unknown signals. It owns the brief,
   and concurrency-safe commit/push. `EPIC-DOC-NEXT` is the line `tickets next <epic>` prints.
   Never copy the full review narrative into knowledge and then again into the brief.

Before each provider write read the current target revision where needed. Preserve concurrent
edits; a stale full-page replacement is not a valid batch optimization. All knowledge/epic commits
use their existing safe write path, exact pathspecs and bounded rejected-push convergence.
Never force-push.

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
ticket's is never written by this routine: never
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
one prompt run as one `/notion-dev:new-info` invocation, in order. When the run is interactive,
once its marker is `complete`, offer the facts handed off for a reason other than `unsupported`
or this ticket's own epic through `/notion-dev:new-info --offer`, `evidence` as `--source`
(`references/offer.md`).

Release the lock.

**Route the facts.** With the lock released, when `NEW-INFO:` is non-empty, read
`${CLAUDE_PLUGIN_ROOT}/references/fact-routing.md` once and run it before the closeout. It
checks each fact independently, decides by `workflow.py fact-route`, routes what qualifies
through `/notion-dev:new-info --route`, and fills in every `route:` line.

Report merge success separately from partial recording, preserving exact unknown/
failed operations and recovery command. Only fully reconciled required record operations permit
`OUTCOME: resolved`; best-effort knowledge/brief failures remain explicit in their outcome fields,
never hidden by that label. Do not load old code-review history to make the final report longer.

After the workspace pass of `phase-closeout.md`, run `workflow.py complete --state "$RUNTIME_STATE" --marker
"$RUN_MARKER"`: it checks recording outcomes, worker accounting, ownership and this run's lock
release, then sets BOTH phase and state to complete. Do not use a phase-only marker update or
disable the Stop hook. A stopped run must be explicitly resumed first. Foreign locks are never released by this helper.
