---
description: Resolve one Notion ticket with a cohesive implementation owner, independent review, and journaled recording.
argument-hint: "[<ticket>] [--phase build|all] [--lane product|internal] [--non-interactive] [| guidance]"
---

# /notion-dev:ticket

Default flow: **lean**. This command's owner investigates and implements the whole cohesive change. Do not invoke
writing-plans or subagent-driven-development.
A ticket's risk controls investigation/review depth, not the number of tiny implementation tasks.
Invoke only at the user's request or through an authorized next-task or run-epic run; never
self-select a ticket.

`--flow=<anything>` given → pass it as `workflow.py preflight --flow <value>`, which stops
before any write: "removed in notion-dev 2.0.0; finish this run with notion-dev 1.x". A
pre-0.36 marker or pre-schema-5 runtime is refused with the same message. `--phase build`:
read `${CLAUDE_PLUGIN_ROOT}/references/phases.md`; `--phase all` is the default. `--lane`: see
`references/lanes.md` (intake records it). Reject unknown flags.

## 1. Intake and ownership

Read `${CLAUDE_PLUGIN_ROOT}/references/lean-intake.md` and follow it. It owns preflight,
full ticket retrieval, epic/ownership/dependency checks, clarification, runtime readiness,
worktree claim, initial Notion status and optional epic bootstrap. Pass existing next-task
source/context paths; validate identity/freshness before reuse.

Keep `REPO_ROOT`, `RUNTIME_STATE`, `RUN_MARKER`, `WORKTREE`, branch and ticket identity.
All script examples use `python3` as the configured `knowledge.python` executable
(`python` or `py -3` on Windows).

## 2. Understand and implement

Record runtime stage `implementation`; update the owned marker at meaningful boundaries.
Read project instructions and the full authoritative ticket. Start with relevant epic context,
known constraints and candidate code paths; retrieve further code/history only to answer a
specific question. Persist confirmed decisions, code locations, rejected approaches and open
questions in one compact `context.md` next to runtime state. Never copy whole conversations.

Write an outcome plan in that context: changes, affected contracts, acceptance/edge-case tests,
risks and validation commands. Do not write a code-complete transcription plan or split coupled
function/call-site/test/docs changes into separate worker tasks. The implementation owner may
correct test setup, helper choices and line ranges without asking permission to deviate from
a proposed implementation; requirements and explicit user decisions still govern.

Keep decision/reason/evidence/release obligations in context.md; summarize by reference.
Apply `references/scope.md` to the plan: sibling sweep, failure-mode classes, filing rules.

**Design review when warranted:** unresolved architecture, financial/security invariants,
migration/data-loss risk, or a public contract change merits a bounded independent `plan`
worker via `workflow.py guide --stage dispatch`. Give it the short decision record and authoritative
requirements, not implementation code written in advance. Resolve its required findings before
coding. For a bug, reproduce the failure and inspect root cause; delegate `notion-dev:scout`
only for a concrete unanswered question that benefits from independent investigation.

Implement and test in the worktree. Preserve unrelated changes. Use existing helpers. Validate
the actual behavior, including test isolation and assertions that could pass without exercising
the new path. Before mutation tests run `workflow.py mutation-baseline --worktree "$WORKTREE"`:
commit the implementation first or use an isolated copy; never use git checkout/reset/clean
to restore uncommitted implementation. Restore only explicitly owned mutation paths and
verify the restored baseline. Update contract/docs/generated files required by the ticket. Do not waive release
approval, credentials or scope decisions in non-interactive mode. Ask only for genuinely missing
authority or requirements; stop honestly if they cannot be resolved.

## 3. Validate and prepare the PR

Record runtime stage `validation` and update the owned marker.
Commit the completed source changes with the ticket key; do not commit runtime/context artifacts.
For a plugin repository, bump its manifest once per PR and ensure it exceeds the current base.
Preparation commands that modify tracked files run before final validation; commit their output.

