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
#   2. quick-dev's develop, the remaining caller of `superpowers:writing-plans`,
#      suppresses its `## Execution Handoff` — a scripted "Which approach?"
#      hand-back sitting in the middle of a flow that continues past it.
#   3. The signature registry keeps `unexpected:run-ended-mid-phase`. (2.0.0
#      removed the legacy notion-dev ticket/finalize/next-task flows this also
#      pinned; the lean Stop hook is exercised by verify-stop-guard.sh.)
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
QD=plugins/quick-dev
NI=$ND/commands/new-info.md
CT=$ND/commands/create-task.md
RM=$QD/skills/review-and-merge/SKILL.md
DEV=$QD/skills/develop/SKILL.md
SIG=$ND/skills/issue-log/references/signatures.md
NDREADME=$ND/README.md
QDREADME=$QD/README.md

# ---------------------------------------------------------------------------
echo "== the rule, at every non-interactive entry point =="
# ---------------------------------------------------------------------------
# One phrasing, three orchestrators. Keyed on the mechanism — the two halves of
# what the mode means, and the shape of the failure — never on a whole sentence.
for f in "$DEV" "$RM"; do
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

assert_has "$CT: the run does not end its turn between phases" \
  "$CT" 'do not end your turn between phases or after a delegated skill or subagent returns'
assert_has "$CT: a stopping line naming what comes next is not a question" \
  "$CT" 'and then stopping is not a question'

# The rule is worthless if it does not say what DOES end the run — an
# unqualified "never stop" would swallow the real stop conditions.
for f in "$DEV" "$RM"; do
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

# Every enumerated stop list must say it is not closed. Written as exhaustive it
# conflicts with any stop it forgot — a rule against handing back then reads as
# a licence to continue past a hard abort.
for f in "$DEV"; do
  assert_has "$f: the enumerated stop list is illustrative, never exhaustive" \
    "$f" '**This list is illustrative, never exhaustive**'
done


# ---------------------------------------------------------------------------
echo "== writing-plans' Execution Handoff is suppressed at its call site =="
# ---------------------------------------------------------------------------
assert_has "develop suppresses writing-plans' \`## Execution Handoff\`" \
  "$DEV" 'Suppress its `## Execution Handoff`'
assert_has "develop: writing the plan file completes the step — go straight to step 3" \
  "$DEV" 'completes** this step; go straight to step 3'

# Both call sites must say WHY self-answering cannot recover it: the offer ends
# the turn, not the missing answer. Drop that and the next editor "simplifies"
# the suppression back out on the grounds that non-interactive already answers.
for f in "$DEV"; do
  assert_has "$f: the offer ends the turn, not the absence of an answer" \
    "$f" 'what ends the turn is the offer, not the absence of an answer'
  # ...and therefore the self-answer rule CANNOT recover it. ticket.md stated
  # only the first half and drew the opposite conclusion from it, which read as
  # licence to keep the handoff and self-answer it.
  assert_has "$f: a self-answer rule cannot recover the handoff" \
    "$f" 'so a self-answer rule cannot recover it'
done

# ---------------------------------------------------------------------------
echo "== a mid-phase end is recorded on the next resume =="
# ---------------------------------------------------------------------------
# 2.0.0 removed the legacy ticket's 1.2 resume prose this also pinned; the registry
# row is what a lean resume records against.
assert_has "signature registry: the condition lives in the protected re-read" \
  "$SIG" 'in the protected re-read taken before the resume claim rewrote it'
assert_has "signature registry carries the \`unexpected:run-ended-mid-phase\` row" \
  "$SIG" '| `unexpected:run-ended-mid-phase` |'
assert_has "signature registry: the one signature no run can record about itself" \
  "$SIG" 'the one signature no run can record about itself'

# ---------------------------------------------------------------------------
echo "== the rule names the mechanism that enforces it =="
# ---------------------------------------------------------------------------
# Prose shipped alone in 0.28.1 and did not hold, so the README must point at the
# hook. (2.0.0 removed the legacy ticket's marker prose this section also pinned;
# the hook itself is exercised by verify-stop-guard.sh.)
assert_has "notion-dev README documents the \`Stop\` hook" \
  "$NDREADME" 'enforced by a `Stop` hook this plugin ships'
