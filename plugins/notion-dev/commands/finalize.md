---
description: Resume an existing ticket PR at its first incomplete review or recording stage.
argument-hint: "[<pr-number>] [--phase review|record|all] [--non-interactive]"
---

# /notion-dev:finalize

This is a resume entrypoint, not a second implementation of ticket/review/record.
It does not change requirements, skip review, or authorize deployment.
Invoke only at the user's request or as recovery within an authorized ticket/next-task/run-epic run.
Read `${CLAUDE_PLUGIN_ROOT}/references/phases.md` first (adoption, phase ends, questions).
`--phase review` runs steps 1–4 and stops after a confirmed merge: result `phase-done`, `merge_sha`.
`--phase record` needs MERGED and takes the MERGED path (steps 1–3, 5–7; `resume-pr --merged`);
an OPEN PR stops before any write with `outcome: stopped`.
`--phase all` (default) runs every step here. Reject unknown flags.

1. Resolve the primary checkout (first `git worktree list --porcelain` entry), load its config,
   and use configured `knowledge.python` for `python3` examples. Probe `gh auth status`.
   Infer an **open** PR from the current branch only when no number was supplied. With an explicit
   number accept OPEN or MERGED; reject drafts and CLOSED-without-merge.
2. Fetch PR identity/head/base/state, derive the configured ticket key from its branch, and
   fetch the full ticket with ticket-system. Find the matching owned run marker/runtime in the
   primary `.claude/notion-dev/`. Resume that invocation, preserving review budgets and completed
   operations. Exhaustion uses `references/review-accounting.md`, never a fresh budget.
   Start with `workflow.py resume-view --state <existing-state>`, not the previous conversation.
   A legacy flow marker or pre-schema-5 runtime stops before any write:
   "removed in notion-dev 2.0.0; finish this run with notion-dev 1.x".
3. For a lean run, follow lean-intake's resume/ownership rules and phases.md's adoption rules.
   If no prior runtime exists, create one with `workflow.py preflight` and `runtime.py init`,
   save the full source and inventory, and establish requirements readiness for an OPEN PR.
   A MERGED PR can enter recording recovery without pretending unmet requirements are met.
4. **OPEN:** (`--phase review|all`) use the actual PR worktree and branch. If missing, fetch
   and create a detached worktree, then `gh pr checkout <pr>` there; this supports fork PRs without assuming
   `origin/<headRefName>` exists. Confirm it matches the PR's current HEAD; enter it
   per lean-intake's Session placement.
   Recover retained context/evidence, register changed requirements honestly, and invoke
   `notion-dev:review-and-merge`. Never rebuild a completed plan.
5. **MERGED:** (`--phase record|all`) skip review and merge entirely. Confirm merge SHA/base
   from GitHub. Recover the persisted structured review result and requirement evidence; if unavailable, inspect PR
   records and source. Missing verdicts remain unknown—do not tick AC from a merge alone.
6. (`--phase record|all`) Read `references/record.md` and run that exact shared routine
   inline, using the existing journal to reconcile or skip completed operations. No copied cleanup/status
   implementation and no replacement record agent. On the `internal` lane (runtime `lane`)
   write no epic and capture knowledge only when the session learned something.
7. Run the workspace closeout pass, report actual outcomes and evidence paths, then mark the
   owned marker complete through `workflow.py complete --state "$RUNTIME_STATE" --marker "$RUN_MARKER"`.
   On failure preserve work, mark stopped with cause, and report the
   exact resume path. No requirement to create a disposable test project. Either way, first write the
   `references/result.md` result with `workflow.py result-write --project "$REPO_ROOT" --from -` (JSON on stdin).

Before invoking review in step 4 or recording in step 6, bind the verified PR using:
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" resume-pr --project "$REPO_ROOT" --preflight <preflight-marker> --ticket <key> --state "$RUNTIME_STATE" --worktree <pr-worktree> --branch <pr-branch>
```
Add `--merged` only after GitHub confirmed MERGED; this allows recording after the worktree
has already been removed. Save the returned marker as RUN_MARKER. Preserve the original
runtime and invocation identity.

Waits, questions and a large paused run follow phases.md. Never override a user's no-agent or
no-merge instruction.
