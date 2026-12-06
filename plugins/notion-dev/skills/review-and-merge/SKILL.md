---
name: review-and-merge
description: Review and merge a ticket PR with one independent code/completeness review, reusable evidence and bounded delta checks.
---

# review-and-merge

Inputs: PR number; optional --non-interactive, --criteria-file, --pre-merge-check; caller
REPO_ROOT, RUNTIME_STATE, RUN_MARKER and authoritative source/inventory when available.
Standalone use resolves the primary checkout/config and establishes source/readiness first.
A pre-schema-5 runtime or legacy build-flow run stops before any write, never reset:
"removed in notion-dev 2.0.0; finish this run with notion-dev 1.x".

Use configured knowledge.python for all `python3` examples. Native Windows runs in Git Bash.
Load `workflow.py guide --stage dispatch` before dispatch and `--stage review` for review
preparation. No mandatory external build-framework skill.

## 1. Resolve and stabilize

Fetch the PR's state, draft flag, actual base/head/mergeability and configured reviewer.
Reject closed-unmerged/draft PRs; a MERGED PR returns its confirmed merge facts without another
merge. Work in the PR worktree, not primary. Require a clean committed branch; preserve unrelated
edits. Honor user prohibitions on merge, agents, reviewers or provider writes.

Read the primary config: reviewer codex/copilot, git.mergeStrategy, git.preMergeChecks,
reviewsCap. Missing reviewer: ask interactively; otherwise use codex and report the default.
Do not rewrite config. Default external round cap is 3 on the lean path; honor an explicitly
configured positive integer. A cap never permits merging unresolved mandatory work.

Read `references/github-api.md` in THIS skill for paginated comments/reviews and GraphQL
threads. A failed read is not an empty result. Check all existing human/bot findings before
triggering another review; never reply twice or reapply an already-applied fix.

Fetch the actual PR base. Reconcile branch/base safely before final tests; never retarget, nor
force-push outside the merge turn. Configured preparation that changes code precedes the
review freeze.
Run configured verification through `workflow.py verify`; reuse valid passing receipts.

## 2. Configured external review

Record runtime stage `external-review` and update the owned marker.
Before EVERY trigger snapshot the known IDs: `workflow.py review-seen --pr <pr>` (fixed path);
for Copilot also snapshot matching review_requested timeline event IDs. Save pre-call UTC
and current HEAD. Unset/invalid JSON is a failed read, not `[]`.
Correlate new responses by ID, never by timestamp. Inline comments
belong to review IDs, not the issue-comment snapshot.

Codex: comment `@codex review`. Copilot: request
`copilot-pull-request-reviewer[bot]` via the GitHub requested_reviewers endpoint; when the
reviewer is Copilot, read `references/copilot-pending.md` for its pending and landed checks.
Accept Codex connector responses; Copilot's review object and inline comments use different
logins—use the API reference to correlate them. Only a response attributable to this request
and current reviewed HEAD counts. Capture trigger time/response IDs and reviewed SHA.

Wait in the script, never by polling (Bash timeout 600000 ms; exit 1: nothing new, run again):
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" await-review --pr <pr>` (reads that snapshot).
On `changed`, read all pages of review summaries, inline comments and issue comments. For
Copilot use the REST requested_reviewers endpoint, not `gh pr view reviewRequests`, to tell
slow from absent. A trigger error has an unknown outcome: reread its effects before retrying;
never blind-retry a mutating API call.

If there is a transport/auth/rate-limit failure or reviewer silence, load
`${CLAUDE_PLUGIN_ROOT}/references/reviewer-recovery.md` for bounded recovery/fallback.
Do not infer “not configured” from a status code or a failed read. Once switched to local
review, do not retrigger that external seat during this run. If the user prohibited fallback,
stop rather than substituting a reviewer.

