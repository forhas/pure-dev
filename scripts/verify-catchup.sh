#!/usr/bin/env bash
# Standing invariant: every merge on the base passes a record step. The scan is deterministic code
# (tested); the instructions are wired to the mechanism, not to prose: record runs `catch-up`
# first, and the record commit carries the `Notion-Dev-Recorded:` trailer the scan stops at.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
ND=plugins/notion-dev
RECORD=$ND/references/record.md
CAPTURE=$ND/skills/knowledge/references/capture.md
WORKFLOW=$ND/scripts/workflow.py
CATCHUP=$ND/scripts/catchup.py
EXECUTION=$ND/scripts/execution.py
SCHEMA=$ND/schema/notion-dev.config.schema.json

echo "== catchup.py =="
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_catchup.py'; then
  ok "first-parent scan, trailer bound, default bound, exclusions, CLI"
else
  bad "first-parent scan, trailer bound, default bound, exclusions, CLI"
fi

echo "== call sites =="
assert_present "record runs \`workflow.py catch-up\`" "$RECORD" 1 "$(total_lines "$RECORD")" 'workflow\.py catch-up --project'
assert_present "record names the \`Notion-Dev-Recorded:\` trailer the scan starts from" "$RECORD" 1 "$(total_lines "$RECORD")" '^`Notion-Dev-Recorded:` trailer in that window'
assert_present "record: result \`notes\` take the count of ticketless merges, never the list (500-char cap)" "$RECORD" 1 "$(total_lines "$RECORD")" 'The result `notes` take the count \("N merges without a ticket"\)'
assert_present "record passes \`--recorded <sha>\` to \`knowledge-commit\`" "$RECORD" 1 "$(total_lines "$RECORD")" 'knowledge-commit` as `--recorded <sha>`'
assert_present "capture passes \`--recorded\` to \`knowledge-commit\`" "$CAPTURE" 1 "$(total_lines "$CAPTURE")" 'knowledge-commit --project .* --recorded <merge-sha>'
assert_present "the \`catch-up\` CLI is registered" "$WORKFLOW" 1 "$(total_lines "$WORKFLOW")" 'add_parser\("catch-up"'
assert_present "the CLI takes \`--recorded\`" "$WORKFLOW" 1 "$(total_lines "$WORKFLOW")" 'add_argument\("--recorded"'
assert_present "the scan reads the \`Notion-Dev-Recorded\` trailer" "$CATCHUP" 1 "$(total_lines "$CATCHUP")" '^TRAILER = "Notion-Dev-Recorded"'
assert_present "the record commit writes the \`Notion-Dev-Recorded: \` trailer" "$EXECUTION" 1 "$(total_lines "$EXECUTION")" '"Notion-Dev-Recorded: " \+ r'
assert_present "the schema declares \`catchup\`" "$SCHEMA" 1 "$(total_lines "$SCHEMA")" '"catchup": \{'

echo
if [ "$fails" -eq 0 ]; then
  echo "All checks passed."
else
  echo "$fails CHECK(S) FAILED"
fi
exit $((fails > 0))