# Per MARKER, not per run, since 0.30.0: the counter is keyed by the marker
# filename, so Phase 1's preflight marker and Phase 2.1's run marker count
# separately and a run can spend the cap twice, in two disjoint windows. The
# README has to say which, or the bound it states is not the bound that holds.
assert_has "notion-dev README states the block bound" \
  "$NDREADME" 'at most **3 blocks per marker per'
assert_has "notion-dev README states the staleness bound" \
  "$NDREADME" '**2 hours** stale'
assert_has "notion-dev README: the guard blocks only the session that owns the run" \
  "$NDREADME" 'owns the run** — a second parallel ticket'
# Both hooks or neither: the Stop half without the SessionStart half is a guard
# that skips every marker. Match one line — the README hard-wraps.
assert_has "notion-dev README: ownership comes from the \`SessionStart\` hook" \
  "$NDREADME" 'Ownership comes from a second hook: a `SessionStart` hook'
assert_has "notion-dev README: without that half every marker records an empty owner" \
  "$NDREADME" 'half every marker records an empty owner and the guard skips all of them'

# ---------------------------------------------------------------------------
echo "== READMEs and release =="
# ---------------------------------------------------------------------------
assert_has "notion-dev README: \`--non-interactive\` means two things, not one" \
  "$NDREADME" '`--non-interactive` means two things, not one'
assert_has "notion-dev README names \`unexpected:run-ended-mid-phase\`" \
  "$NDREADME" '`unexpected:run-ended-mid-phase`'
# The detection is `/notion-dev:ticket`-only — it is the one command with a run
# marker and a resume path. An unqualified promise here would claim it for
# finalize, new-info, create-task and next-task, none of which can emit it.
assert_has "notion-dev README scopes the detection to \`/notion-dev:ticket\` only" \
  "$NDREADME" 'In `/notion-dev:ticket` only'
assert_has "notion-dev README: the other commands get the rule and not the detection" \
  "$NDREADME" 'The other commands get the rule and not the detection'
assert_has "quick-dev README: the flag also never hands the turn back" \
  "$QDREADME" 'It also never hands the turn back'
# The guard's coverage claim is the part a user acts on. Left at "from Phase 2
# on", the README would describe a rule that covers every phase and a mechanism
# that covers most of them, with nothing saying which phases are which.
assert_has "notion-dev README: the whole of \`/notion-dev:ticket\` carries a marker, Phase 1 included" \
  "$NDREADME" 'The whole of `/notion-dev:ticket` carries a marker, including Phase 1'
assert_has "notion-dev README names the preflight marker shape, \`runs/preflight-<session>-<invocation>.json\`" \
  "$NDREADME" '`runs/preflight-<session>-<invocation>.json`'
assert_has "notion-dev README says the per-invocation token stops a second run inheriting the counter" \
  "$NDREADME" "inheriting the first one's spent counter"
assert_has "notion-dev README: Phase 2.1 deletes it the moment it writes the other" \
  "$NDREADME" 'Phase 2.1 deletes it the'
assert_has "notion-dev README: every stop before the handover writes \`state: stopped\` into it first" \
  "$NDREADME" 'writes `state: stopped` into the'
assert_has "notion-dev README: the two shapes count separately, so a run can spend the cap twice" \
  "$NDREADME" 'because the two marker shapes below count separately'

assert_version_above "notion-dev version bumped above the pre-change 0.28.0" \
  "$ND/.claude-plugin/plugin.json" 0.28.0
assert_version_above "quick-dev version bumped above the pre-change 0.15.1" \
  "$QD/.claude-plugin/plugin.json" 0.15.1

echo
if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "$fails CHECK(S) FAILED"
  echo
  echo "This harness pins the continuous-execution contract: a --non-interactive"
  echo "run never hands the turn back, writing-plans' Execution Handoff is"
  echo "suppressed at both call sites, and a mid-phase end is recorded by the"
  echo "next resume. If a failure above is a deliberate change, change the"
  echo "assertion with it — in the same commit, with the reasoning."
fi
exit $(( fails > 0 ? 1 : 0 ))