For findings, read `${CLAUDE_PLUGIN_ROOT}/references/review-findings.md` before triage.
Evaluate suggestions against code and requirements; do not implement speculative/cosmetic churn
just to clear comments. Maintain ABSORBED / FILED / DROPPED / BLOCKED with evidence.
Mandatory ticket requirements cannot be waived by any label; scope reduction needs user authority.
A genuine external blocker needs its cause/unblocker, not a newly invented follow-up ticket.

Fix accepted findings in this PR, validate through the shared runner, commit/push, and resolve
threads after replies are posted and verified. Re-trigger only after source changed and within
the external cap. If there is nothing actionable, finish this loop. A stopped/exhausted loop
with unresolved mandatory work is a stop, not a merge. No final-sweep review is needed when
there are no deferred candidates; when candidates exist, apply the findings reference's bounded
sweep before the final evidence boundary, including independent review of any resulting code.

## 3. One combined independent internal review

Record runtime stage `internal-review` and update the owned marker.
This replaces separate whole-branch-code and completeness agents. It is also
the local fallback when the external seat is unavailable; do not run another overlapping local
agent first. Its obligations include code quality, not only AC checking.

Before the first internal review, refresh the full ticket after this run's start/Implementation
writes. On schema 5 use `capture-ticket --page <notion-page-uuid> --config <primary-config>`;
schema 4 keeps `ticket-source` on the raw fetch. Reconcile the inventory; this puts
our bookkeeping changes before the evidence freeze, not into a post-review delta.
Never discard new human requirements while reconciling. Then freeze the authoritative ticket, inventory, committed diff against the actual PR base, live PR
body and verification receipt/log references outside the worktree. Run readiness. Prepare
role `completeness` through `workflow.py review-prepare`, using the exact command/archived-output
rules in the review guide, including its typed `review-inputs` and claim checks.
It verifies the committed tree first. Add `--previous <accepted-worker>` for delta.
Dispatch by lane with the generated context.json: `notion-dev:reviewer` (product lane) or
`notion-dev:reviewer-light` (internal lane). A `models.review-<lane>` override is the Agent
`model` parameter. The worker writes findings to the packet's submission file; the session reads `workflow.py review-check` counts only.
The review guide owns its code_review, full-source/inventory, test isolation, edge-case and
claims/caveats/triage charges. Cover every requirement, including prerequisites outside AC;
preserve release-only obligations. A failed check is an honest nonpassing result, not malformed output.

Freeze author-written ticket narrative until recording. Continue live status/ownership
checks and property updates, but keep review-history/Implementation corrections in the canonical
local decision record until the post-merge write. Never ignore human changes in those sections.

The reviewer may run targeted tests when a concrete doubt warrants them, but starts from existing
applicable logs. Source references are retrieval entry points, not files to read in full.
Use the packet's publication/host-return contract and runtime wait/acceptance rules; repair format
in the same worker. No state.json reads or path guessing. Parent follows
`references/review-accounting.md`: consume the index, page and judge every finding, then accept.

Resolve real citations. Use the canonical rendered COMPLETENESS_REPORT/REVIEW_REPORT and triage
ledger, not duplicate prose. Checked empty findings means NONE; unverified blocks merge. Preserve
the packet's original contract. Accepted results supply status; new material claims require review.

When findings require changes, register `correction-needed` BEFORE source edits, batch fixes and
formatting, COMMIT, then use `workflow.py review-prepare --previous <accepted-worker>` to verify
and freeze the final revision. Never review a post-commit tree against a pre-commit receipt.
A PR-body-only correction with unchanged
code checks changed claims and indirect effects; carry forward independently verified unaffected
verdicts with valid evidence. Do not rerun a full review merely to generate new prose.
Broader uncertainty requires full review within two-full/two-delta budgets. Exhaustion stops;
`references/review-accounting.md` permits one explicitly authorized correction review, never a reset.

Before delta complete review-accounting's correction-batch over code/docs/current PR body;
pass `--corrections` to preparation. Keep Notion narrative in accepted recording facts.

