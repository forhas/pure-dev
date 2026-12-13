#!/usr/bin/env bash
# Standing invariant: CI's Windows shards together run every harness exactly once.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fails=0
ok() { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_shards.py'; then
  ok "shard partition, argument and failure behaviour"
else
  bad "shard partition, argument and failure behaviour"
fi

# The real harness set with the real weights, at the workflow's shard count. Plain `sort`,
# not `sort -u`, so a harness listed twice shows.
listed=$(for i in 0 1 2 3 4; do bash scripts/run-verifications.sh --list --shard "$i" 5; done | LC_ALL=C sort)
globbed=$(printf '%s\n' scripts/verify-*.sh | LC_ALL=C sort)
if [ "$listed" = "$globbed" ]; then
  ok "five shards list every harness exactly once"
else
  bad "five shards list every harness exactly once"
fi
exit $(( fails > 0 ))
