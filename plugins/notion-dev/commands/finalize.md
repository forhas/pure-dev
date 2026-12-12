---
description: Resume an existing ticket PR at its first incomplete review or recording stage.
argument-hint: "[<pr-number>] [--phase review|record|all] [--non-interactive]"
---

# /notion-dev:finalize

A resume entrypoint, not a second implementation of ticket/review/record. It does not change
requirements, skip review, or authorize deployment. Never override a user's no-agent or
no-merge instruction. Invoke only at the user's request or as recovery within an
authorized ticket/next-task/run-epic run. `python3` is the configured `knowledge.python`.
Read `${CLAUDE_PLUGIN_ROOT}/references/phases.md` first (adoption, phase ends, questions, waits).
`--phase review` runs steps 1–4 and stops after a confirmed merge: result `phase-done`, `merge_sha`.
`--phase review` also reads `${CLAUDE_PLUGIN_ROOT}/references/review-phase.md`.
`--phase record` needs MERGED and takes the MERGED path (steps 1–3, 5–7; `resume-pr --merged`);
an OPEN PR stops before any write with `outcome: stopped`.
`--phase all` (default) runs every step here. Reject unknown flags.

1. Resolve the primary checkout (first `git worktree list --porcelain` entry) and load its
   config. Probe `gh auth status`. Infer an **open** PR from the current branch only when no
   number was supplied. With an explicit number accept OPEN or MERGED; reject drafts and
   CLOSED-without-merge.
2. Fetch PR identity/head/base/state, derive the configured ticket key from its branch, and
   fetch the full ticket with ticket-system `fetchTicket`. Find the matching owned run marker/runtime in the
   primary `.claude/notion-dev/` and resume that invocation, preserving review budgets and
   completed operations. Exhaustion uses `references/review-accounting.md`, never a fresh budget.
   Start with `workflow.py resume-view --state <existing-state>`, not the previous conversation.
   A legacy flow marker or pre-schema-5 runtime stops before any write:
   "removed in notion-dev 2.0.0; finish this run with notion-dev 1.x".
3. Follow lean-intake's resume/ownership rules and phases.md's adoption rules. With no prior
   runtime, create one with `workflow.py preflight` and `runtime.py init`, save the full source
   and inventory, and establish requirements readiness for an OPEN PR.
4. **OPEN:** (`--phase review|all`) use the actual PR worktree and branch. If missing, fetch
   and create a detached worktree, then `gh pr checkout <pr>` there (fork PRs too). Confirm
   it matches the PR's current HEAD; enter it
   per lean-intake's Session placement.
   Recover retained context/evidence, register changed requirements honestly, and invoke
   `notion-dev:review-and-merge`. Never rebuild a completed plan.
5. **MERGED:** (`--phase record|all`) skip review and merge entirely. Confirm merge SHA/base
   from GitHub. Recover the persisted structured review result and requirement evidence; if
   unavailable, inspect PR records and source. Missing verdicts remain unknown—do not tick AC
   from a merge alone.
6. (`--phase record|all`) Read `references/record.md` and run that exact shared routine
   inline, reconciling or skipping completed operations from the existing journal; no copied
   cleanup/status implementation, no record agent. On the `internal` lane (runtime `lane`)
   write no epic-page entry and capture knowledge only when the session learned something
   (approved follow-ups still go through `epic-update`: record.md step 3).
7. (`--phase record|all`) Read `${CLAUDE_PLUGIN_ROOT}/skills/session-closeout/references/phase-closeout.md`
   and run its workspace pass; report actual outcomes and evidence paths; record.md's close marks the run complete. On failure preserve work, mark stopped with cause, and report
   the exact resume path. Either way, first write the `references/result.md` result with
   `workflow.py result-write --project "$REPO_ROOT" --from -` (JSON on stdin).

Before invoking review in step 4 or recording in step 6, bind the verified PR using:
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" resume-pr --project "$REPO_ROOT" --preflight <preflight-marker> --ticket <key> --state "$RUNTIME_STATE" --worktree <pr-worktree> --branch <pr-branch>
```
Add `--merged` only after GitHub confirmed MERGED; this allows recording after the worktree
has already been removed. Save the returned marker as RUN_MARKER. Preserve the original
runtime and invocation identity.
