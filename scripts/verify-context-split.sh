#!/usr/bin/env bash
# Context split — progressive disclosure and the delegated record unit.
#
# Spec: docs/superpowers/specs/2026-09-16-notion-dev-context-reduction-design.md
#
# issue-log reads its signature catalogue only when it is about to write an entry, and a
# run reads the format of a follow-up only when it has one.
#
# Standing invariants — no baseline, no version floor. Each goes red the moment
# the mechanism it names stops being in the document.
#
# Run from anywhere: ./scripts/verify-context-split.sh
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
IL=$ND/skills/issue-log/SKILL.md

# ---------------------------------------------------------------------------
echo "== issue-log: the signature catalogue is read on first record =="

assert_present "issue-log defers reading \`references/signatures.md\` to the first entry of the run" \
  "$IL" 1 60 'Read .references/signatures\.md. before writing the first entry'

# ---------------------------------------------------------------------------
echo "== a run loads what it needs =="

for f in commands/work references/run-ticket references/finish-run references/pick-ticket references/drive-epic references/lean-intake \
         references/phases skills/review-and-merge/SKILL skills/knowledge/references/retrieve; do
  assert_absent "$f.md: a run never loads the \`ticket-system\` skill" "$ND/$f.md" 1 "$(total_lines "$ND/$f.md")" 'ticket-system'
done
assert_present "run-ticket links its pull request through \`workflow.py ticket-pr\`, with \`--url\`" "$ND/references/run-ticket.md" 1 "$(total_lines "$ND/references/run-ticket.md")" \
  '`workflow[.]py ticket-pr --state "[$]RUNTIME_STATE" --url <PR URL>`'
assert_present "knowledge retrieve lists the children through \`tickets.py list --epic <epic-id> --json\`" \
  "$ND/skills/knowledge/references/retrieve.md" 1 "$(total_lines "$ND/skills/knowledge/references/retrieve.md")" \
  'one `tickets[.]py list --epic <epic-id> --json`'
assert_present "record reads the packet format only with FILED items (\`references/follow-ups.md\`)" "$ND/references/record.md" 1 "$(total_lines "$ND/references/record.md")" \
  '^With FILED items, first read `.*references/follow-ups[.]md`'

exit $(( fails > 0 ))
