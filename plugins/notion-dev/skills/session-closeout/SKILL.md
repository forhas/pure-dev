---
name: session-closeout
description: This skill should be used before reporting a session, run, or task as finished — when about to write a final summary, say the work is done, or hand it back. Enumerates every loose end from named sources rather than from memory, forces each into resolved / tracked / blocked, and refuses a report that leaves an actionable item in none of the three.
---

# session-closeout — finish with zero tails

A **tail** is an actionable item a session leaves behind that it could have finished. Tails are
resolved, not reported. This skill runs **before** the final report is written, because a tail
discovered while writing the report is one that gets written down instead of fixed.

The phase sessions (ticket, finalize, review-and-merge) apply these rules from
`references/phase-closeout.md`, which states each without its rationale. Change a rule in both.

## The rule

**Every tail ends in exactly one of three states. There is no fourth.**

| state | meaning | what it requires |
|---|---|---|
| `resolved` | done in this session | the evidence — a commit sha, a passing command, a merged PR |
| `tracked: <url>` | genuinely separate work | a **ticket that exists right now**, with its URL. "I will file it" is not this state |
| `blocked: <cause>` | cannot be finished from here | the **external** cause, named, plus what would unblock it |

"Left for later", "nice to have", "worth flagging", "out of scope for now" are **not states**.
They are the absence of one, phrased so it reads like a decision.

**`blocked` is for external causes only** — a credential the session does not have, a third-party
outage, a service it cannot reach, a decision only the user can make, an approval only a human
can give. It is **not** for work that is merely long, tedious, or unreviewed.
**Time is not a blocker**: if there was time to describe the work, there was time to start it.
A `blocked` item with an internal cause is a tail wearing a label, and it is the single most
common way this rule is defeated.

## When to run — two passes

**A tail whose fix belongs in the pull request has to be found before the merge, not after it.**
The sources in step 1 are ordered by kind, not by timing, and a caller that merges has two
distinct moments to use them:

- **Completion pass — before the merge.** Sources 1, 2, 5, 6 and 7: uncommitted and unpushed
  work, `FILED` items carried forward, deferred trailers, and a fresh verification run. Every one
  of these has a fix that belongs *in the pull request*. **Source 8 is deliberately not here** —
  the finished report does not exist before the merge, so listing it would make this pass an
  impossible gate. Run it
  while the branch is still open — a caller driving `review-and-merge` passes it as a
  `--pre-merge-check` requirement, which is precisely the hook for a condition that must hold
  immediately before the merge command runs.
- **Workspace pass — after cleanup.** Sources 3, 4 and 8: leftover worktrees and branches, open
  pull requests, and the finished draft report — plus the *second half* of source 5, the `FILED`
  items' ticket URLs, which do not exist until the filing step has run. Source 8 is here rather
  than in the completion pass for the same reason: at completion time there is no report to read. These are only *answerable* once the merge and cleanup have
  happened, and none of them is fixed by changing code.

**Running only the workspace pass is the failure this split exists to prevent.** The completion
sources would then be read after the branch was deleted, so a defect the fresh test run turned up
could no longer enter the reviewed pull request — it would need the very second pull request this
whole design exists to avoid, or it would be left sitting on the base branch.

## 1. Enumerate — from sources, never from memory

Do not recall what is outstanding; **query it**. Recall is what produces "one thing left".

