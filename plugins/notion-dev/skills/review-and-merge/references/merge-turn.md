# The merge turn

One merge at a time per primary checkout, so tickets that run together (`/notion-dev:run-epic
--parallel`) never merge past each other's rebase. `python3` stands for the `knowledge.python`
key, as everywhere. `workflow.py merge-turn` wraps `scripts/merge_turn.py`: a `mkdir` lock at
`<primary>/.claude/notion-dev/locks/merge-turn/` whose `owner.json` names the session, the ticket
and `since`. It resolves the primary itself, so it runs the same from the PR worktree.

| call | prints | exit |
|---|---|---|
| `merge-turn take --ticket <key>` | `{"held", "owner"}`; waits for a held turn inside the script, up to `--seconds` (default and most 540, inside the Bash tool's 600 s) | 0 held; 1 not yet: take again |
| `merge-turn release` | `{"released", "owner"}`; a free turn is `released: false` (idempotent) | 0; 2 when another session holds it |
| `merge-turn status` | `{"owner", "stale"}` | 0 |

A turn whose owner was written over 60 minutes ago is stale and the next `take` breaks it — the
rule of `knowledge.py lock` — so a long recheck can lose it. A `take` by the holder renews it
(`since` becomes now) and holds only while the turn is still that session's, which is why step 6
takes it again with `--seconds 0` immediately before `gh pr merge`: anything but `held: true`
for this session stops the merge, naming the holder (nothing of yours to release); never merge
on an earlier take. A turn left by an earlier session of the same ticket is adopted only when that
ticket's run marker names the caller (`claude_session`); otherwise it waits for the stale rule.
Of two adopters of one turn exactly one holds. A refused `release` means the turn was broken
and is no longer yours: never retry it, and `take` again before any merge.

## Every exit after a take releases

Each Bash call is its own shell, so no `trap` survives between them: the release is a step of
every path after a successful take, before anything is reported.

- Merged: `merge-turn release` (step 6).
- A conflicting rebase: `git rebase --abort`, release, stop as unmergeable.
- A failed verify, gate or `merge-gate`, or a stop or error of any kind: release, then stop or
  return through review as that gate says. A later merge attempt takes the turn again.

## Rebase onto the latest base

`git fetch origin <base> && git rebase origin/<base>` in the PR worktree. A branch that already
contains `origin/<base>` is unchanged: nothing more. A rebase that moved HEAD is base movement
(step 2): `git push --force-with-lease` (the only force-push this skill makes), then recheck the
new head through section 3's delta (`review-prepare --previous <accepted-worker>`) while holding
the turn, and merge with `--match-head-commit` on the rechecked head. On plugin repos the
manifest version must exceed the base's, rebased or not.

## Required checks

A push restarts them. Wait in `gh pr checks <pr> --required --watch --interval 30` (Bash timeout
600000 ms; run it again when the tool times out), never a polling loop. No checks reported is
different from a read failure. Also check all checks: a failing optional check blocks; a pending
optional check alone does not. Required checks still pending after ~15 minutes stop the merge.
