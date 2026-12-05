#!/usr/bin/env bash
# Structural verification for the completeness gate.
# This repo ships markdown instruction files, not code — these greps are the
# test suite. Run from anywhere: ./scripts/verify-completeness.sh
set -uo pipefail
cd "$(dirname "$0")/.."

ND=plugins/notion-dev
LOCAL=.claude/skills
fails=0

ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# Assertions come from the shared library: `assert_has` there requires the
# literal to occur on EXACTLY ONE line, so a fragment that also appears somewhere
# unrelated fails instead of passing on the wrong line. A literal a document
# repeats on purpose declares its count with `assert_has_n`.
# (cd to the repo root already happened above, so this path is stable.)
. ./scripts/lib/assert.sh
. ./scripts/lib/instruction-view.sh

echo "== spec status =="
SPEC=docs/superpowers/specs/2026-08-28-completeness-design.md
# The spec ships in the same PR as the implementation, so a "not yet implemented"
# status is a stale claim of exactly the kind this change's own gate exists to catch.
assert_lacks "spec status is not stale" "$SPEC" 'Not yet planned or implemented'
assert_has   "spec status names its plan"  "$SPEC" '../plans/2026-08-28-completeness.md'

echo "== Task 1: ticket-system write path =="
TS=$(instruction_view ticket-system)
TSWRITE=$ND/skills/ticket-system/references/write-ops.md
assert_has "ticket-system tables refreshAcceptanceCriteria" "$TS" '| `refreshAcceptanceCriteria` |'
assert_has "refreshAcceptanceCriteria has its own section"  "$TSWRITE" '## refreshAcceptanceCriteria(id, verdicts)'
assert_has "it renders from the criteria file"              "$TS" 'never from the verifier'
assert_has "it owns the Acceptance Criteria format"         "$TS" 'single owner of the `Acceptance Criteria` section'

echo "== Task 2: completeness gate =="
for RM in $LOCAL/review-and-merge/SKILL.md; do
  n=repo-local
  assert_has "$n documents --criteria-file"          "$RM" '--criteria-file'
  assert_has "$n dispatches the verifier"            "$RM" 'the gate needs the verdict before it can decide'
  assert_has "$n states the anti-circularity rule"   "$RM" 'never cite the deliverable'
  assert_has "$n names the Completeness gate"        "$RM" '**Completeness gate**: **Nothing incomplete may be unlabeled at merge.**'
  assert_has "$n resolves citations gate-side"       "$RM" 'the gate resolves every citation'
  assert_has "$n matches code citations by content"  "$RM" 'by content, never by line number'
  assert_has "$n defines the unverified state"       "$RM" 'a third state that is not `met` and not `not-met`'
  # The degraded path splits by WHICH failure occurred. A verifier that never ran
  # says nothing about the work, so its default is `blocked` (external: no check
  # ran), not `file` — filing there records a scope reduction per criterion against
  # work the evidence may fully support. Only a citation that failed to resolve is
  # genuine `unverified`. Collapsing the two is the defect this pair pins.
  assert_has "$n defaults an undispatchable verifier to blocked" "$RM" 'blocked — completeness verifier could not be dispatched'
  # A verifier that RETURNED contract-invalid output twice did run, so the defect
  # is in this gate's prompt/contract/parse — an INTERNAL cause, which `blocked`
  # excludes. Labelling it blocked would merge internally actionable completeness
  # failures into no backlog at all; minting one scope reduction per criterion is
  # the other failure. One item, plus an issue-log entry naming the gate defect.
  assert_has "$n keeps contract-invalid output out of blocked" "$RM" '**That is an internal cause, and `blocked` excludes internal causes**'
  assert_has "$n records contract-invalid output as one file item" "$RM" 'file — verifier output contract-invalid twice'
  # The interactive branch said every unverified criterion becomes an item at the
  # failure kind's default -- which for contract-invalid output reproduced one
  # filed scope reduction per criterion, the exact outcome the single-item rule
  # was written to prevent. Cardinality travels with the kind, both branches.
  assert_has "$n keeps contract-invalid to one item even interactively" "$RM" 'contract-invalid output it is exactly one item for the ticket'
  assert_has "$n keeps unresolved citations unverified"    "$RM" 'unverified — citation did not resolve'
  assert_lacks "$n no longer files on a degraded verifier" "$RM" 'unverified — completeness check degraded'
  assert_has "$n emits the COMPLETENESS key"         "$RM" 'COMPLETENESS:'
  assert_has "$n uses NONE for empty blocks"         "$RM" 'the literal `NONE`'
  assert_has "$n emits the COMPLETENESS-REPORT block" "$RM" 'a **`COMPLETENESS-REPORT`** section'
  assert_has "$n takes the report counts from the gate, not the verifier" \
    "$RM" "the counts a caller consumes are always the gate's, never the verifier's raw ones"
  assert_has "$n requires one verdict per criterion"  "$RM" 'one per criterion, in criteria-file order'

  # The keyed output block itself — the interface all four callers parse. Deleting the
  # block left both harnesses green before these three assertions existed: `COMPLETENESS:`
  # occurs three times, so it survived the block's removal. These literals occur only
  # inside the block.
  assert_has "$n keys the not-met count in its output block"     "$RM" 'CRITERIA-NOT-MET: <n>'
  assert_has "$n keys the unverified count in its output block"  "$RM" 'CRITERIA-UNVERIFIED: <n>'
  assert_has "$n specifies the VERDICTS line shape"              "$RM" '- [<met|not-met|unverified>] <criterion verbatim>'
  # The four rules that were deletable with both harnesses green.
  assert_has "$n re-runs the gate stack unconditionally" "$RM" 'The gate stack then re-runs on the new HEAD,'
  assert_has "$n caps the verifier at two passes" "$RM" 'The verifier runs at most twice.'
  assert_has "$n dispatches artifacts as file paths"     "$RM" 'as **file paths, not inline text**'
  assert_has "$n excludes the implementer's material"    "$RM" 'Pass **nothing** from the implementer'
  # C2: the interactive degraded branch still raises items.
  assert_has "$n raises items even when the user merges past a degraded check" "$RM" 'Whatever the user decides, the failure still becomes an item'
  # I1: the verification output the gate resolves test citations against has a producer.
  assert_has "$n runs verification itself when the loop retained none" "$RM" 'before dispatching, and retains that as `VERIFY_OUTPUT`'
  # I2: pass 2 can still resolve a re-citation into pass 1's own commits.
  assert_has "$n scopes pass 2 to the new commits plus the original diff" "$RM" 'the new commits plus the original diff'
  # I4: the stated limitation, at the gate a reader of the gate meets. The disclaimer
  # literal below is a NEGATION — it survives the removal of the triage rule that is the
  # only thing standing behind the decision to state this limitation rather than fix it.
  # So the rule gets its own anchor, on the sentence that carries it.
  assert_has "$n states that completeness-absorb work is not code-reviewed" "$RM" '`absorb` work is not code-reviewed'
  assert_has "$n keeps the triage rule that mitigates it" "$RM" 'prefer `file` over `absorb` for any'
  # `blocked` has a defined producer rather than being an undefined enum member.
  assert_has "$n defines when the block reads blocked" "$RM" '- **`blocked`** — the check ran and produced at least one item'
