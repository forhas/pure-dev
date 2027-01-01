#!/usr/bin/env bash
# Every change of a ticket, stopped after each of its writes and run again: nothing is made twice and nothing stays
# half done. Apart from verify-ticket-store.sh, because these tests are two thirds of its time.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

PYBIN=${KNOWLEDGE_PY:-python3}
$PYBIN --version >/dev/null 2>&1 || { echo "FAIL: $PYBIN not runnable"; exit 1; }
log=$(mktemp "${TMPDIR:-/tmp}/verify-ticket-repeat.XXXXXX")
trap 'rm -f "$log"' EXIT

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_ticket_store.RepeatTest >"$log" 2>&1
rc=$?
# The count is checked too: a run without tests exits 0 on some interpreters.
if [ "$rc" -eq 0 ] && grep -qE '^Ran [1-9][0-9]* tests? ' "$log"; then
  ok "test_ticket_store.py, RepeatTest: $(grep -E '^Ran ' "$log")"
else
  cat "$log"; bad "test_ticket_store.py, RepeatTest"
fi

ST=plugins/notion-dev/scripts/ticket_store.py
assert_present "the store tells the owner that a stopped change can be run again" "$ST" 1 "$(total_lines "$ST")" '^AGAIN = ".*run it again'

if [ "$fails" -gt 0 ]; then echo "verify-ticket-repeat: $fails FAIL"; exit 1; fi
echo "verify-ticket-repeat: all PASS"
