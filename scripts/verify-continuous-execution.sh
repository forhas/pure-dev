#!/usr/bin/env bash
# Non-interactive runs must not hand the turn back.
#
# `--non-interactive` was specified in both plugins as "never pause for user
# input ... self-answer" — a rule about QUESTIONS. Ending the turn is not a
# question, so nothing forbade it, and two client runs on the same day stopped
# mid-`Phase 4` with a `Next: ...` line and no question asked: one after
# `writing-plans` returned, one after `plan-review` returned. Nothing was
# logged either, because a run cannot observe its own ending.
#
# Three mechanisms close that, and this harness pins all three:
#
#   1. Every non-interactive entry point states that the mode also means
#      *never hand back*, and names the `Next:` shape as the defect.
#   2. (retired with quick-dev 2.0.0: develop's suppression of
#      `superpowers:writing-plans`' `## Execution Handoff`.)
#   3. (retired with notion-dev 2.0.0: the legacy ticket's resume recorded
#      `unexpected:run-ended-mid-phase`; no lean path emits it, so the row and its
#      README promise went. The lean Stop hook is exercised by verify-stop-guard.sh.)
#
# Standing invariant, not a change-scoped check: no baseline beyond the one
# release that shipped it.
#
# Run from anywhere: ./scripts/verify-continuous-execution.sh
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
NI=$ND/commands/new-info.md
RM=.claude/skills/review-and-merge/SKILL.md
SIG=$ND/skills/issue-log/references/signatures.md
NDREADME=$ND/README.md
GUARD=$ND/references/stop-guard.md

# ---------------------------------------------------------------------------
echo "== the rule, at every non-interactive entry point =="
# ---------------------------------------------------------------------------
# One phrasing, three orchestrators. Keyed on the mechanism — the two halves of
# what the mode means, and the shape of the failure — never on a whole sentence.
for f in "$RM"; do
  assert_has "$f: non-interactive mode is never hand back, not only never ask" \
    "$f" 'non-interactive mode is *never hand back*, not only *never ask*'
  assert_has "$f: names the \`Next: <the thing you were about to do>\` stopping shape" \
    "$f" '`Next: <the thing you were about to do>` and then stops'
  assert_has "$f: announcing it instead of doing it is the defect" \
    "$f" 'announcing it *instead of doing it* is the defect'
done

assert_has "$NI: the run does not end its turn between epics or between steps" \
  "$NI" 'do not end your turn between epics, between steps'
assert_has "$NI: a stopping line naming what comes next is not a question" \
  "$NI" 'and then stopping is not a question'

# The rule is worthless if it does not say what DOES end the run — an
# unqualified "never stop" would swallow the real stop conditions.
for f in "$RM"; do
  assert_has "$f: only the stop conditions this skill names explicitly end the run" \
    "$f" 'The only things that end a non-interactive run are the stop conditions this skill names explicitly'
done

# review-and-merge is mostly waiting, so every return reads like a stopping
# point. Name the shape rather than the general rule, or the next editor reads
# the general rule as already covered by the "never pause" sentence above it.
for f in "$RM"; do
  assert_has "$f: the skill is unusually exposed because it is mostly waiting" \
    "$f" 'This skill is unusually exposed, because it is mostly waiting'
  assert_has "$f: stopping before the sweep or the gates leaves a PR reviewed and not merged" \
    "$f" 'leaves a pull request that is reviewed and not merged with nobody watching'
done


# ---------------------------------------------------------------------------
echo "== no registry row for a signature nothing emits =="
# ---------------------------------------------------------------------------
# 2.0.0: the legacy ticket's resume was the only emitter of this row.
assert_lacks "signature registry has no \`unexpected:run-ended-mid-phase\` row" \
  "$SIG" '| `unexpected:run-ended-mid-phase` |'

# ---------------------------------------------------------------------------
echo "== the rule names the mechanism that enforces it =="
# ---------------------------------------------------------------------------
# Prose shipped alone in 0.28.1 and did not hold, so its page must name the
# hook. (2.0.0 removed the legacy ticket's marker prose this section also pinned;
# the hook itself is exercised by verify-stop-guard.sh.)
assert_has "stop-guard.md documents the \`Stop\` hook" \
  "$GUARD" 'enforced by a `Stop` hook this plugin ships'
# Per MARKER, not per run, since 0.30.0: the counter is keyed by the marker
# filename, so Phase 1's preflight marker and Phase 2.1's run marker count
# separately and a run can spend the cap twice, in two disjoint windows. The
# README has to say which, or the bound it states is not the bound that holds.
assert_has "stop-guard.md states the block bound" \
  "$GUARD" 'at most **3 blocks per marker per'
assert_has "stop-guard.md states the staleness bound" \
  "$GUARD" '**2 hours** stale'
assert_has "stop-guard.md: the guard blocks only the session that owns the run" \
  "$GUARD" 'owns the run** — a second parallel ticket'
# Both hooks or neither: the Stop half without the SessionStart half is a guard
# that skips every marker. Match one line — the README hard-wraps.
assert_has "stop-guard.md: ownership comes from the \`SessionStart\` hook" \
  "$GUARD" 'Ownership comes from a second hook: a `SessionStart` hook'
assert_has "stop-guard.md: without that half every marker records an empty owner" \
  "$GUARD" 'half every marker records an empty owner and the guard skips all of them'

# ---------------------------------------------------------------------------
echo "== documents and release =="
# ---------------------------------------------------------------------------
assert_has "notion-dev README links the page of the stop guard" "$NDREADME" '(references/stop-guard.md)'
assert_has "stop-guard.md: \`--non-interactive\` means two things, not one" \
  "$GUARD" '`--non-interactive` means two things, not one'
# 2.0.0: no lean path records `unexpected:run-ended-mid-phase`, so neither the registry
# nor the README may promise the detection.
assert_lacks "stop-guard.md no longer promises \`unexpected:run-ended-mid-phase\`" \
  "$GUARD" '`unexpected:run-ended-mid-phase`'
# The guard's coverage claim is the part a user acts on. Left at "from Phase 2
# on", the README would describe a rule that covers every phase and a mechanism
# that covers most of them, with nothing saying which phases are which.
assert_has "stop-guard.md: the whole of a ticket run carries a marker, intake included" \
  "$GUARD" 'The whole of a ticket run carries a marker, intake included'
assert_has "stop-guard.md names the preflight marker shape, \`runs/preflight-<session>-<invocation>.json\`" \
  "$GUARD" '`runs/preflight-<session>-<invocation>.json`'
assert_has "stop-guard.md says the per-invocation token stops a second run inheriting the counter" \
  "$GUARD" "it starts to count its refusals from zero"
assert_has "stop-guard.md: the claim retires it when it writes the other" \
  "$GUARD" 'the claim retires it'
assert_has "stop-guard.md: every stop before the handover writes \`state: stopped\` into it first" \
  "$GUARD" 'writes `state: stopped` into the first marker'
assert_has "stop-guard.md: the two markers count separately, so a run can spend the cap twice" \
  "$GUARD" 'so that is up to six in one run'

assert_version_above "notion-dev version bumped above the pre-change 0.28.0" \
  "$ND/.claude-plugin/plugin.json" 0.28.0

echo
if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "$fails CHECK(S) FAILED"
  echo
  echo "This harness pins the continuous-execution contract: a --non-interactive"
  echo "run never hands the turn back, and a mid-phase end is recorded by the"
  echo "next resume. If a failure above is a deliberate change, change the"
  echo "assertion with it — in the same commit, with the reasoning."
fi
exit $(( fails > 0 ? 1 : 0 ))
