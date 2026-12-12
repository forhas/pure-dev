# specSources v2 and v3 (#120, #121)

Status: approved 2026-12-12. One pull request, notion-dev 3.4.0, v2 committed before v3.

## Intent

v1 reads cited spec sections only at review time. Two gaps: a wrong ID is found after the
build, and after the spec is updated somebody must work out by hand which epics are affected.

## Goals and non-goals

- v2: a cited ID that does not resolve stops the run before anything is built.
- v3: one user-typed command flags every open epic whose tickets cite a changed section.
- Non-goals: tickets outside an epic; rewriting ticket bodies; running automatically.
- Anti-goal: any change in behavior for a project without `specSources`.

## Approaches (v3)

- **Compare both revisions when asked (chosen by the user).** Resolve each cited ID at the last
  checked revision and at the current one. Stores only the last checked revision. Needs
  `resolve` to read from `{path}`.
- A committed file of digests. Works with any `resolve`, but must be kept current and misses a
  change to an ID that was never recorded.

So v3 does not use v2's record: that record is local to a run, and open tickets mostly have none.

## v2: check at claim

In `workflow.py claim`, for a new claim only, after the worktree and submodules exist: resolve
every ID the ticket cites. On failure remove the worktree and branch this claim created, then
stop with the source, the ID and the command's error. On success store revision and
`sha256` per ID in runtime state under `spec_citations`. It sits beside the requirements
inventory rather than inside it, so re-inventorying does not drop it and the inventory schema
does not change. A resume does not run it.

## v3: `/notion-dev:new-info --spec-drift [--since <rev>]`

A mode of `new-info`, so its scope reading, per-epic gate, lock, commit, `--pr`,
`--non-interactive`, Notion note and ticket comments are reused. It takes no fact text.

1. Collect the unresolved tickets of every open epic.
2. A script (`specs.py drift`) compares each cited ID: old pin is the one this repository had
   at `--since`, else at the stored commit; new pin is what `origin/<epicBranch>` has. Both trees are extracted to
   temporary folders with `git archive` and passed as `{path}`, so the checkout's state does not
   matter. A source whose `resolve` has no `{path}` is refused.
3. A section counts as changed when its text differs, or it resolves at only one revision. An ID
   that resolves at neither is reported. If every ID of a source fails at one revision, stop:
   that is a broken command, not a removed spec.
4. Each affected epic gets one generated fact naming the sections and tickets. It goes through
   the normal per-epic flow and always adds the `Re-scope pending` thread, which `epic-goal`
   already acts on. `epic-goal` itself is unchanged.
5. The stored commit (`.claude/notion-dev.spec-checked.json`, one for all sources, committed) advances
   only when no affected epic failed. An epic the user skips at the gate counts as handled.
6. With no stored revision and no `--since`, record the current one and say nothing was compared.

## Constraints

Opt-in; keyless projects byte-identical (golden tests); argv only, no shell; Windows Git Bash
and WSL; standard library only.

## Left to the builder

Script input and output shape, safe archive extraction, report wording, tests.
