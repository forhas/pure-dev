# Finish a run — review and merge, or record

`/notion-dev:work` reads this file when `route` says `review` (the PR `pr` is open) or `record` (it is
merged and not everything is recorded). It continues the ticket's run. It does not change requirements, skip review, or authorize deployment. Never override a user's
no-agent or no-merge instruction.
Read `${CLAUDE_PLUGIN_ROOT}/references/phases.md` first (adoption, phase ends, questions, waits).
`--phase review` runs steps 1–4 and stops after a confirmed merge: result `phase-done`, `merge_sha`.
`--phase review` also reads `${CLAUDE_PLUGIN_ROOT}/references/review-phase.md`.
`--phase record` needs MERGED and takes the MERGED path (steps 1–3, 5–7; `resume-pr --merged`).
`--phase all` (default) runs every step here.

1. Resolve the primary checkout (first `git worktree list --porcelain` entry) and load its
   config. `key`, `pr` and `state` come from `route`; do not look for another PR. Run
   `workflow.py preflight` as lean-intake says; `--non-interactive` there arms the Stop hook.
2. Fetch the PR's head and base. Resume the run whose runtime is `state`, preserving review budgets and
   completed operations. Exhaustion uses `references/review-accounting.md`, never a fresh budget.
   Start with `workflow.py resume-view --state <state>`, not the previous conversation.
3. Follow lean-intake's resume/ownership rules and phases.md's adoption rules. With no prior
   runtime (`state` is empty), create one with `runtime.py init`. OPEN: read the ticket, save its
   inventory and establish requirements readiness. MERGED: bind the PR first (below), then read the ticket.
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
   inline, reconciling or skipping completed operations from the existing journal, with no record agent. On the `internal` lane (runtime `lane`)
   write no epic-page entry and capture knowledge only when the session learned something
   (approved follow-ups still go through `epic-update`: record.md step 3).
7. (`--phase record|all`) Read `${CLAUDE_PLUGIN_ROOT}/skills/session-closeout/references/phase-closeout.md`
   and run its workspace pass; report actual outcomes and evidence paths; record.md's close marks the run complete. On failure preserve work, mark stopped with cause, and report
   the exact resume path. Either way, first write the `references/result.md` result with
   `workflow.py result-write --project "$REPO_ROOT" --from -` (JSON on stdin).

Before step 4's review or step 6, bind the PR:
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" resume-pr --project "$REPO_ROOT" --preflight <preflight-marker> --ticket <key> --state "$RUNTIME_STATE" --worktree <pr-worktree> --branch <pr-branch>
```
Add `--merged` to record a merged PR; the script looks the merge up on GitHub, and the worktree may already
be gone. A session that has just merged its own PR runs `resume-pr --merged` before it runs `ticket` again.
Exit 1 with `passed: false`: stop with its `reason`. `--take-over` only after the owner said yes to a
`take-over`. Exit 2: stop. Save the returned marker as RUN_MARKER. Preserve the original
runtime and invocation identity.
