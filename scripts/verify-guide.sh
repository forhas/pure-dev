#!/usr/bin/env bash
# Standing invariant: the notion-dev README's "Which command when" table and Carlos's command map
# each name every shipped command exactly once, and nothing that is not one. The two copies exist on
# purpose (the README is read on a comeback, Carlos names commands without reading it); this is what
# keeps them from drifting apart from `commands/` and from each other.
#
# Spec: docs/superpowers/specs/2026-12-13-notion-dev-comeback-guide-design.md §6
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
README=$ND/README.md; AG=$ND/agents/carlos.md
RL=$(total_lines "$README"); AL=$(total_lines "$AG")
R0=$(find_line "$README" 1 "$RL" '^## Which command when$')
R1=$(find_line "$README" $((${R0:-0} + 1)) "$RL" '^## ')
A0=$(find_line "$AG" 1 "$AL" '^## Command map$')
A1=$(find_line "$AG" $((${A0:-0} + 1)) "$AL" '^## ')
[ -n "$R0" ] && [ -n "$R1" ] || { bad "README has a \`## Which command when\` section"; R0=1; R1=1; }
[ -n "$A0" ] && [ -n "$A1" ] || { bad "carlos.md has a \`## Command map\` section"; A0=1; A1=1; }

names=$(for f in "$ND"/commands/*.md; do [ -f "$f" ] && basename "$f" .md; done)
if [ -z "$names" ]; then
  bad "commands/ holds at least one command (an empty set would pass every check below)"
fi

echo "== every command is named once in each table =="
for name in $names; do
  assert_present "the README table has one row for \`/notion-dev:$name\`" "$README" "$R0" "$R1" \
    '^\| `/notion-dev:'"$name"'[ `]'
  assert_present "Carlos's command map has one row for \`/notion-dev:$name\`" "$AG" "$A0" "$A1" \
    '^\| `/notion-dev:'"$name"'[ `]'
done
assert_present "the README table names Carlos's own entry, \`claude --agent notion-dev:carlos\`" "$README" "$R0" "$R1" \
  '^\| `claude --agent notion-dev:carlos`'
assert_present "Carlos's map names his own entry, \`claude --agent notion-dev:carlos\`" "$AG" "$A0" "$A1" \
  '^\| `claude --agent notion-dev:carlos`'

assert_present "the README table has no other \`claude --agent\` row than Carlos's" "$README" "$R0" "$R1" \
  '^\| `claude --agent '
assert_present "Carlos's map has no other \`claude --agent\` row than his own" "$AG" "$A0" "$A1" \
  '^\| `claude --agent '

echo "== neither table names a command that does not exist =="
for pair in "$README:$R0:$R1" "$AG:$A0:$A1"; do
  file=${pair%%:*}; rest=${pair#*:}; s=${rest%%:*}; e=${rest#*:}
  rows=$(RE='^\| `/notion-dev:[a-z-]+' awk -v s="$s" -v e="$e" \
    'NR >= s && NR <= e && $0 ~ ENVIRON["RE"] { sub(/^\| `\/notion-dev:/, ""); sub(/[^a-z-].*$/, ""); print }' "$file")
  for row in $rows; do
    if [ -f "$ND/commands/$row.md" ]; then ok "$file row \`/notion-dev:$row\` is a shipped command"
    else bad "$file row \`/notion-dev:$row\` names no file in commands/"; fi
  done
done

if [ "$fails" -gt 0 ]; then echo "verify-guide: $fails FAIL"; exit 1; fi
echo "verify-guide: all PASS"
