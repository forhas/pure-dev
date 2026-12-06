# Phases — one ticket, a fresh session per phase

`python3` below stands for the `knowledge.python` key, as everywhere. `ticket` reads this file
when it is given `--phase build`; `finalize` reads it every time.

## Which sessions run a ticket

| lane | sessions, in order |
|---|---|
| `product` | `/notion-dev:ticket <key> --phase build` → `/notion-dev:finalize <pr> --phase review` → `/notion-dev:finalize <pr> --phase record` |
| `internal` | `/notion-dev:ticket <key> --phase build` (build and review in one session) → `/notion-dev:finalize <pr> --phase record` |

`phases.splitReview: false` in the config runs a `product` build like an `internal` one: the
build session also reviews and merges, ends `phase: review` with `merge_sha`, and record
follows it. `/notion-dev:run-epic` launches each phase as its own background session, the
build through `/notion-dev:next-task <epic> --phase build` when next-task selects the ticket.

`--phase all`, the default for both commands, is the single session for direct interactive
use: `ticket` builds, reviews, merges and records; `finalize` resumes at the first incomplete
stage. `--lane` is passed to `workflow.py lane --lane` at intake and can only move toward
`product` (`references/lanes.md`).

## Adoption: every phase is a new host session

Each phase session takes over the same run, its runtime, budgets and journal: `ticket`
through `claim --resume` (lean-intake), `finalize` through `workflow.py resume-pr`. Stop before
any write if another session owns the run or an earlier worker is unaccounted for. Adopt the
marker for this host session only after ownership is resolved; create its preflight marker
with `workflow.py preflight` and never hand-edit runtime or ownership state. Adoption checks
the retained readiness and moves `host_session` to this session, which then captures the ticket
again (`capture-ticket`) before any review, recording or Notion write.

Read the lane from the runtime, never from an earlier session's prose: `resume-view` prints
`lane`, which intake recorded and `lane-recheck` may have raised to `product`.

## Ending a phase

In this order, before the turn ends:

1. Write the result with `workflow.py result-write` (`references/result.md`): `outcome`,
   `phase`, `lane` (from the runtime), `pr`, and `merge_sha` once merged. `closeout` runs once,
   in the record phase, so a `phase-done` result carries zero counts.
2. Mark the marker stopped; a running marker blocks the next session's adoption:
   `workflow.py marker --path "$RUN_MARKER" --phase <phase> --status stopped --cause "phase-done: <phase>"`.
3. Stop. Never start the next phase yourself; the coordinator launches it from the result.

| phase | ends when | result |
|---|---|---|
| build, `product` lane | the PR is open and `handoff-check` passed | `phase-done`, `phase: build` |
| build, `internal` lane or `splitReview: false` | review-and-merge confirmed the merge | `phase-done`, `phase: review`, `merge_sha` |
| review | review-and-merge confirmed the merge | `phase-done`, `phase: review`, `merge_sha` |
| record | recording and closeout are done | `resolved`, `phase: record`, then `workflow.py complete` |

An `internal` build whose `lane-recheck` comes back `product` is a product build from then on:
it ends when the PR is open.

## Review phase

`finalize <pr> --phase review` runs finalize steps 1–4 and review-and-merge to a confirmed
merge, then ends the phase; it never records. A PR already MERGED ends at once with the same
result. Judge findings against `context.md`: a finding that disputes a listed decision is a
question for the build session, not a silent re-decision. Stop with `outcome: stopped` and
`questions: [{"to": "build", "text": ...}]`; the coordinator resumes the build session by id
for that question only.

## Escalation

The build session, resumed with a reviewer's question, answers that question and nothing
else: no code, PR, Notion or runtime change, and its marker stays stopped. It writes its
result again (`phase-done`, its `phase` as before) with the answer, at most 500 characters, as
`notes`, and stops. The review session, resumed with that answer, continues the review where
it stopped: it drops the finding the answer settles, or keeps it, with the answer as context,
when the answer does not hold up. At most 2 escalations per ticket; past that the coordinator
takes the dispute to the owner.

## When a phase needs the owner

A phase session does not wait for the owner. Short questions and approvals go in its result:
`outcome: stopped`, `questions: [{"to": "owner", "text": ...}]`, `approvals_needed: [{"phrase":
..., "reason": ...}]`. Mark the marker stopped with the cause and stop. The coordinator asks
the owner and resumes THIS session by id with the answers; the resumed session sets its marker
running again with `workflow.py marker` and continues where it stopped. An open-ended exchange
(a ticket interview, a design discussion) is one the owner attaches to with `claude attach`.

## A large or paused run

Non-interactive follows authorized work through completion. When a worker waits or asks,
follow `workflow.py guide --stage dispatch`; safe yield is not abandonment. For a large paused run,
prefer a fresh conversation running the phase's own command with the existing runtime path
(`/notion-dev:ticket <key> --phase build` for build, `/notion-dev:finalize <pr>` with its
`--phase` for review, record or all); start from resume-view and referenced evidence, not the
prior chat. Re-issue any required session-bound approval challenge after adoption; this is
context recovery, never a fresh attempt budget.
Never repeat provider writes because a human-readable report is malformed.
