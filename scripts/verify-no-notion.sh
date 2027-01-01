#!/usr/bin/env bash
# The tickets are on GitHub since notion-dev 5.0.0. Standing invariant: no live file calls a Notion tool, reads the
# old settings, or names a command that does not exist.
#
# History keeps the words: the changelogs and everything under docs/. Every other file that may use them is
# listed here once, with the reason, and a file that no longer needs its place on a list fails.
#
# Run from anywhere: ./scripts/verify-no-notion.sh
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
README=$ND/README.md
HISTORY=(':(exclude)*CHANGELOG.md' ':(exclude)docs' ':(exclude)scripts/verify-no-notion.sh')
tmp=$(mktemp -d "${TMPDIR:-/tmp}/verify-no-notion.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

WORDS='mcp__notion|notion-(fetch|update-page|create-pages|query-data-sources)|ticketSystem'
WORDS_ALLOWED=(
  "$ND/scripts/import_notion.py"               # the move from Notion reads the old settings
  "$ND/scripts/setup_project.py"               # recognises a project that is still on Notion
  scripts/tests/test_import_notion.py          # their tests
  scripts/tests/test_setup_project.py
  scripts/tests/test_migrate.py                # a 3.x project has the old settings
  scripts/fixtures/migrate/config-3.6.1.json
  scripts/tests/test_card.py                   # prove that the old settings are refused or ignored
  scripts/tests/test_facts_card.py
  scripts/tests/test_lanes.py
)

# The old names that are no everyday words; the others count only as `/notion-dev:<name>`.
NAMES='(^|[^A-Za-z0-9_-])(next-task|run-epic|create-task)([^A-Za-z0-9_-]|$)|commands/(init|ticket|finalize)[.]md'
NAMES_ALLOWED=(
  "$ND/scripts/result.py"                      # reads results from before 5.0.0
  "$ND/scripts/coordinator.py"                 # reads the state of an epic run from before 5.0.0
  "$README"                                    # its table of old and new names, held to its place below
)

# The plugins and what a maintainer reads. Tests and harnesses name old commands to prove that they are gone.
LIVE=(plugins .claude CLAUDE.md README.md ':(exclude)plugins/*/tests/*')

scan() {  # <file for the hits> <pattern> <pathspec>...
  local out=$1 pattern=$2; shift 2
  git grep --untracked -nIE -e "$pattern" -- "$@" "${HISTORY[@]}" >"$out"
  local rc=$?
  # Git's 1 is "nothing found"; anything above is a scan that did not happen.
  if [ "$rc" -gt 1 ]; then bad "git grep could not scan the tree (exit $rc)"; fi
}

echo "== no Notion tool and no old setting =="
scan "$tmp/words" "$WORDS" . "${WORDS_ALLOWED[@]/#/:(exclude)}"
assert_absent "no live file names a Notion tool or the old ticket settings" "$tmp/words" 1 "$(total_lines "$tmp/words")" '.'
sed 's/^/        /' "$tmp/words"
for file in "${WORDS_ALLOWED[@]}"; do
  scan "$tmp/one" "$WORDS" "$file"
  if [ -s "$tmp/one" ]; then ok "still needs its place on the list: $file"; else bad "still needs its place on the list: $file"; fi
done

echo "== no old command name =="
scan "$tmp/names" "$NAMES" "${LIVE[@]}" "${NAMES_ALLOWED[@]/#/:(exclude)}"
assert_absent "no live file names a command from before 5.0.0" "$tmp/names" 1 "$(total_lines "$tmp/names")" '.'
sed 's/^/        /' "$tmp/names"
for file in "${NAMES_ALLOWED[@]}"; do
  scan "$tmp/one" "$NAMES" "$file"
  if [ -s "$tmp/one" ]; then ok "still needs its place on the list: $file"; else bad "still needs its place on the list: $file"; fi
done

echo "== every command that is mentioned exists =="
commands=$(for f in "$ND"/commands/*.md; do [ -f "$f" ] && basename "$f" .md; done | tr '\n' '|')
commands=${commands%|}
if [ -z "$commands" ]; then bad "commands/ holds at least one command"; commands='-'; fi
L=$(total_lines "$README")
T0=$(find_line "$README" 1 "$L" '^\| Before \| Now \|$')
T1=$(find_line "$README" $((${T0:-0} + 1)) "$L" '^$')
if [ -z "$T0" ] || [ -z "$T1" ]; then bad "the README has its table of old and new names"; T0=1; T1=1; fi
# The fixture is a recorded page of Notion, with the texts that the old commands wrote.
scan "$tmp/mentions" '/notion-dev:[a-z][a-z-]*' . ':(exclude)scripts/fixtures/notion'
# One mention per line, without the README's table, and without those that are commands.
MENTION='/notion-dev:[a-z][a-z-]*' FILE="$README" T0="$T0" T1="$T1" awk '{
  split($0, at, ":"); if (at[1] == ENVIRON["FILE"] && at[2] + 0 >= ENVIRON["T0"] + 0 && at[2] + 0 <= ENVIRON["T1"] + 0) next
  rest = substr($0, length(at[1]) + length(at[2]) + 3)
  while (match(rest, ENVIRON["MENTION"])) { print at[1] ":" at[2] ":" substr(rest, RSTART, RLENGTH); rest = substr(rest, RSTART + RLENGTH) }
}' "$tmp/mentions" >"$tmp/each"
if [ -s "$tmp/each" ]; then ok "mentions of commands were found"; else bad "mentions of commands were found"; fi
grep -vE ":/notion-dev:($commands)\$" "$tmp/each" >"$tmp/unknown"
assert_absent "every command that a live file mentions is in commands/" "$tmp/unknown" 1 "$(total_lines "$tmp/unknown")" '.'
sed 's/^/        /' "$tmp/unknown"

# The table: what is on its right side exists, what is on its left does not.
sed -n "$((T0 + 2)),$((T1 - 1))p" "$README" >"$tmp/table"
sed 's/^|[^|]*|//' "$tmp/table" | grep -oE '/notion-dev:[a-z-]+' | grep -vE ":($commands)\$" >"$tmp/right"
sed 's/^|\([^|]*\)|.*/\1/' "$tmp/table" | grep -oE '/notion-dev:[a-z-]+' >"$tmp/left"
assert_absent "the table sends the reader only to commands that exist" "$tmp/right" 1 "$(total_lines "$tmp/right")" '.'
for name in create-task ticket next-task finalize run-epic init; do
  assert_present "the table has the old name \`$name\` once" "$tmp/left" 1 "$(total_lines "$tmp/left")" "^/notion-dev:$name\$"
done

echo
if [ "$fails" -gt 0 ]; then echo "verify-no-notion: $fails FAIL"; exit 1; fi
echo "verify-no-notion: all PASS"