Sources 1–4 and 6 are git/gh queries, and one call answers all of them, one key per source
(`python3` stands for `knowledge.python`; Bash timeout 600000 ms):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/closeout.py" sources --project <worktree> --state "$RUNTIME_STATE" --owned <branch>
```

`<worktree>` is the run's worktree, or `$REPO_ROOT` once it is removed; `--owned` once per branch
this run created or pushed to; `--state` only with a runtime. It also
reports `stashes` and `runtime_open` (workers neither accepted nor terminated) — judge those
too. A source named in `errors` was **not read**: that is never an empty source; re-run, and
report it unread rather than clean. The call judges nothing; the rules below decide what is a tail.

1. *(completion)* **Uncommitted work** — key `uncommitted`: the primary checkout and every
   worktree. Non-empty is a tail, with **two exclusions
   that are not exceptions to the rule but a correction of what "this session's tail" means**:

   - **Changes the run recorded as pre-existing** — a flow that was permitted to start against a
     dirty checkout (lean intake's preflight `preexisting_status`; `PREEXISTING_DIRTY` in a
     caller's terms) holds that exact status output. Those lines
     predate the session, are not the session's to resolve, and cannot safely be committed onto a
     feature branch. Subtract them and judge only what remains. Without this, every such run stops
     dead at the completion pass over changes it was explicitly allowed to proceed past.
   - **Worktrees this session does not own** (`owned: false`). Another checkout's uncommitted
     work belongs to whoever is editing it.

   Both exclusions are *reported*, never silently dropped: say which lines were set aside and why,
   so a genuine tail cannot hide behind the word "pre-existing".
2. *(completion)* **Unpushed work** — key `unpushed`, one entry per branch-bearing worktree that
   is not in sync, with its `state`. `ahead` (with the count) and `no-upstream` are tails;
   `unfetchable` is unpushed until a fetch proves otherwise; `diverged` is a tail, and one a plain
   push must not resolve; `behind` is observed, NOT a tail — nothing of this run is unpushed, and
   pushing over it would clobber whoever pushed. A fork branch checked out by `gh pr checkout`
   has no remote-tracking ref, so the call asks its configured push target by direction.

   **Ownership scopes this exactly as it scopes source 1, and for a sharper reason.** Another
   session's ahead-or-never-pushed branch is not this run's tail, and treating it as one is worse
   than noise: the callers' pre-merge gate blocks the merge until every tail is resolved, and the
   only way to "resolve" someone else's unpushed branch is to push it — this pass reaching into
   another session's work to unblock its own merge. Every worktree is enumerated, but **judge** only
   the ones this run owns; report the rest as observed-and-not-judged, so they are visible without
   being actionable.

   **A branch with no upstream is a tail only where pushing is part of the flow.** With no
   `origin` remote every entry is `no-remote`: report each as observed-and-not-judged with
   `no remote — nothing to push to`, and judge nothing under this source. On a run whose flow
   deliberately does not push, the same holds for `no-upstream`. A gate that can never be
   satisfied is one every caller learns to skip.
3. *(workspace)* **Leftover worktrees and branches** — key `worktrees`: every linked worktree,
   and every local branch (the base excepted) whose pull request is `MERGED` or `CLOSED` — read
   from the pull request, because `git branch --merged` is blind to squash merges.

   **Only `MERGED` is evidence the work landed.** A `CLOSED` pull request usually means abandoned,
   not merged, and this pass's resolution for a stale branch is deletion — so treating the two
   alike would delete the only copy of unfinished work. A closed-unmerged branch is a tail of its
   own kind: it takes `tracked:` or `blocked:` and its resolution is a **decision**, never a
   deletion. When this pass is unsure, it keeps the branch; nothing here is worth losing work over.

   **With no pull-request backend there is no reliable ancestry test for a squashed branch** —
   say that rather than substituting one that looks like an answer. A *flow* knows the branch it
   created, so it checks that branch by name. Only a session cleaning up after someone else is
   left guessing, and that case needs a human, not a command.
4. *(workspace)* **Open pull requests this run opened or pushed to** — key `open_prs`,
   correlated by head branch to `--owned`, never listed wholesale. **A bare
   `gh pr list --state open` is wrong here**: in any repository with other contributors it
   returns their pull requests, and each would become this session's tail.

   An owned PR is a tail **unless leaving it open for human review was the session's stated
   deliverable**, in which case it is `resolved` and the report says so. One nobody asked to be
   left open is unfinished work.
5. *(completion, then workspace)* **Issues this session filed**, plus every item in a review
   report's `FILED` list. **Query the set this run recorded, not the repository's open issues** —
   `gh issue list` filters only by explicit flags and nothing in a bare invocation identifies what
   this run created, so listing everything would make every pre-existing issue in the repository
   this session's tail:

   ```bash
   # $FILED_IDS: issue numbers this run created; empty is normal and means nothing was filed.
   for n in $FILED_IDS; do
     gh issue view "$n" --json number,state,url --jq '"\(.number) \(.state) \(.url)"'
   done
   ```

   **A review report's `BLOCKED` list is not part of this source.** Those items are already in
   one of the three states — `blocked`, with the external cause and the unblocker that state
   requires — decided by the triage that produced them (`notion-dev:review-and-merge` `## 2`).
   They pass straight through to the report's `blocked:` lines. Do **not** demand a ticket URL
   for one: that would convert an externally impossible item into a queue entry nobody can
   close, which is precisely what giving it its own disposition was for. Re-judge one only if
   its cause has since cleared, in which case it was never `blocked` and goes back to triage.

   Each `FILED` item needs `tracked:` with its URL — **or the durable record its flow actually uses.**
   A flow with no ticket backend persists `FILED` work as `Deferred:` trailers
   on the squash commit, and in GitHub mode as the PR's own comment record. Demanding a ticket URL
   there would force an ad-hoc issue that the flow neither creates nor reads, or leave the closeout
   permanently unsatisfiable. A trailer or PR record that a later `git log --grep` can find **is**
   durable tracking; what is never acceptable is the item existing only in a report.

   **This one source spans both passes, because filing often happens after the merge.**
   `notion-dev`'s `epic-update` creates follow-up tickets in the record phase, and a trailer-based flow's
   `Deferred:` trailers are written by the squash commit itself — so at completion time the URL
   does not exist yet. The **completion pass** therefore requires only that every `FILED` item is
   carried forward with its criterion number into the list the filing step consumes; the
   **workspace pass** requires the URL, once the filing has actually happened. Demanding the URL
   before the filing step runs would either deadlock the pre-merge gate or force ad-hoc ticket
   creation outside the filing skill, bypassing its epic association and idempotency bookkeeping.
