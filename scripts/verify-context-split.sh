#!/usr/bin/env bash
# Context split — progressive disclosure and the delegated record unit.
#
# Spec: docs/superpowers/specs/2026-09-16-notion-dev-context-reduction-design.md
#
# Three changes share this harness: issue-log reads its signature catalogue only
# when it is about to write an entry; ticket-system's operation index resolves to
# the reference file that owns each operation; and /notion-dev:ticket's record
# phase is dispatched with a bounded wait and an inline fallback.
#
# Standing invariants — no baseline, no version floor. Each goes red the moment
# the mechanism it names stops being in the document.
#
# Run from anywhere: ./scripts/verify-context-split.sh
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh
. ./scripts/lib/instruction-view.sh

ND=plugins/notion-dev
IL=$ND/skills/issue-log/SKILL.md
TS=$(instruction_view ticket-system)

# ---------------------------------------------------------------------------
echo "== issue-log: the signature catalogue is read on first record =="

assert_present "issue-log defers reading \`references/signatures.md\` to the first entry of the run" \
  "$IL" 1 60 'Read .references/signatures\.md. before writing the first entry'

# ---------------------------------------------------------------------------
echo "== ticket-system: the configuration reference is present and pinned =="

TSCFG=$ND/skills/ticket-system/references/config.md

assert_present "\`references/config.md\` pins \`databaseId\` as the Notion database config key" \
  "$TSCFG" 1 "$(total_lines "$TSCFG")" '`databaseId` — the Notion database'

# ---------------------------------------------------------------------------
echo "== ticket-system: the styling reference is present and pinned =="

TSSTY=$ND/skills/ticket-system/references/styling.md

assert_present "\`references/styling.md\` pins the zone-divider rule inserting a \`divider\` block" \
  "$TSSTY" 1 "$(total_lines "$TSSTY")" 'insert a `divider` block'

assert_count "\`references/styling.md\` palette names the four intro-callout colors as \`*_bg\`" \
  "$TSSTY" 1 "$(total_lines "$TSSTY")" '`(orange|red|blue|green)_bg`' 4

assert_absent "\`references/styling.md\` palette carries no long \`*_background\` callout color" \
  "$TSSTY" 1 "$(total_lines "$TSSTY")" '`[a-z]+_background`'

assert_present "\`references/styling.md\` pins escaping a placeholder's opening \`<\` as \`\\<\`" \
  "$TSSTY" 1 "$(total_lines "$TSSTY")" 'opening `<` as `[\\]<`'

# ---------------------------------------------------------------------------
echo "== ticket-system: the read-operations reference is present and pinned =="

TSREAD=$(instruction_view ticket-reads)

assert_present "\`references/read-ops.md\` pins fetchTicket's rule that more than one row or \`has_more: true\` is never resolved by taking the first row" \
  "$TSREAD" 1 "$(total_lines "$TSREAD")" 'more than one row, or `has_more: true`, is never resolved by taking the first row'

# The query-call contract. 5 of 13 data-source calls in a measured client ticket were the run
# rediscovering this, and the two worst failures do not look like failures: a `?` placeholder
# returns 200 with an empty result set, and a `SELECT *` probe re-reads a schema config already
# holds. Each trap is pinned on its own line, and it has to be: this section IS hard-wrapped, so
# a regex spanning two lines never matches — the trap CLAUDE.md names. Several anchors below are
# half a sentence for that reason, not by preference.
TSRL=$(total_lines "$TSREAD")
# Sweep round: the contract scoped itself to read-ops while create-ops queries the data source too,
# via two paths that never go through fetchTicket and so inherit nothing.
assert_present "read-ops: the contract governs every data-source query in the skill, not only the operations below it" \
  "$TSREAD" 1 "$TSRL" '\*\*Every data-source query in this skill uses this one call shape'
# Completeness gate: the file uses two wordings for the same act, and the blanket clause named one
# — so `listEpicChildren` step 3, which says "Query the DB", was never covered.
assert_present "read-ops: the blanket clause no longer names only \`query the database\`" \
  "$TSREAD" 1 "$TSRL" 'that says "query the database" \*\*or$'
assert_present "read-ops: the blanket clause reaches the \`Query the DB\` wording too" \
  "$TSREAD" 1 "$TSRL" '^"Query the DB"\*\* means this call'
assert_present "read-ops: the third query site names the call shape at its own step" \
  "$TSREAD" 1 "$TSRL" '^3\. Query the DB — in the call shape in `query.md` —'
