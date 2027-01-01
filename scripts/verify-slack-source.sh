#!/usr/bin/env bash
# The shipped Slack source (design 2026-12-27-project-card §5): `slack_source.py`, run against a
# stubbed Slack, plus the bounds its callers rely on.
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

SC=plugins/notion-dev/scripts/slack_source.py
PYBIN=${KNOWLEDGE_PY:-python3}
$PYBIN --version >/dev/null 2>&1 || { echo "FAIL: $PYBIN not runnable"; exit 1; }
L=$(total_lines "$SC")

echo "== slack_source.py against a stubbed Slack =="
# By module name, not a discover pattern: a pattern that matches no file runs nothing and passes.
if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_slack_source; then
  ok "slack_source.py: lines, threads, DMs, token handling, rate limits, deadline and resolve"
else
  bad "slack_source.py: lines, threads, DMs, token handling, rate limits, deadline and resolve"
fi

echo "== the bounds =="
assert_present "a read is done inside the card's 15 s: \`DEADLINE_SECONDS\`" "$SC" 1 "$L" '^DEADLINE_SECONDS = 12 '
assert_present "the Authorization header follows no redirect: \`NoRedirect\`" "$SC" 1 "$L" \
  '^OPENER = urllib[.]request[.]build_opener[(]NoRedirect[)]'
assert_present "a full read stays under the output cut: \`TOTAL_LIMIT\`" "$SC" 1 "$L" '^TOTAL_LIMIT = 25000 '
ST=plugins/notion-dev/commands/status.md
assert_present "a block read ends before facts_card.py's cap: \`BLOCKS_DEADLINE_SECONDS\`" "$SC" 1 "$L" '^BLOCKS_DEADLINE_SECONDS = 50 '
IN=plugins/notion-dev/references/setup-sources.md
assert_present "setup-sources.md writes the source's \`review\` with \`--blocks\`" "$IN" 1 "$(total_lines "$IN")" \
  'same command with `--blocks` into `review`'
assert_present "status.md: the Slack source is read with \`--full\`" "$ST" 1 "$(total_lines "$ST")" \
  '^Append `--full` to a `read` command that runs `slack_source[.]py read`'
assert_absent "a DM is never opened (no im:write): conversations.open" "$SC" 1 "$L" 'conversations[.]open'

echo
if [ "$fails" -eq 0 ]; then echo "verify-slack-source: all checks passed"; else echo "verify-slack-source: $fails check(s) failed"; fi
[ "$fails" -eq 0 ]
