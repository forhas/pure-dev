#!/usr/bin/env bash
# The ticket store against a fake GitHub: every test but those of verify-ticket-repeat.sh. A standing invariant.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

PYBIN=${KNOWLEDGE_PY:-python3}
$PYBIN --version >/dev/null 2>&1 || { echo "FAIL: $PYBIN not runnable"; exit 1; }
log=$(mktemp "${TMPDIR:-/tmp}/verify-ticket-store.XXXXXX")
trap 'rm -f "$log"' EXIT

# Read from the module, so that a new class runs here without being named.
classes=$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -c '
import unittest, test_ticket_store as m
print(*["test_ticket_store." + n for n, c in vars(m).items() if isinstance(c, type) and issubclass(c, unittest.TestCase)
        and c.__module__ == m.__name__ and n not in ("Base", "RepeatTest")])' | tr -d '\r')
# shellcheck disable=SC2086
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest $classes >"$log" 2>&1
rc=$?
# The count is checked too: a run without tests exits 0 on some interpreters.
if [ "$rc" -eq 0 ] && grep -qE '^Ran [1-9][0-9]* tests? ' "$log"; then
  ok "test_ticket_store.py: $(grep -E '^Ran ' "$log")"
else
  cat "$log"; bad "test_ticket_store.py"
fi

REP=scripts/verify-ticket-repeat.sh
assert_present "the tests left out here run in the other harness: \`RepeatTest\`" "$REP" 1 "$(total_lines "$REP")" '-m unittest test_ticket_store[.]RepeatTest '

if [ "$fails" -gt 0 ]; then echo "verify-ticket-store: $fails FAIL"; exit 1; fi
echo "verify-ticket-store: all PASS"