Run the shared verifier, capturing full logs (including named tests), not piped tails:
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" verify --project "$REPO_ROOT" --state "$RUNTIME_STATE" --worktree "$WORKTREE"
```
It reuses applicable passing receipts (no `--reuse` flag); failed/stale checks run. Declare ignored/generated
verification inputs with repeated `--depends`; environment-sensitive checks without a complete
dependency declaration must run through `runtime.py verify` without `--reuse`.
On a failing check investigate/fix, respecting each configured step's `retries` limit (default 3);
no rerun just to see the output shape. Report `exit_code`, `duration_seconds` and
the log path returned by the helper. No configured checks: establish appropriate commands with
the user (or from documented project commands when unambiguous), never report untested success.

Declare generated evidence in `verify.steps[].outputs` or `--output STEP=PATH`; cite returned
archives, not mutable reports.
Full/delta dispatch uses `workflow.py review-prepare` per review-and-merge.

Re-check the lane (`references/lanes.md`):
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" lane-recheck --project "$REPO_ROOT" --base <base> --head <branch> --state "$RUNTIME_STATE"`.

Push only the ticket branch. Open a PR against `git.prTargetBranch` or `git.baseBranch`.
Render `pr-facts.json` with `workflow.py pr-body --facts pr-facts.json --state "$RUNTIME_STATE" --config <config>`.
Write the facts and use the file per the PR facts rules in `references/boundaries.md`.

Link it on the ticket: `workflow.py ticket-pr --state "$RUNTIME_STATE" --url <PR URL>`. Exit 1: report the
reason and go on; exit 2: run it again. Save branch, tests, PR identity and the implementation
summary in context. Recording writes the ticket's account of the work; write none before.

**`--phase build`** ends here with a checked handoff: the fresh review session knows the build
only through `context.md` (`## Decisions`, `## Rejected alternatives`, lean-intake). Run
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" handoff-check --state "$RUNTIME_STATE" --worktree "$WORKTREE"`,
fixing context.md until it passes. It prints `{"passed", "missing"}`: a missing heading, a
section without a bullet, or a changed file outside `convergence.generatedPaths` (diffed against
`origin/<git.prTargetBranch or git.baseBranch>`; `--base` overrides) that `context.md` never
names. Fix `context.md`, not the diff. The script checks presence; the listing is yours: every
choice a reviewer could dispute, each with its reason. Product lane unless `phases.splitReview` is false:
`workflow.py result-write` (`phase-done`, `phase: build`), marker stopped, stop. Else section 4.

## 4. Review and merge

Invoke `notion-dev:review-and-merge` with PR number, runtime path, marker, authoritative ticket,
inventory and the verification receipts. It owns configured external review, a combined
independent code/completeness review, delta checks and merge gates. Do not dispatch a separate
whole-branch reviewer and then a completeness worker rediscovering its facts.
Persist the returned structured result and review report; no re-summarization for another agent.
Any other `--phase build` ends after the confirmed merge (`phase: review`, phases.md).

## 5. Record and finish (`--phase all`)

After confirmed merge, read `${CLAUDE_PLUGIN_ROOT}/references/record.md` and run its journaled
routine **inline** (finalize's too); no generic record agent, no reloaded investigation history.
Carry the technical knowledge delta already learned.

Read `${CLAUDE_PLUGIN_ROOT}/skills/session-closeout/references/phase-closeout.md` and run its workspace pass over owned artifacts and the
draft. Report ticket/PR/merge, requirement and test evidence, Notion/knowledge/epic outcomes,
release obligations and runtime path. Mark the owned run `complete` only after recording and
closeout using `workflow.py complete --state "$RUNTIME_STATE" --marker "$RUN_MARKER"`;
keep evidence outside disposable worktrees. `OUTCOME: resolved` only then.
Before `complete`, and before ending a stopped turn, write the `references/result.md` result with
`workflow.py result-write --project "$REPO_ROOT" --from -` (JSON on stdin).

## Failure and waiting

Waiting and non-interactive continuation follow lean-intake's Boundaries and stop.

On failure preserve the branch/worktree/PR and runtime; `ExitWorktree` keep. Update the owned
marker to `stopped` with the actual cause before ending the turn. Name only artifacts whose existence was checked.
Use `/notion-dev:finalize <pr>` for a PR already opened; otherwise resume this invocation.
When a failure is unexpected, record it through issue-log once with evidence, not a new
investigation loop.
Never release a primary lock over a record writer that has not been confirmed stopped.
