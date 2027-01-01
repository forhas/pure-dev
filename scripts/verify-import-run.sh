#!/usr/bin/env bash
# The move from Notion, run and stopped at each step and run again. Apart from verify-import-notion.sh, because
# these tests are more than half of its time.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

PYBIN=${KNOWLEDGE_PY:-python3}
$PYBIN --version >/dev/null 2>&1 || { echo "FAIL: $PYBIN not runnable"; exit 1; }
log=$(mktemp "${TMPDIR:-/tmp}/verify-import-run.XXXXXX")
trap 'rm -f "$log"' EXIT

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_import_notion.RunTests >"$log" 2>&1
rc=$?
# The count is checked too: a run without tests exits 0 on some interpreters.
if [ "$rc" -eq 0 ] && grep -qE '^Ran [1-9][0-9]* tests? ' "$log"; then
  ok "test_import_notion.py, RunTests: $(grep -E '^Ran ' "$log")"
else
  cat "$log"; bad "test_import_notion.py, RunTests"
fi

IM=plugins/notion-dev/scripts/import_notion.py
assert_absent "the move never writes to Notion: no call with \`PATCH\`, \`PUT\` or \`DELETE\`" "$IM" 1 "$(total_lines "$IM")" \
  'notion[.](call|pages)[(]"(PATCH|PUT|DELETE)"'
assert_present "its only \`POST\` to Notion asks for the tickets" "$IM" 1 "$(total_lines "$IM")" \
  'notion[.](call|pages)[(]"POST", "data_sources/%s/query"'
assert_count "no other \`POST\` goes there" "$IM" 1 "$(total_lines "$IM")" 'notion[.](call|pages)[(]"POST"' 1

if [ "$fails" -gt 0 ]; then echo "verify-import-run: $fails FAIL"; exit 1; fi
echo "verify-import-run: all PASS"
