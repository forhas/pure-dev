#!/usr/bin/env bash
# Standing invariant: each notion-dev phase session loads at most its budget of instruction bytes,
# measured over the whole load chain the phase reads (scripts/load_chain.py), not over entry files.
# A cap on entry files alone rewarded moving text into references rather than cutting it.
#
# Budgets (spec 2026-12-05 §5.10): build <= 61,440 B, review <= 40,960 B, record <= 30,720 B.
# Raising one is the owner's decision, not a fix for a red run: cut history, duplication, rare
# paths or stale text instead. Each phase must still reach its own routine (--require), so a
# budget cannot be met by a phase gate that drops the routine from the chain.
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
budget build 61440 commands/ticket.md references/lean-intake.md references/phases.md
budget review 40960 commands/finalize.md references/phases.md skills/review-and-merge/SKILL.md
budget record 30720 commands/finalize.md references/phases.md references/record.md

echo
if [ "$fails" -eq 0 ]; then
  echo "All checks passed."
else
  echo "$fails CHECK(S) FAILED"
fi
exit $((fails > 0))
