# notion-dev changelog

History moved out of the live instructions: a phase session loads what it runs, not how the
plugin got there. Newest first.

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