Resolve baseline citations BEFORE delta. Follow `references/boundaries.md`'s compact publication:
start with input diffs/source hunks/prior judgments, retrieve affected sections, check indirect
effects on EVERY requirement, and recheck stale/unknown evidence. Omitted inputs inherit;
`--remove-input` is explicit. Honor `correction_reuse` for unchanged code/dependencies rather than
retesting for a report field. Keep audits, corrected claims, release obligations and technical
delta in the generated `recording` fields. Old packet contracts remain unchanged.

Empirical claims use stable IDs and actual revision-bound receipts. Required mutations run on
real tests, never replicas/predictions. Cite evidence once; keep review histories out of PR strings.
Delta names affected claims first, reusing unaffected judgments only after indirect-impact checks.
Gate `invalidations` names stale evidence: recover verified archives or recheck affected claims,
not automatically the whole branch. Never overwrite reviewed evidence or waive required tests.

## 4. Final gates and merge

Run the completion pass of `notion-dev:session-closeout` plus caller `--pre-merge-check` and
configured `git.preMergeChecks`. Consume current evidence; a phase change alone needs no new
suite. Any check that changes source/claims invalidates relevant evidence and returns
through review.

Read `references/merge-turn.md`, then merge inside the turn (Bash timeout 600000 ms):
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" merge-turn take --ticket <key>
git fetch origin <base> && git rebase origin/<base>
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" verify --project "$REPO_ROOT" --state "$RUNTIME_STATE" --worktree "$WORKTREE"
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pr_gate.py" check --project "$WORKTREE" --pr <pr> --head <reviewed-head> --base <base> --body-file <pr-body.md>
```
In the turn:
1. Re-fetch the authoritative ticket and refresh its source file through step 3's guarded
   full-fetch receipt. Changed requirement-bearing content invalidates inventory/review even
   when the criterion count is unchanged; never edit the ticket to pass the gate.
2. `pr_gate.py` (`<pr-body.md>`: the reviewed body) runs alone, never with the merge;
   `passed: false` blocks. `reasons`: base movement gets the reference's rechecks; pending
   checks wait per the reference, then rerun. Triage new review bodies/PR comments, late
   external ones too; every absorbed finding has a real fix.
3. Schema 4/5: `runtime.py --state "$RUNTIME_STATE" refresh-ticket --worker <accepted-review-id>`,
   then a NEW full notion-fetch of its exact page. Schema 5 finishes with `capture-ticket
   --worker <accepted-review-id> --request <token>` (from this session's transcript). Schema 4
   keeps `refresh-ticket` with --request, --response and --call-id per references/runtime.md.
   Status queries and old local copies do not qualify. Failed/changed/stale receipts block.
   Re-inventory/review changed requirements; if only the 5-minute receipt expired, fetch again
   without repeating unchanged review. For typed packets run `workflow.py review-check` per
   boundaries first; changed PR facts need review. Then `runtime.py --state "$RUNTIME_STATE" merge-gate --worker <accepted-review-id> --worktree "$WORKTREE"`
   must pass.
4. Respect explicit user merge approval conditions. Confirm (not `held`: stop), merge, release:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" merge-turn confirm
   gh pr merge <pr> --<strategy> --match-head-commit <reviewed-head>
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" merge-turn release
   ```
   On error re-read state before retrying; the merge may already have happened.

Confirm MERGED and actual merge SHA/base. Delete only the remote PR branch where authorized;
local worktree/branch cleanup belongs to the shared record routine. Do not delete unmerged work.
Persist the structured review, evidence paths and human report under the invocation and
`$REPO_ROOT/.claude/notion-dev/review-report-<key>.md`; ensure THIS write succeeded, not merely
that an older file exists. Return PR/merge facts and triage lists to the caller. No post-merge
re-review loop.

## Safety

Failed reads, empty results and missing evidence never authorize merge. Do not fabricate clean
verdicts, tick unverified AC, or reduce validation to meet a time/token target. Stop on unsafe
conflicts or missing authority, preserving all artifacts and the exact resume command.
