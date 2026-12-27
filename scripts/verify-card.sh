#!/usr/bin/env bash
# The project card (card JSON v1, design 2026-12-27-project-card §3-§5): notion-dev's provider
# `card.py`, its schema and the one fixture the `cs` renderer's tests share with it.
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
SC=$ND/scripts/card.py; SCHEMA=$ND/schema/card.v1.schema.json
FX=scripts/fixtures/card/basic.json; CSFX=plugins/cs/tests/fixtures/card-basic.json
PYBIN=${KNOWLEDGE_PY:-python3}
$PYBIN --version >/dev/null 2>&1 || { echo "FAIL: $PYBIN not runnable"; exit 1; }
LS=$(total_lines "$SC")

echo "== card.py against fixture repositories =="
# By module name, not a discover pattern: a pattern that matches no file runs nothing and passes.
if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_card; then
  ok "card.py: sections, epics, tickets, done since, sources and the JSON v1 shape"
else
  bad "card.py: sections, epics, tickets, done since, sources and the JSON v1 shape"
fi

echo "== the shared fixture and the schema =="
if cmp -s "$FX" "$CSFX"; then
  ok "cs renders the byte-identical copy of the card fixture"
else
  bad "cs renders the byte-identical copy of the card fixture ($FX, $CSFX)"
fi
if $PYBIN -c 'import json,sys; sys.path.insert(0,"plugins/notion-dev/scripts"); sys.dont_write_bytecode=True; import card
errors = card.validate(json.load(open(sys.argv[1], encoding="utf-8")))
sys.exit("\n".join(errors) or 0)' "$FX"; then
  ok "the shared fixture is a valid card"
else
  bad "the shared fixture is a valid card"
fi
L=$(total_lines "$SCHEMA")
assert_present "the schema pins \`version\` 1" "$SCHEMA" 1 "$L" '"version": [{] "const": 1 [}]'
assert_present "the schema's line \`tag\` is one of fact, stale, warn" "$SCHEMA" 1 "$L" '"tag": [{] "enum": \["fact", "stale", "warn"\] [}]'
assert_present "validate() knows the same three tags: \`TAGS\`" "$SC" 1 "$LS" '^TAGS = [(]"fact", "stale", "warn"[)]$'

echo "== the provider's bounds =="
assert_present "a source is capped at 15 s: \`SOURCE_SECONDS\`" "$SC" 1 "$LS" '^SOURCE_SECONDS = 15$'
assert_present "git fetch is capped at 10 s: \`FETCH_SECONDS\`" "$SC" 1 "$LS" '^FETCH_SECONDS = 10$'
assert_present "a source runs as \`bash -c\` under its cap" "$SC" 1 "$LS" 'run_capped[(]\[bash, "-c", command\], root, SOURCE_SECONDS[)]'
assert_present "carlos.py takes \`inflight\` from card.py" "$ND/scripts/carlos.py" 1 "$(total_lines "$ND/scripts/carlos.py")" \
  '^from card import .* inflight(,|$)'
assert_absent "carlos.py defines no second \`inflight\`" "$ND/scripts/carlos.py" 1 "$(total_lines "$ND/scripts/carlos.py")" '^def inflight'

echo "== publishing the provider =="
HK=$ND/hooks/session-env.sh
assert_present "the SessionStart hook runs card.py \`publish\` on the primary checkout, silenced" \
  "$HK" 1 "$(total_lines "$HK")" '"[$]card_script" publish --root "[$]primary" </dev/null >/dev/null 2>&1; then$'
assert_order "session-env.sh order: the exports come before publishing" "$HK" 1 "$(total_lines "$HK")" \
  "the primary export" "^printf 'export NOTION_DEV_PRIMARY_ROOT=" \
  "publish" '"[$]card_script" publish --root'

echo "== the on-disk ticket list =="
if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_tickets; then
  ok "tickets.py: recording, full queries, epics, scope, failures and the hook"
else
  bad "tickets.py: recording, full queries, epics, scope, failures and the hook"
fi
TS=$ND/scripts/tickets.py; TH=$ND/hooks/tickets-hook.sh; HJ=$ND/hooks/hooks.json
assert_present "hooks.json matches the four ticket tools" "$HJ" 1 "$(total_lines "$HJ")" \
  '"matcher": "mcp__notion__notion-[(]fetch[|]query-data-sources[|]create-pages[|]update-page[)]"'
assert_present "hooks.json registers \`PostToolUse\`" "$HJ" 1 "$(total_lines "$HJ")" '"PostToolUse"'
assert_present "hooks.json runs \`tickets-hook.sh\` through \`bash\`" "$HJ" 1 "$(total_lines "$HJ")" \
  '"command": "bash .*/hooks/tickets-hook[.]sh'
assert_present "the hook script silences the script's \`hook\` mode" "$TH" 1 "$(total_lines "$TH")" \
  '"[$]script" hook >/dev/null 2>&1$'
assert_present "the list is read, applied and replaced under \`state_lock\`" "$TS" 1 "$(total_lines "$TS")" \
  'with state_lock[(]path[.]with_suffix[(]"[.]lock"[)], LOCK_WAIT[)]:'
SG=$ND/skills/issue-log/references/signatures.md
assert_present "the hook's signature \`unexpected:ticket-list-unparseable\` is registered" "$SG" 1 "$(total_lines "$SG")" \
  '^[|] `unexpected:ticket-list-unparseable` [|]'

echo
if [ "$fails" -eq 0 ]; then echo "verify-card: all checks passed"; else echo "verify-card: $fails check(s) failed"; fi
[ "$fails" -eq 0 ]
