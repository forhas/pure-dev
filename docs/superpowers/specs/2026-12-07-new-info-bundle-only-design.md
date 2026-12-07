# new-info: save a fact to the bundle when no epic is affected

## Why
A repo-wide fact (tooling, docs, an engineering decision) reaches the knowledge bundle only if
some epic is judged affected and applied. Otherwise it is silently lost, including facts a ticket
run routed automatically.

## Goal / non-goals
- Goal: such a fact is saved to the bundle, with the same confirmation rules as an epic apply.
- Non-goals: no new flag or command; no change to how affected epics are judged or applied;
  Claude still cannot start `new-info` itself.
- Anti-goal: saving a fact the user declined.

## Approaches
- **A. Automatic fallback (picked):** existing lines work unchanged and routed facts stop being
  dropped. Costs one extra question on irrelevant facts.
- B. `--repo` flag: smaller, but the user must know in advance that no epic applies.
- C. `/notion-dev:knowledge note`: a second way to record facts; routed facts still dropped.

## Behaviour
- Trigger, per fact: its scope finished and every epic was `unaffected`, `epic closed` or
  `not an epic`, or the scope was empty.
- No fallback when any epic was Skipped by the user at the gate, failed, or the run stopped.
- Interactive: ask **Save** (default) / **Skip**. Under `--route`, a `gate: true` fact is asked,
  with its source and citation shown.
- `--non-interactive`, and `--route` with `gate: false`: save, and log the decision.
- `capture --fact <fact>` gains a form with no epic id. It has no epic context, so collision
  checking relies on the bundle search. Commit subject: `docs(knowledge): note — <short fact>`.
  Filter, Verify, Collide, check, lock, push and rejected-push rules are unchanged.
- `--pr`: the commit lands on the note branch and in the same pull request; the branch is created
  if no epic apply created it.
- Report: one line per such fact, `bundle only — knowledge: <captured|empty|failed|unavailable>`
  or `bundle only — skipped`. `failed` makes the run `partial`. A routed fact's `route:` line
  carries this outcome.

## Constraints
- Linux and Windows Git Bash; a `verify-*.sh` assertion for the new mechanism, proven able to fail.
- Version 2.1.0, with CHANGELOG and README updated.

## Left to the builder
Where the text lives, respecting the measured load caps.
