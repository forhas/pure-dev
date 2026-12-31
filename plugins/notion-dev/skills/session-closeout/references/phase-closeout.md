# Phase closeout — the zero-tails rules a phase session applies

The rules of `notion-dev:session-closeout`, for a run-ticket, finish-run or review-and-merge session.
The skill's SKILL.md holds the reason for each rule and is the copy a user-invoked closeout
runs; a rule changed there changes here too.

A **tail** is an actionable item the session leaves behind that it could have finished. It is
resolved, not reported. Run this **before** writing the final report.

## States — exactly one each, there is no fourth

| state | requires |
|---|---|
| `resolved` | the evidence: a commit sha, a passing command, a merged PR |
| `tracked: <url>` | a **ticket that exists right now**, with its URL; "I will file it" is not this state |
| `blocked: <cause>` | the **external** cause, named, plus what would unblock it |

"Left for later", "nice to have", "worth flagging", "out of scope for now" are not states.
**`blocked` is for external causes only**: a missing credential, a third-party outage, an
unreachable service, a decision only the user can make, an approval only a human can give —
never work that is long, tedious or unreviewed. **Time is not a blocker.** If there was time to
describe the work, there was time to start it. An internal-cause `blocked` is a tail wearing a label.

## Two passes

- **Completion pass — before the merge**, while the branch is open: sources 1, 2, 5 (carried
  forward), 6 and 7. review-and-merge runs it as its `--pre-merge-check` requirement.
  **Source 8 is not here**: the report does not exist yet.
- **Workspace pass — after cleanup**: sources 3, 4, 5 (the URLs) and 8.

Running only the workspace pass is the failure the split prevents: a defect the fresh test run
finds could no longer enter the reviewed pull request.

## 1. Enumerate — query, never recall

Sources 1–4 and 6 come from one call (`python3` = `knowledge.python`; Bash timeout 600000 ms):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/closeout.py" sources --project <worktree> --state "$RUNTIME_STATE" --owned <branch>
```

`<worktree>`: the run's worktree, or `$REPO_ROOT` once it is removed; `--owned` once per branch
this run created or pushed to; `--state` only with a runtime. Judge `stashes` and
`runtime_open` (workers neither accepted nor terminated) too. A source named in `errors` was
**not read**: re-run, and report it unread, never clean. The call judges nothing; these rules do.

1. *(completion)* `uncommitted` — non-empty is a tail. Subtract the lines the run recorded as
   pre-existing (lean intake's `preexisting_status`) and skip worktrees with `owned: false`;
   report both exclusions and why, never drop them silently.
2. *(completion)* `unpushed` — `ahead` (with the count) and `no-upstream` are tails;
   `unfetchable` is unpushed until a fetch proves otherwise; `diverged` is a tail no plain push
   may resolve; `behind` is observed, NOT a tail (pushing would clobber whoever pushed). Judge
   only owned worktrees; report the rest as observed-and-not-judged — never push another
   session's branch. Every entry `no-remote`: report each "no remote — nothing to push to" and
   judge nothing here; a flow that deliberately does not push treats `no-upstream` the same.
3. *(workspace)* `worktrees` — linked worktrees and local branches whose pull request is
   `MERGED` or `CLOSED`. Only `MERGED` means the work landed. A closed-unmerged branch takes
   `tracked:` or `blocked:` and is resolved by a decision, never a deletion; when unsure, keep
   the branch. With no pull-request backend, say there is no reliable ancestry test: a flow
   checks the branch it created by name; cleaning up after someone else needs a human.
4. *(workspace)* `open_prs` — only PRs whose head is an `--owned` branch, never a bare open-PR
   list. An owned open PR is a tail unless leaving it open for human review was the stated
   deliverable: then it is `resolved`, and the report says so.
5. *(completion, then workspace)* **Filed items** — the issues this run created and every
   review-report `FILED` item; query the set this run recorded, never the repository's open
   issues (`gh issue view "$n" --json number,state,url` per recorded number; none is normal).
   Completion: every `FILED` item is carried forward, with its criterion number, into the list
   the filing step consumes. Workspace: each has `tracked:` with its URL once filing ran
   (`epic-update` files follow-ups in the record phase), or the durable record its flow uses
   (a `Deferred:` trailer, the PR's comment record) — never only a report line. Demanding the URL
   before filing would force ad-hoc ticket creation outside the filing skill, bypassing its epic
   association and idempotency bookkeeping. The review
   report's `BLOCKED` list is not this source: those items pass straight through as `blocked:`
   lines, no URL demanded; re-judge one only if its cause has cleared (back to triage).
6. *(completion)* `deferred` — every `Deferred:` and `Unmet:` trailer on this session's commits.
7. *(completion)* **Verification** — passing evidence for the full configured suite on the
   current source, command and environment. With RUNTIME_STATE use `workflow.py verify`: it
   reuses applicable receipts and runs missing or stale checks. Inspect retained full logs
   rather than rerunning for a report; declare ignored/non-Git inputs; external-state checks
   without complete freshness evidence rerun. No runtime: run the suite now. A failing or
   never-run check is a tail; a receipt from different code is not a pass; a phase boundary
   alone is not invalidation.
8. *(workspace)* **The finished draft report** — every caveat, limitation, "note that" and
   unverified claim is a tail without a state. Compose the full draft (merge, record, cleanup,
   hook and workspace outcomes included), then run this source and step 2 over it, then send.

## 2. Phrase check — over the finished draft

> "one thing left" · "one honest note" · "worth flagging" · "remaining open"
> "the only remaining item" · "for a follow-up" · "should probably" · "left for later"
> "in a future session" · "not addressed" · "nice to have" · "TODO"

Each hit is a tail without a state. Do not soften the sentence: resolve the item or give it
a state. Deleting the phrase and keeping the item is worse than both.

## 3. Resolve

`resolved` is the default; the other two must be argued. Do the possible now — a fix, cleanup,
validation, documentation correction, version bump, re-run or deletion: the question is "can
this be finished in this session?", never "is it worth another?".

- **Each lifecycle pass runs at most twice**, counted per pass, not a budget the two passes
  share. After a pass's second scan, what is open takes `tracked:` with a real URL or `blocked:`
  with an external cause. No third scan.
- **Do not start new scope.** A tail is what this session created, touched or promised; an
  improvement merely noticed is at most `tracked:`, usually nothing.

## 4. Report

End the final report with this block; every key every run, `0` never absence:

```
CLOSEOUT:
TAILS-FOUND: <n>
RESOLVED: <n>
TRACKED: <n>
BLOCKED: <n>
PASSES: <1|2>
```

then one line per item that is not `resolved`:

```
- tracked: <item> — <url>
- blocked: <item> — <external cause>; unblocked by <what>
```

`TAILS-FOUND: 0` is legitimate. With `TRACKED: 0` and `BLOCKED: 0` the session is finished:
say so plainly, with no hedge and no closing caveat.
