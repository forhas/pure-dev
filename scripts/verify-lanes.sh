#!/usr/bin/env bash
# Standing invariant: process weight follows what a change touches. The classifier is
# deterministic code (tested), and each call site is wired to the mechanism, not to prose:
# intake classifies, the build end re-checks the lane against the real diff.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
ND=plugins/notion-dev
TICKET=$ND/references/run-ticket.md
INTAKE=$ND/references/lean-intake.md
LANES=$ND/references/lanes.md
SCHEMA=$ND/schema/notion-dev.config.schema.json

echo "== lanes.py =="
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_lanes.py'; then
  ok "classification, high-risk globs, override safety, diff re-check, -z path parsing"
else
  bad "classification, high-risk globs, override safety, diff re-check, -z path parsing"
fi

echo "== call sites =="
assert_present "the build end runs \`workflow.py\` lane-recheck" "$TICKET" 1 "$(total_lines "$TICKET")" 'workflow\.py" lane-recheck'
assert_present "intake records the lane with \`workflow.py lane\`" "$INTAKE" 1 "$(total_lines "$INTAKE")" 'workflow\.py lane`'
assert_present "lanes.md documents the classify command" "$LANES" 1 "$(total_lines "$LANES")" 'workflow\.py" lane --project'
assert_present "lanes.md documents the lane-recheck command" "$LANES" 1 "$(total_lines "$LANES")" 'workflow\.py" lane-recheck --project'
assert_has "the schema declares lanes.highRiskPaths" "$SCHEMA" '"highRiskPaths"'
assert_has "the schema's typeMap names the internal key" "$SCHEMA" 'research, internal)'
assert_has "create-task accepts --type internal" "$ND/commands/create-task.md" '`--type=<type>`'

echo
if [ "$fails" -eq 0 ]; then
  echo "All checks passed."
else
  echo "$fails CHECK(S) FAILED"
fi
exit $((fails > 0))
