#!/usr/bin/env bash
# Executable contracts split from verify-lean-workflow.sh: lifecycle and handoffs.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_lifecycle.py'; then
  ok "scoped lifecycle retrieval, handoffs, typed inputs and approved recording"
else
  bad "scoped lifecycle retrieval, handoffs, typed inputs and approved recording"
fi
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_handoffs.py'; then
  ok "review freshness and efficient handoffs"
else
  bad "review freshness and efficient handoffs"
fi
exit $(( fails > 0 ))
