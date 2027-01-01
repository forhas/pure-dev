#!/usr/bin/env bash
# Executable contracts split from verify-lean-workflow.sh: review repair and scoped execution.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_review_repair.py'; then
  ok "lossless findings, mandatory/advisory gates and authorized bounded recovery"
else
  bad "lossless findings, mandatory/advisory gates and authorized bounded recovery"
fi
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_scoped_execution.py'; then
  ok "scoped delta inputs, publication and ticket changes through the journal"
else
  bad "scoped delta inputs, publication and ticket changes through the journal"
fi
exit $(( fails > 0 ))
