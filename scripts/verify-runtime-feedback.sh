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
# A Codex summary comment is not a response until it reads Completed
# ---------------------------------------------------------------------------
# Codex posts its summary comment within seconds of the trigger, from the same bot
# login as the review itself, with the status cell reading `Running`. A loop that
# watches only for a new comment from that author fires on the placeholder and
# merges before the review exists. Observed live on two scratch pull requests.
RAM=.claude/skills/review-and-merge/SKILL.md; L=$(total_lines "$RAM")
assert_present "$RAM: the reviewer profile has a row for the not-yet-a-response comment" \
  "$RAM" 1 "$L" '^[|] [*][*]a comment that is not yet the response[*][*] [|]'
assert_present "$RAM: it names the summary marker Codex posts within seconds" \
  "$RAM" 1 "$L" 'Codex posts a .<!-- codex-pull-request-review-summary -->. comment'
assert_present "$RAM: a summary comment counts only once its status reads Completed" \
  "$RAM" 1 "$L" 'is a response only once its Status cell reads .*Completed'
assert_present "$RAM: the placeholder is running, not silent — do not re-trigger" \
  "$RAM" 1 "$L" 'it is running, not silent, so do not re-trigger'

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
# A reviewer the repo cannot reach times out on every run
# ---------------------------------------------------------------------------
# Measured in a client: the reviewer was switched to Codex, the Codex app had no
# access to that repository, and every trigger since went unanswered. Each run
# paid the full 15-minute round bound before the designed local fallback, and
# nothing in the timeout report pointed at the repo-side cause, so the next run
# paid it again. The fix is the report naming the prerequisite, and setup saying
# what Codex needs the way it already says what Copilot needs.
RR=plugins/notion-dev/references/reviewer-recovery.md
INIT=plugins/notion-dev/commands/setup.md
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

  assert_present "setup: the Codex choice states the Codex GitHub app must reach this repo" \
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

  # A name that is cited but not in the registry groups nothing, and a class nobody lists cannot be looked up.
  echo "== notion-dev issue-log — the registry and what cites it =="
  SIG=plugins/notion-dev/skills/issue-log/references/signatures.md
  work=$(mktemp -d "${TMPDIR:-/tmp}/verify-runtime-feedback.XXXXXX")
  trap 'rm -rf "$work"' EXIT
  L1=$(find_line "$IL" 1 "$L" '^[|] Class [|] Use [|]$')
  L2=$(find_line "$IL" $((${L1:-0} + 1)) "$L" '^$')
  sed -n "$((${L1:-1} + 2)),${L2:-1}p" "$IL" | sed 's/^|\([^|]*\)|.*/\1/' | grep -oE '[a-z]+(-[a-z]+)*' >"$work/classes"
  classes=$(tr '\n' '|' <"$work/classes"); classes=${classes%|}
  sed -n 's/^| `\([^`]*\)` |.*/\1/p' "$SIG" >"$work/rows"
  if [ -s "$work/classes" ] && [ -s "$work/rows" ]; then ok "the classes and the registry were read"
  else bad "the classes and the registry were read"; classes=${classes:--}; fi
  sort "$work/rows" | uniq -d >"$work/twice"
  assert_absent "no signature has two rows" "$work/twice" 1 "$(total_lines "$work/twice")" '.'
  grep -vE "^($classes):[A-Za-z0-9_][A-Za-z0-9_-]*\$" "$work/rows" >"$work/odd"
  assert_absent "every registered signature has a class from the list" "$work/odd" 1 "$(total_lines "$work/odd")" '.'
  # The classes of the old ticket store: a name of theirs that an instruction still cites has no row.
  sed -n 's/^[*][*]Names from before 5[.]0[.]0[*][*]\([^)]*\)).*/\1/p' "$SIG" | grep -oE '`[a-z-]+:' | tr -d '`:' >"$work/retired"
  if [ -s "$work/retired" ]; then ok "the retired classes were read"; else bad "the retired classes were read"; fi
  cited="$classes|$(tr '\n' '|' <"$work/retired")"; cited=${cited%|}
  # Cited: in backticks in an instruction, in quotes in a script. The skill itself shows examples.
  {
    grep -rhoE "\`($cited):[a-z][A-Za-z0-9-]*\`" plugins/notion-dev/commands plugins/notion-dev/references \
      plugins/notion-dev/agents plugins/notion-dev/skills --include='*.md' --exclude-dir=issue-log
    grep -hoE "\"($cited):[a-z][A-Za-z0-9-]*\"" plugins/notion-dev/scripts/*.py
  } | tr -d '`"' | sort -u >"$work/cited"
  if [ -s "$work/cited" ]; then ok "cited signatures were found"; else bad "cited signatures were found"; fi
  grep -vxFf "$work/rows" "$work/cited" >"$work/unknown"
  assert_absent "every cited signature has a row" "$work/unknown" 1 "$(total_lines "$work/unknown")" '.'
  grep -vxFf "$work/cited" "$work/rows" >"$work/idle"
  assert_absent "every row is cited by an instruction or a script" "$work/idle" 1 "$(total_lines "$work/idle")" '.'
  for file in odd unknown idle; do sed 's/^/        /' "$work/$file"; done
fi

# ---------------------------------------------------------------------------
echo
if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
  exit 0
fi
echo "$fails CHECK(S) FAILED"
exit 1
