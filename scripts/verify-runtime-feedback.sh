#!/usr/bin/env bash
# The mechanisms the client issue logs forced into these plugins.
#
# `notion-dev:issue-log` writes a runtime deviation into every client repo at the
# moment it happens; `feedback-harvest` reads those logs and applies what is
# warranted. Each assertion below pins one mechanism that a *measured* client
# failure put there — not a phrasing someone liked, but the specific rule whose
# absence a real run demonstrated.
#
# WHY THESE NEED A HARNESS AT ALL
#
# Every one of them is a rule about a case that looks like a non-event. A
# contentless agent report reads as an agent with nothing to say; an empty
# `requested_reviewers` reads as a request that never landed; a `--body` of `@-`
# exits 0. Text that guards a silent failure is exactly the text a later edit
# trims as noise, because nothing visibly breaks when it goes. The client log
# that recorded each one is reset after its harvest, so once these lines are gone
# there is no artifact left that would notice.
#
# These are standing invariants of the skills, not change-scoped checks, so this
# harness carries no version floor to go stale. The seats these rules guard live
# in this repo's own `.claude/skills/review-and-merge` (the quick-dev plugin's
# plan-review, flow-triage and develop were retired in 2.0.0, with their pins).
#
# Run from anywhere: ./scripts/verify-runtime-feedback.sh
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0

ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# Assertions come from the shared library, like every other harness here.
. ./scripts/lib/assert.sh
. ./scripts/lib/instruction-view.sh