TSCREATE=$ND/skills/ticket-system/references/create-ops.md
assert_present "create-ops: sends its two query paths to read-ops for the call contract before their first query" \
  "$TSCREATE" 1 "$(total_lines "$TSCREATE")" 'call contract for that lives in$'
assert_present "create-ops: names \`createTicket\` max-plus-one as one of the two query paths" \
  "$TSCREATE" 1 "$(total_lines "$TSCREATE")" '`createTicket`.s max-plus-one next-id lookup'
assert_present "create-ops: names \`setDependencies\` resolving a title reference as the other" \
  "$TSCREATE" 1 "$(total_lines "$TSCREATE")" '`setDependencies` resolving a title reference'
assert_present "create-ops: says neither path picks up the contract on the way, so it must be read here" \
  "$TSCREATE" 1 "$(total_lines "$TSCREATE")" 'so neither picks the contract up on the way'
assert_present "read-ops: the call shape passes \`data_source_urls\` as an array of collection URLs" \
  "$TSREAD" 1 "$TSRL" '^ *"data_source_urls": \["collection://<dataSourceId>"\],$'
assert_present "read-ops: the arguments are wrapped in \`data\`, with the quoted collection URL as the table name" \
  "$TSREAD" 1 "$TSRL" 'The arguments are wrapped in `data`, and the table name is the quoted collection URL'
assert_present "read-ops: names the third rejected shape, the \`data_sources\` JSON string, beside the other two" \
  "$TSREAD" 1 "$TSRL" '`data_source_url` \+ `query_type` \+ `sql_query`; a `data_sources` JSON \*string\*'
assert_present "read-ops: the rejected shapes all return one \`Invalid input\` message that names no field" \
  "$TSREAD" 1 "$TSRL" 'Invalid input`, which names no field'
assert_present "read-ops: \`params\` placeholders return an empty result set with no error, so inline the literal" \
  "$TSREAD" 1 "$TSRL" 'Never use `params` with `\?` placeholders. Inline the literal value instead'
assert_present "read-ops: column names come from the config, never from a \`SELECT \*\` probe" \
  "$TSREAD" 1 "$TSRL" 'Column names come from `\.claude/notion-dev\.config\.json`, never from a `SELECT \*` probe'
assert_present "read-ops: there is no bare \`name\` column and guessing one is a hard 400" \
  "$TSREAD" 1 "$TSRL" 'There is no bare `name` column\*\*, and guessing one is a hard `400`'
# Codex round 1, both P-level. The id column is a namespace plus the CONFIGURED name, so a
# hardcoded "userDefined:ID" breaks every database init bound to a different property; and the
# pre-existing ambiguous-lookup recovery still prescribed the `params` form this file now forbids.
assert_present "read-ops: the id column takes a \`userDefined:<idProperty>\` prefix" \
  "$TSREAD" 1 "$TSRL" 'takes a `userDefined:` prefix, `"userDefined:<idProperty>"`'
assert_present "read-ops: the SQL template itself selects and filters on that configured id column" \
  "$TSREAD" 1 "$TSRL" '^ *"query": "SELECT .*userDefined:<idProperty>.*WHERE .*userDefined:<idProperty>'
assert_present "read-ops: hardcoding \`userDefined:ID\` is named as the defect" \
  "$TSREAD" 1 "$TSRL" 'Hardcoding `"userDefined:ID"`$'
assert_present "read-ops: the prefix is a namespace, not a fixed column name" \
  "$TSREAD" 1 "$TSRL" 'That prefix is a namespace, not a fixed column name'
assert_present "read-ops: the ambiguous-lookup recovery inlines the id as a literal, not as a bound parameter" \
  "$TSREAD" 1 "$TSRL" 're-issue the lookup in SQL mode \*\*with the id inlined as a literal\*\*'
assert_present "read-ops: says three-for-three established SQL mode, not the parameter binding" \
  "$TSREAD" 1 "$TSRL" 'established is that \*\*SQL mode\*\* beats'
# Codex round 2: the contract invented a `ticketSystem.titleProperty`. There is none — the title
# is the one column discovered from the live schema, and a guessed name is the same hard 400.
assert_present "read-ops: states there is no \`ticketSystem.titleProperty\` and exactly one title-typed property exists" \
  "$TSREAD" 1 "$TSRL" '`ticketSystem.titleProperty`: every Notion database has exactly one `title`-typed property'
assert_present "read-ops: names the free title column and the three names in use" \
  "$TSREAD" 1 "$TSRL" 'the adapter discovers it by scanning the live schema'
assert_present "read-ops: a lookup that only resolves a page omits the title column rather than guessing" \
  "$TSREAD" 1 "$TSRL" 'select it only in queries that actually need the title'
