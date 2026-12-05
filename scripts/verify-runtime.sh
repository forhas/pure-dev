#!/usr/bin/env bash
# Offline runtime fixtures; shared assertions pin integration mechanisms below.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok() { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
if PYTHONDONTWRITEBYTECODE=1 $PYBIN scripts/tests/test_runtime.py; then
  ok "offline runtime and telemetry fixtures"
else
  bad "offline runtime and telemetry fixtures"
fi
if PYTHONDONTWRITEBYTECODE=1 $PYBIN scripts/tests/test_runtime_convergence.py; then
  ok "offline context packets, independent deltas, and workflow ordering"
else
  bad "offline context packets, independent deltas, and workflow ordering"
fi
if PYTHONDONTWRITEBYTECODE=1 $PYBIN scripts/tests/test_runtime_corrections.py; then
  ok "terminal-sweep code verdicts without a prior completeness receipt"
else
  bad "terminal-sweep code verdicts without a prior completeness receipt"
fi
if PYTHONDONTWRITEBYTECODE=1 $PYBIN scripts/tests/test_fact_routing.py; then
  ok "offline cross-epic fact check contract, routing decision and route binding"
else
  bad "offline cross-epic fact check contract, routing decision and route binding"
fi
if PYTHONDONTWRITEBYTECODE=1 $PYBIN scripts/tests/test_dependencies.py; then
  ok "live dependency diagnostics and local disablement"
else
  bad "live dependency diagnostics and local disablement"
fi
ND=plugins/notion-dev
# Consuming is not accepting. A contract-invalid report has to be consumed before it can
# be judged, so `consumed` alone must never unlock a same-role replacement -- that left a
# rejected worker unterminated and possibly still running beside its replacement, which
# for `record` is duplicate provider writes.
assert_has "runtime.py gates replacement on acceptance or confirmed termination" "$ND/scripts/runtime.py" 'not w["terminated"] and not w.get("accepted")'
assert_has "runtime.py refuses to accept a result that was never consumed" "$ND/scripts/runtime.py" 'consume the result before accepting it'
assert_lacks "replacement no longer unlocks on \`consumed\` alone" "$ND/scripts/runtime.py" 'w["status"] != "consumed" and not w["terminated"]'
[ "$fails" -eq 0 ]