6. *(completion)* **Work already recorded as deferred** — key `deferred`: every `Deferred:` and `Unmet:` trailer on
   this session's commits (`origin/<base>..HEAD` of `<worktree>`).
7. *(completion)* **Verification** — require passing evidence for the full configured suite on
   the current source, command and environment. With RUNTIME_STATE, use `workflow.py verify`
   (configured `knowledge.python`): it reuses applicable receipts and executes missing/stale
   checks. Inspect retained full logs rather than rerunning to generate a report. Declare
   ignored/non-Git inputs; external-state checks without complete freshness evidence rerun.
   With no runtime/receipts, run the suite now. A failing or never-run check is a tail;
   a receipt from different code is not a pass. A phase boundary alone is not invalidation.
8. *(workspace, on the finished draft)* **Your own draft report.** Every caveat, limitation,
   "note that", and unverified claim in it is a tail that has not been assigned a state.

   **This source is worthless unless the draft it reads already exists in final form.** It cannot
   run at completion time — the report does not exist yet — and it cannot run before the workspace
   pass, because the merge, record, cleanup, hook and workspace outcomes are written after that.
   So the order is: **compose the full draft, then run this source and step 2 over it, then send.**
   Inspecting a draft that predates the outcomes, and never re-reading the one actually sent, is a
   zero-tails gate that never sees the artifact it exists to check.

## 2. The phrase check

Search the draft report for these before it goes out — over the **finished** draft, the one that
already carries the merge, cleanup and workspace outcomes, not an earlier version of it:

> "one thing left" · "one honest note" · "worth flagging" · "remaining open"
> "the only remaining item" · "for a follow-up" · "should probably" · "left for later"
> "in a future session" · "not addressed" · "nice to have" · "TODO"

Each hit is a tail that reached the report without a state. **Do not soften the sentence.**
Resolve the item or give it one of the three states. Rewording is the exact failure this check
exists to catch: the phrase is the symptom and the unstated item is the defect, so deleting the
phrase while leaving the item is strictly worse than leaving both.

## 3. Resolve

Work the list. **`resolved` is the default; the other two must be argued for.** Wherever the work
is possible from here — a fix, a cleanup, a validation, a documentation correction, a version
bump, a re-run, a deletion — do it now. The question is never "is this worth another session?"
but "can this be finished in this one?"

Two bounds keep the closeout from running away:

- **Each lifecycle pass runs at most twice.** This is a *retry* bound, and it is counted
  **per pass** — completion may scan twice, and workspace may scan twice. It is not a budget of
  two scans that the two lifecycle passes above consume between them; reading it that way would
  mean a completion tail whose fix surfaced another tail could never be rechecked, since the
  workspace pass would have spent the remaining scan. Resolving items surfaces new ones, and the
  second scan of *that* pass is what covers them. Anything still open after a pass's second scan
  takes `tracked:` with a real URL, or `blocked:` with a named external cause. There is no third
  scan of either pass, and that is what keeps the closeout from becoming the thing that prevents
  the session from ending.
- **Do not start new scope.** A tail is something this session created, touched, or promised. An
  improvement merely *noticed* along the way is not a tail — at most it is a `tracked:` item, and
  usually it is nothing at all. Widening the session to fix everything observed is the opposite
  failure and costs just as much.

## 4. Report

End the final report with a closeout block. Every key appears on every run; a key with nothing to
report takes `0`, never absence:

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

`TAILS-FOUND: 0` is a legitimate and common result: step 1's queries came back empty and the
draft passed step 2. It is not the same as omitting the block, which says only that the closeout
never ran.

**A session with `TRACKED: 0` and `BLOCKED: 0` is finished.** Say so plainly, with no hedge and
no closing caveat — the block above is the caveat, and it is empty. Making that the ordinary
outcome is what this skill is for.