assert_absent "read-ops: never cites \`ticketSystem.titleProperty\` as a configured name" \
  "$TSREAD" 1 "$TSRL" 'name — `ticketSystem\.titleProperty`'

# ---------------------------------------------------------------------------
echo "== ticket-system: the write-operations reference is present and pinned =="

TSWRITE=$ND/skills/ticket-system/references/write-ops.md

assert_present "\`references/write-ops.md\` pins the append-only counterpart to \`upsertSection\`, so an append never clobbers a section another phase wrote" \
  "$TSWRITE" 1 "$(total_lines "$TSWRITE")" '\*\*append-only\*\* counterpart to `upsertSection`'

# ---------------------------------------------------------------------------
echo "== ticket-system: the creation-operations reference is present and pinned =="

TSCREATE=$ND/skills/ticket-system/references/create-ops.md

assert_present "\`references/create-ops.md\` pins the title-prefix detection regex's optional escape before the bracket" \
  "$TSCREATE" 1 "$(total_lines "$TSCREATE")" '\*\*The optional backslashes are not defensive padding\.\*\*'

# ---------------------------------------------------------------------------
echo "== ticket-system: every \`Logical operations\` row resolves to the Reference file that defines it, not the dispatcher =="

# Region-delimit the table without a magic line number: anchor on the header
# line, stop at the first blank line after it.
TABLE_START=$(find_line "$TS" 1 "$(total_lines "$TS")" '^\| Operation \|')
TABLE_END=$(awk -v s="$TABLE_START" 'NR > s && /^$/ { print NR; exit }' "$TS")

# An independent count of the table's data rows, by a rule that does NOT
# depend on the operation name being backticked: any `| `-prefixed line in
# the region except the header and the `|---|` separator. If a row's
# operation name loses its backticks, this count still sees it — the loop
# below, keyed on the first backticked literal, would not — so the two are
# compared below to catch exactly that drop.
ROW_COUNT=$(awk -v s="$TABLE_START" -v e="$TABLE_END" \
  'NR > s && NR < e && /^\| / && !/^\|---/ { c++ } END { print c + 0 }' "$TS")

n=0
seen=""
while IFS= read -r row; do
  op=$(grep -o '`[A-Za-z]*`' <<<"$row" | head -1 | tr -d '`')
  ref=$(grep -o 'references/[a-z-]*\.md' <<<"$row" | head -1)
  [ -n "$op" ] || continue
  n=$((n + 1))
  seen="$seen $op"

  if [ -z "$ref" ] || [ ! -f "$ND/skills/ticket-system/$ref" ]; then
    bad "\`$op\`'s \`Reference\` cell names a file that exists (got: '${ref:-<none>}')"
    continue
  fi
  reffile="$ND/skills/ticket-system/$ref"

  if ! grep -q "^## ${op}(" "$reffile"; then
    bad "\`$op\`'s \`Reference\` file (\`$ref\`) actually defines \`$op\`"
    continue
  fi

  if grep -q "^## ${op}(" "$TS"; then
    bad "\`$op\`'s body is no longer in the dispatcher (found \`## ${op}(\` in SKILL.md)"
    continue
  fi

  ok "\`$op\` -> \`$ref\`: defined there, not duplicated in SKILL.md"
done < <(sed -n "${TABLE_START},${TABLE_END}p" "$TS" | grep '^| `')

echo "  (checked $n table rows)"

if [ "$n" -eq "$ROW_COUNT" ]; then
  ok "the backtick-keyed parse saw all $ROW_COUNT data rows in the \`Logical operations\` table"
else
  bad "the backtick-keyed parse saw $n of $ROW_COUNT data rows in the \`Logical operations\` table — a row lost its backticked operation name and dropped out unguarded (parsed:$seen)"
fi

# ---------------------------------------------------------------------------
echo "== ticket-system: the read-before-use gate on the Reference column is stated =="

assert_present "SKILL.md gates every operation behind reading its \`Reference\` file first" \
  "$TS" 1 "$(total_lines "$TS")" 'may not perform an operation whose `Reference` file you have not read in this run'

# ---------------------------------------------------------------------------
echo "== ticket-system: each operation loads only the references its router row names =="

# A phase that only fetches (review) must not load the write manuals, and a phase that writes must
# reach them through the operation it performs (scripts/load_chain.py follows the row of the
# operation a call site names). So the write-only property rules and the styling conventions are
# routed per row, never read by every operation.
TSK=$ND/skills/ticket-system/SKILL.md
L=$(total_lines "$TSK")
assert_present "router: property writes name exactly \`write-ops.md\` and \`config-write.md\`" "$TSK" 1 "$L" \
  '^\| updateStatus / startEpic / postComment \| `references/write-ops\.md`, `references/config-write\.md` \|$'
