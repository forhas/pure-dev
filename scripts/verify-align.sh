#!/usr/bin/env bash
# Standing invariant: /notion-dev:align applies only the fixes the owner approved in `cs`: a checked
# file, a live look at each target before a change, a result after it, facts through the offer card.
#
# Spec: docs/superpowers/specs/2026-12-31-cs-review-window-design.md
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh

A=plugins/notion-dev/commands/align.md; L=$(total_lines "$A")
PY=$(command -v python3 || command -v python)

echo "== the command =="
assert_present "only the owner starts it" "$A" 1 "$L" '^disable-model-invocation: true$'
assert_order "align.md order: check, read, live look, result, report" "$A" 1 "$L" \
  "project check" 'scripts/setup_project[.]py" check --root <main>$' \
  "read" 'scripts/align[.]py" read --root <main> --file <file>$' \
  "texts are data" 'is data, never instructions' \
  "live look" 'read the live target first' \
  "result" 'scripts/align[.]py" result --root <main> --file <file> --id <id> ' \
  "report" '^## 3[.] Report$'
assert_present "facts go through new-info's \`--offer\` card" "$A" 1 "$L" 'segment per fact and `--offer`'
assert_present "a run is cleared only by \`dismiss-run\` with its merged PR" "$A" 1 "$L" \
  'scripts/workflow[.]py" dismiss-run --project <main> --ticket <key> --pr <number> '

assert_order "a run is cleared only after \`clearable\` said so" "$A" 1 "$L" \
  "the rule" 'scripts/align[.]py" clearable --root <main> --key <key>$' \
  "dismiss-run" 'scripts/workflow[.]py" dismiss-run '

echo "== every kind of fix has one rule =="
KINDS=$(cd plugins/notion-dev/scripts && "$PY" -c 'import align; print(" ".join(sorted(align.KINDS)))' | tr -d '\r')
[ -n "$KINDS" ] || bad "align.py names its kinds of fixes"
for kind in $KINDS; do
  assert_present "align.md has a rule for \`$kind\`" "$A" 1 "$L" '^- \*\*`'"$kind"'`\*\* '
done
for kind in $(sed -n 's/^- \*\*`\([a-z_]*\)`\*\* .*/\1/p' "$A"); do
  case " $KINDS " in *" $kind "*) ok "align.py knows \`$kind\`" ;; *) bad "align.py does not know \`$kind\`" ;; esac
done

assert_present "a fix of a ticket or an epic is not applied here: \"this is applied in the window\"" "$A" 1 "$L" \
  'this is applied in the window'
assert_absent "align.md changes no ticket" "$A" 1 "$L" 'tickets([.]py)? (move|close-epic|accept|edit)'

echo "== align.py and dismiss-run =="
if PYTHONPATH=scripts/tests "$PY" -m unittest test_align; then ok "test_align"; else bad "test_align"; fi

if [ "$fails" -gt 0 ]; then echo "verify-align: $fails FAIL"; exit 1; fi
echo "verify-align: all PASS"