done

# Tasks 3 and 4 pinned quick-dev's flow-triage criteria derivation and develop wiring;
# they were retired with quick-dev in 2.0.0.
echo "== Task 5: caller wiring =="
# 2.0.0 removed the legacy notion-dev ticket/finalize/record callers this also pinned.
assert_lacks "repo-local review-and-merge drops the resume case the flow does not have" \
  "$LOCAL/review-and-merge/SKILL.md" 'resumed after its criteria file went missing'

echo "== Task 6b: the spec documents what the implementation does =="
SPEC=docs/superpowers/specs/2026-08-28-completeness-design.md
assert_has "spec names local mode's own gate"           "$SPEC" 'a local-mode Completeness gate, not a duplicate verifier'
assert_has "spec names the Completeness gate as the trailers' producer" \
  "$SPEC" "**The producer is local mode's own Completeness gate**"
assert_has "spec gives the verification output a producer" "$SPEC" 'must be *retained* by whatever ran it'
assert_has "spec scopes pass 2 to the new commits plus the original diff" "$SPEC" 'the new commits plus the original diff'
assert_has "spec raises items on the interactive degraded branch" "$SPEC" 'Whatever the user decides, every unverified criterion still becomes an item'
assert_has "spec disclaims review of completeness-absorb work" "$SPEC" 'That work absorbed at this gate is code-reviewed.'
assert_has "spec states the local-mode freeze weakness honestly" "$SPEC" 'byte-identical to a genuinely complete run'
assert_has "spec defines when the block reads blocked" "$SPEC" '`blocked` means the check ran and produced at least one item'
assert_lacks "spec drops the resume case quick-dev does not have" "$SPEC" 'resumed after its criteria file went missing'

echo "== Task 7: docs, versions, and shared-wording parity =="
assert_has "notion-dev README covers the gate" "$ND/README.md" 'completeness gate'
assert_version_above "notion-dev version bumped" "$ND/.claude-plugin/plugin.json" 0.13.0

# The completeness-report bullet is the interface callers parse; pin it in the one
# review-and-merge copy that still carries the gate.
SHARED_COMPLETENESS_REPORT_BULLET='The report also carries a **`COMPLETENESS-REPORT`** section: the verifier'"'"'s keyed block, with the four `CRITERIA-*` counts restated after citation resolution and each `met` verdict'"'"'s citation replaced by the gate'"'"'s resolution of it — the counts a caller consumes are always the gate'"'"'s, never the verifier'"'"'s raw ones, because the verifier cannot know which of its own citations resolved.'
for RM in $LOCAL/review-and-merge/SKILL.md; do
  n=repo-local
  assert_has "$n keeps the completeness-report bullet in parity with its sibling plugin" "$RM" "$SHARED_COMPLETENESS_REPORT_BULLET"
done

if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "$fails CHECK(S) FAILED"
fi
exit $(( fails > 0 ? 1 : 0 ))
