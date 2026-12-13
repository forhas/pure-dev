#!/usr/bin/env bash
# scripts/analysis/release-metrics.py on a synthetic transcript; here so Windows runs it too.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_release_metrics.py'; then
  ok "release metrics computed from a synthetic transcript and ledger"
else
  bad "release metrics computed from a synthetic transcript and ledger"
fi
exit $(( fails > 0 ))