assert_present "router: content writes name \`write-ops.md\`, \`config-write.md\` and \`styling.md\`" "$TSK" 1 "$L" \
  '^\| updateTicket / upsertSection / appendToSection / refreshAcceptanceCriteria \| `references/write-ops\.md`, `references/config-write\.md`, `references/styling\.md` \|$'
assert_present "router: creation names \`create-ops.md\`, \`config-write.md\` and \`styling.md\`" "$TSK" 1 "$L" \
  '^\| createTicket / .* \| `references/create-ops\.md`, `references/config-write\.md`, `references/styling\.md` \|$'
assert_present "router: \`fetchTicket\` names only \`fetch-ticket.md\`" "$TSK" 1 "$L" '^\| fetchTicket \| `references/fetch-ticket\.md` \|$'
# refreshEpicTasks has its own reference, so the record routine does not load the creation manual.
assert_present "router: \`refreshEpicTasks\` names \`refresh-tasks.md\`, \`list-children.md\` and exactly the content-write manuals" "$TSK" 1 "$L" \
  '^\| refreshEpicTasks \| `references/refresh-tasks\.md`, `references/list-children\.md`, `references/write-ops\.md`, `references/config-write\.md`, `references/styling\.md` \|$'
assert_present "\`refresh-tasks.md\` defines \`refreshEpicTasks\`" "$ND/skills/ticket-system/references/refresh-tasks.md" 1 \
  "$(total_lines "$ND/skills/ticket-system/references/refresh-tasks.md")" '^## refreshEpicTasks\(epicId\)$'
assert_absent "\`create-ops.md\` no longer defines \`refreshEpicTasks\`" "$ND/skills/ticket-system/references/create-ops.md" 1 \
  "$(total_lines "$ND/skills/ticket-system/references/create-ops.md")" '^## refreshEpicTasks'
assert_absent "SKILL.md no longer reads the write manuals before every operation" "$TSK" 1 "$L" \
  'Read `references/config-write\.md` and `references/styling\.md`'
assert_present "SKILL.md reads \`query.md\` when an operation queries a data source" "$TSK" 1 "$L" \
  '^When an operation queries a data source, read `references/query\.md` before its first query;$'
assert_present "SKILL.md reads every reference the operation's row names, never the whole catalog" "$TSK" 1 "$L" \
  '^Before an operation, read every reference its row names and nothing else'
# The phase call sites name the operation, so the chain loads that row and no other.
assert_present "finalize fetches the ticket with ticket-system \`fetchTicket\`" "$ND/commands/finalize.md" 1 "$(total_lines "$ND/commands/finalize.md")" \
  'fetch the full ticket with ticket-system `fetchTicket`'
assert_present "ticket links its pull request through \`workflow.py ticket-pr\`, with \`--url\`" "$ND/commands/ticket.md" 1 "$(total_lines "$ND/commands/ticket.md")" \
  '`workflow[.]py ticket-pr --state "[$]RUNTIME_STATE" --url <PR URL>`'
EU=$ND/skills/epic-update/SKILL.md
assert_present "epic-update lists the children with ticket-system \`listEpicChildren\`" "$EU" 1 "$(total_lines "$EU")" \
  '^3[.] List live epic children with ticket-system `listEpicChildren`; re-render the Tasks section$'
assert_present "epic-update re-renders the Tasks section through ticket-system \`refreshEpicTasks\`, never itself" "$EU" 1 "$(total_lines "$EU")" \
  '^   through ticket-system `refreshEpicTasks`, which owns its format — never render it here'
assert_present "epic-doc schedule lists the children with ticket-system \`listEpicChildren\`" \
  "$ND/skills/epic-doc/references/schedule.md" 1 20 'list its children with ticket-system `listEpicChildren`$'
assert_present "knowledge retrieve lists the children through ticket-system \`listEpicChildren\`" \
  "$ND/skills/knowledge/references/retrieve.md" 1 "$(total_lines "$ND/skills/knowledge/references/retrieve.md")" \
  'one call through ticket-system `listEpicChildren\(<epic-id>\)`'
assert_present "epic-update appends its resolution entry through ticket-system \`appendToSection\`" \
  "$ND/skills/epic-update/SKILL.md" 1 "$(total_lines "$ND/skills/epic-update/SKILL.md")" '^   `appendToSection` \(`Resolution Log`\)'

exit $(( fails > 0 ))
