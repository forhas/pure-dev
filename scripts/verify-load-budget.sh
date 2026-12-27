#!/usr/bin/env bash
# Standing invariant: each notion-dev phase session, and /notion-dev:status, loads at most its budget of instruction bytes,
# measured over the whole load chain the phase reads (scripts/load_chain.py), not over entry files.
# A cap on entry files alone rewarded moving text into references rather than cutting it.
#
# The caps below are a MEASURED RATCHET: raise one only with a stated reason in the PR. Each is the
# total load_chain.py measured after the 2.0 slimming (Task 12b and its fix round), rounded up to
# the next 1,024 B; the owner chose this on 2026-12-06 over the spec's first 60/40/30 KB figures,
# which were unmeasured estimates (spec 2026-12-05 §5.10). A red run is fixed by cutting history,
# duplication, rare paths or stale text, never by raising a cap to fit; lower a cap when a change
# makes its chain smaller. Each phase must still reach the files it needs (--require), so a cap
# cannot be met by a phase gate that drops its routine, or an operation reference, from the chain.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
ND=plugins/notion-dev

echo "== load_chain.py =="
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_load_chain.py'; then
  ok "wrapped reads, skills, guides, conditional and other-phase exclusions, CLI budget and require"
else
  bad "wrapped reads, skills, guides, conditional and other-phase exclusions, CLI budget and require"
fi

budget() {
  local phase=$1 max=$2 out total
  shift 2
  local args=()
  for need in "$@"; do args+=(--require "$need"); done
  if out=$(PYTHONDONTWRITEBYTECODE=1 $PYBIN scripts/load_chain.py --plugin-root "$ND" --phase "$phase" --max "$max" "${args[@]}" 2>&1); then
    total=$(printf '%s\n' "$out" | sed -n 's/^  "bytes": \([0-9]*\),$/\1/p')
    ok "$phase phase loads $total <= $max bytes and reaches $*"
  else
    bad "$phase phase is over $max bytes or misses its routine: $(printf '%s\n' "$out" | grep -E '^(over budget|not in the chain)' | tr '\n' ' ')"
  fi
}

echo "== per-phase budgets =="
CLOSEOUT=skills/session-closeout/references/phase-closeout.md
FETCH=skills/ticket-system/references/fetch-ticket.md
WRITE=skills/ticket-system/references/write-ops.md
REFRESH=skills/ticket-system/references/refresh-tasks.md
# The one cap table. phase, cap in bytes, then the files the chain must reach.
while read -r phase cap needs; do
  # shellcheck disable=SC2086  # $needs is a word list on purpose
  budget "$phase" "$cap" $needs
done <<CAPS
build   195584  commands/ticket.md references/lean-intake.md references/phases.md $CLOSEOUT $FETCH $WRITE
review  109568  commands/finalize.md references/phases.md skills/review-and-merge/SKILL.md $CLOSEOUT $FETCH
record  148480  commands/finalize.md references/phases.md references/record.md $CLOSEOUT $FETCH $WRITE $REFRESH
status  28672   commands/status.md references/offer.md
CAPS

echo
if [ "$fails" -eq 0 ]; then
  echo "All checks passed."
else
  echo "$fails CHECK(S) FAILED"
fi
exit $((fails > 0))
