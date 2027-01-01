#!/usr/bin/env bash
# Epic convergence: goal-based closure, filing rules, verified follow-ups, artifact-bound
# PR claims, premise checks and the follow-up circuit breaker. Executable contracts first;
# the assertions below pin that each instruction still routes to its mechanism.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
ND=plugins/notion-dev
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_decomposition.py'; then
  ok "goal closure, filing rules, verified follow-ups, PR artifacts, premises and rate breaker"
else
  bad "goal closure, filing rules, verified follow-ups, PR artifacts, premises and rate breaker"
fi
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_genericity_recheck.py'; then
  ok "genericity boundary regressions"
else
  bad "genericity boundary regressions"
fi
# Each rule is only as real as the helper call the instruction routes to.
assert_has "epic-update decides closure from the goal helper" \
  $ND/skills/epic-update/SKILL.md 'knowledge.py epic-goal --epic <KEY>-<n> --brief'
assert_has "an open external line is reported, not gating: only ticket items gate" \
  $ND/skills/epic-update/SKILL.md 'An open `external:` line never holds an epic open'
assert_has "judgments are validated with the configured threshold" \
  $ND/references/review-accounting.md 'judge-findings --worker <id> --judgments <file> --config <primary-config>'
assert_has "mandatory absorb forbids filing" $ND/references/review-findings.md 'Mandatory absorb — filing is not allowed'
assert_has "intake records premise checks before planning" $ND/references/lean-intake.md 'runtime.py premises'
assert_has "run-ticket applies the scope rules to its plan" $ND/references/run-ticket.md 'references/scope.md'
assert_has "run-ticket renders the PR body with its config" $ND/references/run-ticket.md '--config <config>'
assert_has "picking is bound by the goal recommendation" $ND/references/pick-ticket.md '`recommendation` binds this selection'
assert_has "selection applies the configured follow-up window" $ND/references/scope.md '--window <convergence.rateWindow>'
assert_has "an epic's next ticket comes from \`next_in\`, the rule the tickets command uses too" $ND/scripts/route.py 'model.next_in(board, key)'
FMT=$ND/skills/epic-doc/references/format.md
assert_present "the brief template carries the release ledger" "$FMT" 1 "$(total_lines "$FMT")" '^## Release obligations$'
assert_has "task-breakdown has a re-scope mode" $ND/skills/task-breakdown/SKILL.md '## Re-scope mode'
assert_has "the record stage guide loads the release ledger" \
  $ND/scripts/execution.py '"Release obligations are one ledger"'
assert_has "the reviewer contract charges its own sibling sweep" $ND/scripts/runtime.py 'contract["scope_rules"]'
assert_has "design review reads the project's failure-mode classes" $ND/references/scope.md 'workflow.py failure-modes --config <primary-config>'
assert_has "criterion 3 is measured without generated paths" $ND/references/review-findings.md 'workflow.py changed-lines'
assert_has "intake scans for declared folds" $ND/references/lean-intake.md 'workflow.py fold-scan'
assert_has "a spec change writes the re-scope thread" $ND/skills/epic-doc/references/note.md '**Re-scope pending** —'
assert_has "record prunes on the token overrun too" $ND/skills/epic-doc/references/record.md 'or over its retrieve-token share'
assert_has "the brief budget follows the retrieve budget" $ND/references/scope.md '--retrieve-budget <knowledge.retrieveBudget>'
assert_has "the config schema declares the convergence knobs" $ND/schema/notion-dev.config.schema.json '"nonGoalDestination"'
assert_has "fold discovery does not mistake title search for body search" $ND/references/scope.md 'title/property search is NOT body'
assert_has "folds retain scoped approval" $ND/references/scope.md 'obtain explicit scoped approval'
assert_has "folds consolidate complete requirements" $ND/references/scope.md 'consolidate ALL requirements/constraints/AC'
assert_has "a spec change of this resolution reaches the goal reading" $ND/skills/epic-update/SKILL.md 'add the `Re-scope pending` thread to that copy'
assert_has "a follow-up's place is computed, never chosen" $ND/references/scope.md '`scope.route_followup`, at `record-plan`'
assert_has "a pending spec change vetoes closure" $ND/scripts/knowledge.py '"rescope" if result["rescope_pending"] and open_epic else'
assert_has "breakdown scopes shared history" $ND/skills/task-breakdown/SKILL.md 'do not copy the full'
assert_lacks "file count does not force ticket splitting" $ND/skills/task-breakdown/SKILL.md '>8 files'
exit $(( fails > 0 ))
