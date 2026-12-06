# Phases — one ticket, a fresh session per phase

`ticket --phase build` and every `finalize` read this file.

## Which sessions run a ticket

| lane | sessions, in order |
|---|---|
| `product` | `/notion-dev:ticket <key> --phase build` → `/notion-dev:finalize <pr> --phase review` → `/notion-dev:finalize <pr> --phase record` |
| `internal` | `/notion-dev:ticket <key> --phase build` (build and review in one session) → `/notion-dev:finalize <pr> --phase record` |

`phases.splitReview: false` runs a `product` build like an `internal` one. `/notion-dev:run-epic`
launches each phase as its own background session. `--phase all`, the default for both
commands, is the single interactive session: `ticket` builds, reviews, merges and records;
`finalize` resumes at the first incomplete stage.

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
