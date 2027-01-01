#!/usr/bin/env bash
# `/notion-dev:setup` and the move from Notion: the setup script against a fake GitHub, and
# what the instructions must say around both. The move itself runs in verify-import-notion.sh and
# verify-import-run.sh. A standing invariant.
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
SU=$ND/commands/setup.md; FN=$ND/references/setup-from-notion.md; IM=$ND/scripts/import_notion.py
PYBIN=${KNOWLEDGE_PY:-python3}
$PYBIN --version >/dev/null 2>&1 || { echo "FAIL: $PYBIN not runnable"; exit 1; }
tmp=$(mktemp -d "${TMPDIR:-/tmp}/verify-setup.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

echo "== the unit tests =="
suites="test_setup_project"
for suite in $suites; do
  (PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest "$suite" >"$tmp/$suite.log" 2>&1
   echo $? >"$tmp/$suite.rc") &
done
wait
for suite in $suites; do
  # The count is checked too: a module without tests exits 0 on some interpreters.
  if [ "$(cat "$tmp/$suite.rc" 2>/dev/null)" = 0 ] && grep -qE '^Ran [1-9][0-9]* tests? ' "$tmp/$suite.log"; then
    ok "$suite.py: $(grep -E '^Ran ' "$tmp/$suite.log")"
  else
    cat "$tmp/$suite.log"
    bad "$suite.py"
  fi
done

echo "== the command =="
size=$(wc -c < "$SU" | tr -d ' ')
if [ "$size" -lt 16000 ]; then ok "setup.md is under 16,000 bytes"; else bad "setup.md is under 16,000 bytes ($size)"; fi
L=$(total_lines "$SU")
assert_order "setup.md order: look, ask, write, commit" "$SU" 1 "$L" \
  "detect" 'scripts/setup_project[.]py" detect --root <main>$' \
  "ask" '^## 2[.] Ask, on one screen$' \
  "write" 'scripts/setup_project[.]py" write --root <main> ' \
  "commit" '^## 5[.] Commit$'
assert_present "setup.md: git itself is checked, \`github.git\`, and its settings are never changed" "$SU" 1 "$L" '^- `github[.]git` '
assert_present "setup.md: \`git -C <main> push origin HEAD\` belongs to the commit the owner said yes to" "$SU" 1 "$L" '^git -C <main> add .* commit .* && git -C <main> push origin HEAD$'
assert_present "setup.md: a proposed check (\`maybe\`) is the owner's to take" "$SU" 1 "$L" '^  what `maybe` proposes'
assert_present "setup.md: says who can read the tickets, \`github.seen_by\`" "$SU" 1 "$L" 'who can read the tickets\*\*: `github[.]seen_by`'
assert_present "setup.md: \`--public-ok\` follows a clear yes only" "$SU" 1 "$L" 'Only a clear yes adds `--public-ok`'
assert_present "setup.md: state \`notion\` goes to \`setup-from-notion.md\`" "$SU" 1 "$L" '^[|] `notion` [|].*references/setup-from-notion[.]md`'
assert_present "setup.md: more sources go to \`setup-sources.md\`" "$SU" 1 "$L" 'references/setup-sources[.]md` and follow it'
assert_present "setup.md: the cs check reads \`cs@pure-dev\` from \`CLAUDE_CONFIG_DIR\` settings" "$SU" 1 "$L" \
  'grep -qE .*"cs@pure-dev".*CLAUDE_CONFIG_DIR:-[$]HOME/[.]claude[}]/settings[.]json"$'
assert_present "setup.md: cs is printed, \`/plugin install cs@pure-dev\` then \`/cs:setup\`" "$SU" 1 "$L" \
  'print these two for the owner to run: `/plugin install cs@pure-dev`, then `/cs:setup`'

SO=$ND/references/setup-sources.md; LO=$(total_lines "$SO")
assert_present "setup-sources.md: Slack names become ids through slack_source.py \`resolve\`" "$SO" 1 "$LO" \
  'scripts/slack_source[.]py" resolve --team <team> '
assert_present "setup-sources.md: the Slack read line keeps \`{python}\` and \`{plugin}\`" "$SO" 1 "$LO" \
  '^  [{]python[}] "[{]plugin[}]/slack_source[.]py" read --since [{]since[}] --team <team> --channel <id> --dm <user id>$'
assert_present "setup-sources.md: a missing token names the \`set-token\` command and the token stays out of chat" "$SO" 1 "$LO" \
  '`set-token` command[.] Print it.*never goes into chat'
assert_present "setup-sources.md: the app's \`users:read\` scope is listed with the \`channels:history\` one" "$SO" 1 "$LO" \
  '`channels:history`, .*`users:read`'
assert_present "setup-sources.md: a new source is smoke-tested with \`{since}\` = today" "$SO" 1 "$LO" \
  'smoke-test it: run its `read` from `<main>`, with `[{]since[}]` = today'
assert_present "setup-sources.md: the card is written by card.py \`publish\`" "$SO" 1 "$LO" 'scripts/card[.]py" publish --root <main>$'

echo "== the move =="
L=$(total_lines "$FN")
assert_order "setup-from-notion.md order: set-token, preview, one yes, run, verify, finish" "$FN" 1 "$L" \
  "set-token" 'scripts/import_notion[.]py" set-token$' \
  "preview" 'scripts/import_notion[.]py" preview --root <main>$' \
  "one yes" '^Ask once: "Move these tickets to <repository>[?]"' \
  "run" 'scripts/import_notion[.]py" run --root <main>$' \
  "verify" 'scripts/import_notion[.]py" verify --root <main>$' \
  "finish" 'scripts/import_notion[.]py" finish --root <main>$'
assert_present "setup-from-notion.md: the token never goes into chat or a command line" "$FN" 1 "$L" 'token never goes into chat, a command line or a file'
assert_present "setup-from-notion.md: \`--public-ok\` follows a clear yes only" "$FN" 1 "$L" 'Only a clear yes adds `--public-ok`'
assert_present "setup-from-notion.md: \`--take-over\` needs the owner's word" "$FN" 1 "$L" 'dead, add `--take-over`'
assert_present "setup-from-notion.md: \`finish --anyway\` is never the session's own choice" "$FN" 1 "$L" '`finish --anyway`[.] Never decide that for them'
assert_present "setup-from-notion.md: \`--anyway\` needs the owner" "$FN" 1 "$L" '`--anyway` skips$'
assert_present "setup-from-notion.md: the kept texts are never read (\`import-draft.json\`)" "$FN" 1 "$L" 'Never read the files the move keeps .`import-draft[.]json`'

L=$(total_lines "$IM")
assert_present "import_notion.py: \`set-token\` takes nothing on its command line" "$IM" 1 "$L" '^    commands[.]add_parser[(]"set-token"[)]$'
assert_present "import_notion.py: the token is typed without echo, through \`getpass\`" "$IM" 1 "$L" 'getpass[.]getpass[(]'
assert_present "import_notion.py: the \`NOTION_VERSION\` it was written for is pinned" "$IM" 1 "$L" '^NOTION_VERSION = "20[0-9]{2}-[0-9]{2}-[0-9]{2}"$'
assert_present "import_notion.py: the token follows no redirect: \`OPENER\` of slack_source.py" "$IM" 1 "$L" 'from slack_source import OPENER'
assert_absent "import_notion.py: Notion is never written: no PATCH, PUT or DELETE through its client" "$IM" 1 "$L" \
  'notion[.]call[(]"(PATCH|PUT|DELETE)"'

echo
if [ "$fails" -eq 0 ]; then echo "verify-setup: all checks passed"; else echo "verify-setup: $fails check(s) failed"; fi
[ "$fails" -eq 0 ]