plugin_of() {
  case "$1" in
    .claude/skills/*) echo repo-local ;;
    *) basename "$(dirname "$(dirname "$(dirname "$1")")")" ;;
  esac
}

# ---------------------------------------------------------------------------
# A zero-byte agent result is its own failure shape
# ---------------------------------------------------------------------------
# Measured across five occurrences in one client, up to the current plugin
# version: dispatched subagents signalled idle with no payload at all. Every
# dispatch site described its failure as output that "lacks the required
# sections", which does not cover an empty result — so a caller reading "agent
# went idle" as "agent finished" records a review that never happened.
#
# The nudge that recovers it is the subtle half. One run recovered six seats for
# six with a single follow-up message; another, same host and version, recovered
# neither of two. So the nudge is mandatory AND insufficient, and a rule that
# states only the first half is worse than none — it licenses "nudge once, then
# trust the result", which converts this condition into a false clean.
# ---------------------------------------------------------------------------
# review-and-merge — the completeness gate's degradation
# ---------------------------------------------------------------------------
# Every default in that paragraph was stated per criterion, so on a standalone
# run with no criteria file it produced zero items — a gate whose charges 2 and 3
# never ran reported nothing wrong. Measured against a PR body carrying eight
# checkable factual assertions, none read by an independent party.
#
# The correlated-failure rule is the other half: the fallback for a dead reviewer
# is itself a subagent, so on a host where subagent delivery is broken, losing
# the configured reviewer leaves no degradation path at all.
rm_sites=0
for S in .claude/skills/review-and-merge/SKILL.md; do
  [ -f "$S" ] || continue
  n=$(plugin_of "$S")
  # notion-dev's lean skill is checked by verify-lean-workflow.sh.
  rm_sites=$((rm_sites + 1))
  L=$(total_lines "$S")

  echo "== $n review-and-merge — completeness degradation =="

  assert_present "$n: the degradation is keyed to the failed charge, not to the criteria list" \
    "$S" 1 "$L" '\*\*Key the degradation to which charge failed, not to the criteria list\.\*\*'

  assert_present "$n: per-criterion indexing degrades to a no-op at zero criteria" \
    "$S" 1 "$L" 'silently degrades to a \*\*no-op\*\* when `CRITERIA-TOTAL` is `0`'

  assert_present "$n: charges 2 and 3 are independent of whether any criteria exist" \
    "$S" 1 "$L" 'independent of whether any criteria exist'

  assert_present "$n: an undispatchable verifier raises one item for the charges themselves" \
    "$S" 1 "$L" '\*\*one item for the charges themselves\*\*'

  assert_present "$n: that item is \`blocked\` and names charges 2 and 3 as unrun" \
    "$S" 1 "$L" '`blocked — charges 2 and 3 did not run'

  assert_present "$n: an empty item list on a degraded gate reads as a clean gate" \
    "$S" 1 "$L" 'reports `degraded` with an empty item list, which reads as a clean gate'

  assert_present "$n: the interactive branch carries the charges item at any criteria count" \
    "$S" 1 "$L" 'the charges item above, always and regardless of the criteria count'

  assert_present "$n: the non-interactive branch carries the charges item too" \
    "$S" 1 "$L" 'per criterion \*\*together with the charges item above\*\*'

  assert_present "$n: neither per-mode branch may drop the charges item" \
    "$S" 1 "$L" '\*\*The charges item is never dropped by either branch'

  echo "== $n review-and-merge — reviewer and fallback are correlated =="

  assert_present "$n: a dead reviewer and a dead fallback are not independent conditions" \
    "$S" 1 "$L" '\*\*A dead reviewer and a dead fallback are not independent conditions\.\*\*'

  assert_present "$n: the fallback is itself a dispatched subagent" \
    "$S" 1 "$L" 'the fallback \*is\* a dispatched subagent'

  assert_present "$n: losing both seats stops before the merge instead of self-reading the diff" \
    "$S" 1 "$L" '\*\*stop before the merge and report it\*\* rather than substituting your own'

  # ---------------------------------------------------------------------------
  # review-and-merge — a copilot review that is exclusively a refusal
  # ---------------------------------------------------------------------------
  # The codex branch always had this rule; the copilot branch had only a rule for
  # a rejected *request*. A 2xx review whose body is only an inability-to-review
  # notice therefore matched nothing. Measured in two clients.
  echo "== $n review-and-merge — copilot refusal review =="

  assert_present "$n: a copilot review that is exclusively an inability-to-review notice is a signal" \
    "$S" 1 "$L" 'A \*\*submitted review that is exclusively an inability-to-review notice\*\*'

  assert_present "$n: the exclusivity guard keeps a review carrying findings a normal round" \
    "$S" 1 "$L" 'The \*\*exclusivity guard\*\*: a normal review that merely mentions an error'

  assert_present "$n: a refusal review is \`reason=error\`, never \`not-configured\`" \
    "$S" 1 "$L" '`reason=error`, \*\*not\*\* `not-configured`'

  assert_present "$n: the error classification governs reporting, not retrying the reviewer" \
    "$S" 1 "$L" '\*\*The distinction is about what this run reports, never about retrying the reviewer in it\*\*'

  assert_present "$n: a refusal review still switches permanently to the local loop" \
    "$S" 1 "$L" 'never re-trigger the configured reviewer again this run'

  # ---------------------------------------------------------------------------
  # review-and-merge — an empty requested_reviewers is evidence of nothing
  # ---------------------------------------------------------------------------
  # On some repos the bot is never surfaced under .users[], so the pending check
  # and the POST's own 2xx body both read empty for the whole life of a live
  # request, with no error anywhere. Four rounds across three PRs in one client;
  # one run came within a judgment call of recording not-configured and
  # discarding a working cross-model review.
  echo "== $n review-and-merge — empty requested_reviewers =="

  assert_present "$n: an empty \`requested_reviewers\` is evidence of nothing" \
    "$S" 1 "$L" 'an empty `requested_reviewers` is$'

  assert_present "$n: the neither branch is inconclusive rather than a retry verdict" \
    "$S" 1 "$L" '\*\*Neither is not a verdict\*\* — it is inconclusive, and the'

  assert_present "$n: the neither branch never retries the post on its own" \
    "$S" 1 "$L" 'Do \*\*not\*\* retry the post from this state'

  assert_present "$n: the POST's own 2xx response body carries the same empty array" \
    "$S" 1 "$L" 'the POST.s \*\*own 2xx response body\*\* carries'

  assert_present "$n: \`not-configured\` is never concluded from an absence" \
    "$S" 1 "$L" '\*\*Never conclude `not-configured` from an absence\.\*\*'

  assert_present "$n: the issues timeline is consulted before re-requesting" \
    "$S" 1 "$L" '\*\*Confirm with the issues timeline before re-requesting\.\*\*'

  assert_present "$n: a repo that never lists Copilot cannot use the confirmed-gone test" \
    "$S" 1 "$L" '\*\*On a repo where this endpoint never lists Copilot at all, that "genuinely gone" test is'

  assert_present "$n: the timeline is not a pending marker for the silence rule" \
    "$S" 1 "$L" '\*\*The timeline does not substitute for the pending check here\.\*\*'

  assert_present "$n: an indeterminate pending state polls to the bound instead of re-triggering" \
    "$S" 1 "$L" '\*\*indeterminate, never "confirmed gone"\*\*'

  assert_present "$n: the timeline reviewer login is \`Copilot\`, not the bot form" \
    "$S" 1 "$L" '`Copilot` — note \*\*that\*\* login, not `copilot-pull-request-reviewer'

  assert_count "$n: the timeline read is a \`review_requested\` event on the requested reviewer (the before and after reads)" \
    "$S" 1 "$L" 'select\(\.event == .{0,2}review_requested' 2

  assert_present "$n: the timeline read filters on the \`Copilot\` reviewer login" \
    "$S" 1 "$L" 'select\(\.requested_reviewer\.login == "Copilot"\)'

  assert_present "$n: an unfiltered timeline read is the stale-comment bug in a new place" \
    "$S" 1 "$L" 'correlate with this attempt.s baseline — an unfiltered read is$'

  assert_present "$n: only an event absent from the pre-post snapshot proves this attempt landed" \
    "$S" 1 "$L" 'Non-zero → \*\*this attempt\*\* landed'

  # ---------------------------------------------------------------------------
  # review-and-merge — a poll read that fails is not silence
  # ---------------------------------------------------------------------------
  # The rule existed for the trigger re-read but not at the poll, which is where
  # it was actually violated: a poll is a loop, and the cheapest loop body
  # suppresses its own errors. Measured: silence reported across a full 20-poll
  # window while the review had landed ~5 minutes in.
  echo "== $n review-and-merge — a failed poll read is not silence =="

  assert_present "$n: every poll read must succeed before it is allowed to mean anything" \
    "$S" 1 "$L" '\*\*Every poll read must succeed before it is allowed to mean anything'

  assert_present "$n: a poll read's stderr is never suppressed and never falls through" \
    "$S" 1 "$L" '\*\*Never redirect a poll read.s stderr away'

  assert_present "$n: \`reason=silent\` may only be reached from reads that succeeded" \
    "$S" 1 "$L" '`reason=silent` is a claim that the reviewer did not respond'

  assert_present "$n: the failed-poll-read retry is bounded, or the rule deadlocks the run" \
    "$S" 1 "$L" '\*\*Bound that retry, or this rule deadlocks the run\.\*\*'

  assert_present "$n: a sustained outage would otherwise let neither the silence timeout nor the cap fire" \
    "$S" 1 "$L" 'neither the silence timeout nor the round cap can ever fire'

  assert_present "$n: the bound is 3 retries, then stop and report the API unavailable" \
    "$S" 1 "$L" 'retry a failed poll read at most .{0,4}3 .{0,4}times with a short backoff.*stop and report the API as unavailable'

  # ---------------------------------------------------------------------------
  # review-and-merge — the local review loop's own zero-byte case
  # ---------------------------------------------------------------------------
  assert_present "$n: the local loop discards an empty reviewer output, not only an unusable one" \
    "$S" 1 "$L" 'no parseable findings at all\) \*\*or empty\*\*'

  assert_present "$n: the local loop nudges once before discarding a zero-byte result" \
    "$S" 1 "$L" '\*\*A zero-byte result is its own failure shape\*\*, distinct from a malformed one'
done

[ "$rm_sites" -ge 1 ] \
  && ok "the repo-local review-and-merge was checked ($rm_sites)" \
  || bad "expected at least 1 review-and-merge skill, walked $rm_sites"

# The pending-request reference carries the same empty-is-not-evidence rule, and
# it is the file the skill points callers at for this check. notion-dev keeps it in its own
# copilot-pending.md, read only when the reviewer is Copilot; the repo-local copy in github-api.md.
for G in plugins/*/skills/review-and-merge/references/copilot-pending.md .claude/skills/review-and-merge/references/github-api.md; do
  [ -f "$G" ] || continue
  # github-api.md sits one level deeper than SKILL.md, so name the plugin from the skill dir.
  n=$(plugin_of "$(dirname "$(dirname "$G")")/SKILL.md"); L=$(total_lines "$G")
  echo "== $n pending-review check — the pending endpoint may never list Copilot =="

  assert_present "$n pending-review check: on some repos the endpoint never lists Copilot at all" \
    "$G" 1 "$L" '\*\*On some repos this endpoint never lists Copilot at all\*\*'

  assert_present "$n pending-review check: a definite \`NOT_PENDING\` is not evidence the request failed" \
    "$G" 1 "$L" '`NOT_PENDING` is therefore \*\*not\*\* evidence the request failed'

  assert_count "$n pending-review check: the timeline confirms the request landed (the before and after reads)" \
    "$G" 1 "$L" 'select\(\.event == .{0,2}review_requested' 2

  assert_present "$n pending-review check: the timeline read filters on the \`Copilot\` reviewer login" \
    "$G" 1 "$L" 'select\(\.requested_reviewer\.login == "Copilot"\) \| \.id\]'

  assert_present "$n pending-review check: presence alone is not evidence the request landed" \
    "$G" 1 "$L" 'presence alone is not$'

  assert_present "$n pending-review check: the timeline login is \`Copilot\`, not the bot form" \
    "$G" 1 "$L" 'The login to match is `Copilot`, \*\*not\*\* `copilot-pull-request-reviewer'
done

# ---------------------------------------------------------------------------
# ticket-system — Notion escapes the brackets it hands back
# ---------------------------------------------------------------------------
# The escape tolerance was stated only for the title prefix. The two other
# read-back sites carry the same brackets: an unescaped Resolution Log parse
# finds zero entries on a populated log, so epic-update's idempotency check can
# never fire and a recovery invocation appends a duplicate entry.
TS=$(instruction_view ticket-system)
TSREAD=$(instruction_view ticket-reads)
TSCREATE=plugins/notion-dev/skills/ticket-system/references/create-ops.md
if [ -f "$TS" ]; then
  L=$(total_lines "$TS")
  LREAD=$(total_lines "$TSREAD")
  LCREATE=$(total_lines "$TSCREATE")
  echo "== ticket-system — escaped brackets bind every read-back =="

  assert_present "ticket-system: the escaping binds every read-back, not just the title" \
    "$TSCREATE" 1 "$LCREATE" 'bracket form this plugin writes, not just the title'

  assert_present "ticket-system: this is the canonical statement the other sites cite" \
    "$TSCREATE" 1 "$LCREATE" 'This is the$'

  assert_present "ticket-system: an unescaped Resolution Log parse defeats \`already-recorded\`" \
    "$TSCREATE" 1 "$LCREATE" '`already-recorded`$'

  assert_present "ticket-system: the consequence is a duplicated log entry, not lost work" \
    "$TSCREATE" 1 "$LCREATE" 'entry\*\*\. Per-follow-up `PROVENANCE` dedup still prevents duplicate'

  # The canonical rule stays in create-ops.md; the Tasks-update site moved with refreshEpicTasks.
  TSREFRESH=plugins/notion-dev/skills/ticket-system/references/refresh-tasks.md
  assert_present "ticket-system: an unescaped write fails with No matches found (the canonical rule)" \
    "$TSCREATE" 1 "$LCREATE" '`validation_error: No matches found`'
  assert_present "ticket-system: an unescaped write fails with No matches found (the Tasks-update site)" \
    "$TSREFRESH" 1 "$(total_lines "$TSREFRESH")" '`validation_error: No matches found`'

  assert_present "ticket-system: the Resolution Log parse tolerates the escaped bracket form" \
    "$TSREAD" 1 "$LREAD" '`## Resolution Log`.*\*\*Tolerate the backslash-escaped bracket form\*\*'

  assert_present "ticket-system: the Tasks line update matches the escaped bracket form too" \
    "$TSREFRESH" 1 "$(total_lines "$TSREFRESH")" '\*\*When updating an existing line rather than'

  # ---------------------------------------------------------------------------
  # ticket-system — a 404 on the configured database is a workspace binding
  # ---------------------------------------------------------------------------
  # A run hard-stopped with the configured ids perfectly correct: the session was
  # authenticated to a different workspace. The dangerous half is the obvious
  # recovery — a workspace-scoped search by key — because ticket-key prefixes are
  # not globally unique, and the reachable workspace held a different project's
  # tickets under the same prefix.
  echo "== ticket-system — a 404 is a workspace binding, not a wrong id =="

  assert_present "ticket-system: a 404 on the configured database is ambiguous among three causes" \
    "$TSREAD" 1 "$LREAD" 'is ambiguous — report$'

  assert_present "ticket-system: \`notion-fetch \"self\"\` names the bound workspace without proving a mismatch" \
    "$TSREAD" 1 "$LREAD" '\*\*`notion-fetch "self"` names the workspace the session is bound to; it does not prove the'

  assert_present "ticket-system: only a read resolving the database elsewhere confirms a mismatch" \
    "$TSREAD" 1 "$LREAD" 'resolves the database elsewhere confirms a workspace mismatch'

  assert_present "ticket-system: the lookup is never widened to recover from it" \
    "$TSREAD" 1 "$LREAD" '\*\*Never widen the lookup to recover from it\.\*\*'

  assert_present "ticket-system: ticket-key prefixes are not globally unique" \
    "$TSREAD" 1 "$LREAD" 'ticket-key prefixes are$'
fi

EU=plugins/notion-dev/skills/epic-update/references/with-followups.md
if [ -f "$EU" ]; then
  L=$(total_lines "$EU")
  assert_present "epic-update: step 1a's parse is the reason the escape tolerance matters" \
    "$EU" 1 "$L" 'it tolerates the backslash-escaped bracket'
fi

# ---------------------------------------------------------------------------
# A dispatch that never returns is a third failure shape
# ---------------------------------------------------------------------------
# The two shapes above both END — an agent errors, or it goes idle — which is
# what lets a rule inspect what came back. Measured in a client: five dispatches
# across two seats stayed in `running` state and never emitted, two of them
# stopped only after 75 and 50 minutes. A check written against a delivered
# result cannot fire on one that never arrives, so without a bound the seat waits
# forever and nothing says the seat is empty. The `ListAgents` tell and the bound
# are both load-bearing: the tell is what distinguishes looping from merely slow,
# and the bound is what ends it.
# The same shape at review-and-merge's two seats, which have their own failure
# paths (one replacement then stop; the Degradation path with its charges item).
for S in .claude/skills/review-and-merge/SKILL.md; do
  [ -f "$S" ] || continue
  n=$(plugin_of "$S")
  # notion-dev's lean skill is checked by verify-lean-workflow.sh.
  L=$(total_lines "$S")
  echo "== $n review-and-merge — a seat that never returns =="

  assert_present "$n review-and-merge: a seat that never returns is a third failure shape" \
    "$S" 1 "$L" 'A seat that never returns is a third failure shape'

  assert_present "$n review-and-merge: the ListAgents tell is stated here too" \
    "$S" 1 "$L" '`ListAgents` reporting the same agent as "started <1m ago"'

  assert_present "$n review-and-merge: the wait is bounded before the seat's failure path is taken" \
    "$S" 1 "$L" '\*\*Bound the wait\*\*'

  assert_present "$n review-and-merge: an unbounded wait is named as the defect" \
    "$S" 1 "$L" 'An unbounded wait is the defect'
done

# ---------------------------------------------------------------------------
# The last gate before an irreversible merge
# ---------------------------------------------------------------------------
# Measured in a client: the all-threads-resolved re-read produced no output when
# it shared a shell batch with the merge — a multi-line GraphQL string did not
# survive the quoting — and the batch merged anyway. The standing rule that a
# failed read is never evidence is stated four times in this skill already, and
# nowhere at the one gate whose mistake cannot be undone.
for S in .claude/skills/review-and-merge/SKILL.md; do
  [ -f "$S" ] || continue
  n=$(plugin_of "$S")
  # notion-dev's lean skill is checked by verify-lean-workflow.sh.
  L=$(total_lines "$S")
  echo "== $n review-and-merge — gate 2 is its own command =="

  assert_present "$n review-and-merge: the thread query never shares a shell invocation with the merge" \
    "$S" 1 "$L" 'never in the same shell invocation as the merge'

  assert_present "$n review-and-merge: an empty result at gate 2 is a failed read, not a pass" \
    "$S" 1 "$L" 'treat an empty result as a failed read rather than a pass'

  assert_present "$n review-and-merge: a multi-line GraphQL string does not reliably survive batched quoting" \
    "$S" 1 "$L" 'does not reliably survive quoting when it shares a batch'

  assert_present "$n review-and-merge: earlier evidence is not a substitute — the gate is the re-read" \
    "$S" 1 "$L" 'the gate is the re-read'
done

# ---------------------------------------------------------------------------
# A silently ignored filter is not a multi-hit
# ---------------------------------------------------------------------------
# Measured in a client on three separate runs: a rows-mode `number_equals` filter
# on the id column returned five unrelated rows of the SAME database with
# `has_more: true` and no error, while SQL mode with a bound parameter returned
# the one intended row each time. The project-scoping guardrail cannot catch it —
# those rows carry the same pinned scopeProperties, being the same project's
# tickets — so verifying the resolved id is the only thing standing in the way.
TS=$(instruction_view ticket-system)
TSREAD=$(instruction_view ticket-reads)
TSCREATE=plugins/notion-dev/skills/ticket-system/references/create-ops.md
if [ -f "$TS" ]; then
  L=$(total_lines "$TS")
  LREAD=$(total_lines "$TSREAD")
  LCREATE=$(total_lines "$TSCREATE")
  echo "== notion-dev ticket-system — id lookup =="

  assert_present "ticket-system: the resolved page's idProperty is verified on every path, not only the fallback" \
    "$TSREAD" 1 "$LREAD" 'on every path, not only the fallback'

  assert_present "ticket-system: a structured filter can be silently ignored rather than rejected" \
    "$TSREAD" 1 "$LREAD" 'can be \*\*silently ignored\*\*'

  assert_present "ticket-system: an ignored filter is indistinguishable from a genuine multi-hit" \
    "$TSREAD" 1 "$LREAD" 'indistinguishable at the call site from a genuine multi-hit'

  assert_present "ticket-system: the project-scoping guardrail does not catch it" \
    "$TSREAD" 1 "$LREAD" 'step 2 does not catch it'

  assert_present "ticket-system: more than one row, or has_more, is never resolved by taking the first row" \
    "$TSREAD" 1 "$LREAD" 'is never resolved by taking the first row'

  # ---------------------------------------------------------------------------
  # refreshEpicTasks never creates the section it refreshes
  # ---------------------------------------------------------------------------
  # `upsertSection` creates an absent section, which is right for an epic this
  # plugin wrote and wrong for one it was pointed at. Measured in a client: a
  # curated, hand-authored task list would have gained a second ~50-item
  # auto-generated list beside it, disagreeing from the first status change with
  # nothing on the page saying which governs. `refreshAcceptanceCriteria` already
  # declines for exactly this reason; the asymmetry was the defect.
  echo "== notion-dev ticket-system — refreshEpicTasks =="
  # The operation has its own reference since 2.0 (record loads it without the creation manual).
  TSREFRESH=plugins/notion-dev/skills/ticket-system/references/refresh-tasks.md

  assert_present "ticket-system: refreshEpicTasks returns without writing when there is no or a duplicate ## Tasks section" \
    "$TSREFRESH" 1 "$(total_lines "$TSREFRESH")" 'If the epic page has no `## Tasks` section, or two, warn once and return without writing[.]'

  assert_present "ticket-system: upsertSection creating an absent section is the mechanism being guarded" \
    "$TSREFRESH" 1 "$(total_lines "$TSREFRESH")" 'which \*creates\* a section that is absent'

  assert_present "ticket-system: refreshAcceptanceCriteria is cited as the sibling that already declines" \
    "$TSREFRESH" 1 "$(total_lines "$TSREFRESH")" 'already declines for the same reason'

  assert_present "ticket-system: creating the section belongs to create-task, never to a refresh" \
    "$TSREFRESH" 1 "$(total_lines "$TSREFRESH")" 'never to a refresh'

  assert_present "ticket-system: the operations table records the no-op too" \
    "$TS" 1 "$L" '\*\*No-op when the epic has no `## Tasks` section\*\*'

  # ---------------------------------------------------------------------------
  # An absent MCP tool family is a session failure, not a configuration one
  # ---------------------------------------------------------------------------
  # fetchTicket is the first Notion action of every command, so the whole
  # family's absence surfaces here — and the obvious reading (bad config, bad
  # credentials, wrong database) sends the user to re-run init, which fixes
  # nothing. Measured in a client: the hand-run proxy completed OAuth discovery
  # and connected, which localised the fault to the session's own MCP client.
  echo "== notion-dev ticket-system — absent MCP tool family =="

  assert_present "ticket-system: no registered mcp__notion__ tool is a session-level connection failure" \
    "$TSREAD" 1 "$LREAD" 'that is a session-level connection failure'

  assert_present "ticket-system: the user is not sent to /notion-dev:init for it" \
    "$TSREAD" 1 "$LREAD" 'do not send the user to `/notion-dev:init`'

  assert_present "ticket-system: one command discriminates — run the server's own launch command by hand" \
    "$TSREAD" 1 "$LREAD" '\*\*One command discriminates:\*\*'

  assert_present "ticket-system: a successful hand-run proxy confines the fault to this session's MCP client" \
    "$TSREAD" 1 "$LREAD" "confined to this session's MCP client connect"
fi

# ---------------------------------------------------------------------------
# A reviewer the repo cannot reach times out on every run
# ---------------------------------------------------------------------------
# Measured in a client: the reviewer was switched to Codex, the Codex app had no
# access to that repository, and every trigger since went unanswered. Each run
# paid the full 15-minute round bound before the designed local fallback, and
# nothing in the timeout report pointed at the repo-side cause, so the next run
# paid it again. The fix is the report naming the prerequisite, and init saying
# what Codex needs the way it already says what Copilot needs.
RR=plugins/notion-dev/references/reviewer-recovery.md
INIT=plugins/notion-dev/commands/init.md
if [ -f "$RR" ] && [ -f "$INIT" ]; then
  echo "== notion-dev reviewer recovery — a timeout names the repo-side prerequisite =="
  LRR=$(total_lines "$RR")
  LINIT=$(total_lines "$INIT")

  assert_present "reviewer-recovery: the timeout report names the reviewer's repo-side prerequisite" \
    "$RR" 1 "$LRR" "timeout report names the reviewer's repo-side prerequisite"

  assert_present "reviewer-recovery: for Codex that is the Codex GitHub app with access to this repository" \
    "$RR" 1 "$LRR" 'for Codex, the Codex GitHub app installed with access to this repository'

  assert_present "reviewer-recovery: for Copilot that is Copilot code review enabled" \
    "$RR" 1 "$LRR" 'for Copilot, Copilot code review enabled for the repo or org'

  assert_order "reviewer-recovery: the prerequisite rule follows the reason=timeout bound" \
    "$RR" 1 "$LRR" \
    "reason=timeout bound" 'At the bound, report reason=timeout' \
    "prerequisite rule" "timeout report names the reviewer's repo-side prerequisite"

  assert_present "init: the Codex choice states the Codex GitHub app must reach this repo" \
    "$INIT" 1 "$LINIT" 'the Codex GitHub app must be installed with access to this repo'
fi

# ---------------------------------------------------------------------------
# The issue log's own conformance rules
# ---------------------------------------------------------------------------
# Every rule here was forced by a live client log that violates it: two
# signatures each carrying two `##` sections, a recurrence note filed under a
# neighbouring signature while its own entry undercounted, a hard-wrapped
# `Effect` line beginning `## `, and four entries that copied their class into
# the `Kind` field. None of these is repairable after the fact — the log is
# append-only by design — so each has to be prevented at the write. The
# mechanical ones (one-line fields, the last of duplicate headings, a note in
# its own section that still counts) are issue_log.py's, proven by
# scripts/tests/test_issue_log.py through verify-prose-scripts.sh; the
# judgment ones stay prose and are pinned here.
IL=plugins/notion-dev/skills/issue-log/SKILL.md
if [ -f "$IL" ]; then
  L=$(total_lines "$IL")
  echo "== notion-dev issue-log — entry conformance =="

  assert_present "issue-log: Kind is not the signature's class" \
    "$IL" 1 "$L" "\*\*.Kind. is not the signature's class\.\*\*"

  assert_present "issue-log: the two vocabularies are distinguished by the question each answers" \
    "$IL" 1 "$L" 'answers \*did the run continue\?\*'

  assert_present "issue-log: a materially different condition gets its own signature, not a second section under the same one" \
    "$IL" 1 "$L" '\*\*Give it a different signature, not a second section under the same one\*\*'

  assert_present "issue-log: the discriminator is subject to the same redaction rules as the signature" \
    "$IL" 1 "$L" 'subject to every redaction'
fi

# ---------------------------------------------------------------------------
echo
if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
  exit 0
fi
echo "$fails CHECK(S) FAILED"
exit 1
