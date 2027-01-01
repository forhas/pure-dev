#!/usr/bin/env bash
# Standing invariant: the notion-dev README's "Which command when" table names every shipped command
# exactly once, and nothing that is not one, so it cannot drift from `commands/`. The four commands to
# remember stand on the first screen.
#
# Spec: docs/superpowers/specs/2026-12-13-notion-dev-comeback-guide-design.md §6
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
README=$ND/README.md
RL=$(total_lines "$README")
R0=$(find_line "$README" 1 "$RL" '^## Which command when$')
R1=$(find_line "$README" $((${R0:-0} + 1)) "$RL" '^## ')
[ -n "$R0" ] && [ -n "$R1" ] || { bad "README has a \`## Which command when\` section"; R0=1; R1=1; }

names=$(for f in "$ND"/commands/*.md; do [ -f "$f" ] && basename "$f" .md; done)
if [ -z "$names" ]; then
  bad "commands/ holds at least one command (an empty set would pass every check below)"
fi

echo "== every command is named once in the table =="
for name in $names; do
  assert_present "the README table has one row for \`/notion-dev:$name\`" "$README" "$R0" "$R1" \
    '^\| `/notion-dev:'"$name"'[ `]'
done
assert_absent "the README table has no \`claude --agent\` row" "$README" "$R0" "$R1" '^\| `claude --agent '

echo "== the first screen has the four commands to remember =="
D0=$(find_line "$README" 1 40 '^## Every day$')
D1=$(find_line "$README" $((${D0:-0} + 1)) 40 '^$')
D1=$(find_line "$README" $((${D1:-0} + 1)) 40 '^$')
[ -n "$D0" ] && [ -n "$D1" ] || { bad "README has \`## Every day\` with its table in the first 40 lines"; D0=1; D1=1; }
for name in new work new-info setup; do
  assert_present "the daily table has \`/notion-dev:$name\`" "$README" "$D0" "$D1" '[|] `/notion-dev:'"$name"'[ `]'
done

echo "== the table names no command that does not exist =="
rows=$(RE='^\| `/notion-dev:[a-z-]+' awk -v s="$R0" -v e="$R1" \
  'NR >= s && NR <= e && $0 ~ ENVIRON["RE"] { sub(/^\| `\/notion-dev:/, ""); sub(/[^a-z-].*$/, ""); print }' "$README")
for row in $rows; do
  if [ -f "$ND/commands/$row.md" ]; then ok "README row \`/notion-dev:$row\` is a shipped command"
  else bad "README row \`/notion-dev:$row\` names no file in commands/"; fi
done

if [ "$fails" -gt 0 ]; then echo "verify-guide: $fails FAIL"; exit 1; fi
echo "verify-guide: all PASS"
