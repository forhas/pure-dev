#!/usr/bin/env bash
# notion-dev 2.0.0 retired the pre-0.36 build flows: `references/legacy/`, the
# `--flow=superpowers|feature-dev` override, the skills only those flows reached
# (flow-triage, plan-review, local-code-review) and pre-schema-5 runtime resumes.
# This harness pins that they stay gone and that every entry point refuses with the
# one message naming 1.x as the version that can finish an old run.
# notion-dev 4.0.0 retired the project-manager agent Carlos; the card, the ticket list
# and /notion-dev:status took his jobs, and no live file names him.
#
# Run from anywhere: ./scripts/verify-retirement.sh
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
RETIRED='removed in notion-dev 2.0.0; finish this run with notion-dev 1.x'
PYBIN=${KNOWLEDGE_PY:-python3}

echo "== retired paths stay deleted =="
# assert.sh has no file-existence helper; absence is the plain test.
for path in "$ND/references/legacy" "$ND/skills/flow-triage" "$ND/skills/plan-review" \
            "$ND/skills/local-code-review" "$ND/agents/carlos.md" "$ND/hooks/carlos-hook.sh" \
            "$ND/scripts/carlos.py" scripts/verify-carlos.sh scripts/tests/test_carlos.py; do
  if [ -e "$path" ]; then bad "retired path is gone: $path"; else ok "retired path is gone: $path"; fi
done

echo "== entry points refuse with the retirement message =="
assert_has "ticket: a build-flow override stops with the retirement message" "$ND/commands/ticket.md" "$RETIRED"
assert_has "ticket: the override goes to \`preflight --flow <value>\`, which refuses it" \
  "$ND/commands/ticket.md" 'preflight --flow <value>'
assert_has "next-task: a build-flow override stops with the retirement message" "$ND/commands/next-task.md" "$RETIRED"
assert_has "finalize: a legacy marker or pre-schema-5 runtime stops with the retirement message" \
  "$ND/commands/finalize.md" "$RETIRED"
assert_has "review-and-merge: a pre-schema-5 runtime stops with the retirement message" \
  "$ND/skills/review-and-merge/SKILL.md" "$RETIRED"
assert_has "runtime.py: the refusal constant carries the retirement message" "$ND/scripts/runtime.py" "$RETIRED"
assert_has "runtime.py: a run that read its ticket from Notion is sent to 4.x" "$ND/scripts/runtime.py" \
  '5: "removed in notion-dev 5.0.0; finish this run with notion-dev 4.x"'
assert_has "runtime.py: \`SCHEMAS\` accepts the current schema only" "$ND/scripts/runtime.py" 'SCHEMAS = (SCHEMA,)'
assert_lacks "runtime.py: \`init --legacy\` is gone" "$ND/scripts/runtime.py" '"--legacy"'
# 2.0.0 also deleted the code only an older runtime could reach: every state the runtime
# loads has the current schema, so no branch on its schema number may come back.
assert_lacks "runtime.py: no branch reads a runtime's \`state[\"schema\"]\`" "$ND/scripts/runtime.py" 'state["schema"]'
# workflow.py reads runtimes directly (`identity`, `read_json(state)`), so any spelling of a
# comparison on a `["schema"]` value is the deleted mechanism; reporting the value is not.
WF=$ND/scripts/workflow.py
assert_absent "workflow.py: no branch compares a runtime's \`[\"schema\"]\` value" \
  "$WF" 1 "$(total_lines "$WF")" '\["schema"\][[:space:]]*(<|>|==|!=)'
# One call per direct read: resume_pr, resume_view, record_plan, record_children.
assert_has_n "workflow.py: a runtime read directly is refused through \`supported(read_json(\`, at all 4 reads" \
  "$WF" 'supported(read_json(' 4
assert_lacks "ticket: the \`--flow=lean|superpowers|feature-dev\` hint is gone" "$ND/commands/ticket.md" '--flow=lean|'
assert_lacks "next-task: the \`--flow=lean|superpowers|feature-dev\` hint is gone" "$ND/commands/next-task.md" '--flow=lean|'

assert_lacks "issue-log: a routine stop no longer leans on the retired flow-triage ledger" \
  "$ND/skills/issue-log/SKILL.md" 'The ledger already records'

assert_lacks "README: no legacy 15-round review default survives the retired workflows" "$ND/README.md" '15-round'
assert_lacks "init: no legacy review-cap default survives the retired workflows" "$ND/commands/init.md" 'legacy defaults to'
assert_lacks "init: no optional build-flow availability is reported" "$ND/commands/init.md" 'build-flow availability'
assert_lacks "README: internal-lane tickets claim no one-round review cap" "$ND/README.md" 'internal-lane tickets need one'

echo "== no live file routes to a retired path =="
# A dangling route is the defect this release could leave behind: every hit is named.
hits=$(grep -rnE 'references/legacy/|notion-dev:(flow-triage|plan-review|local-code-review)|skills/(flow-triage|plan-review|local-code-review)/' \
  "$ND" 2>/dev/null || true)
if [ -z "$hits" ]; then ok "no live notion-dev file names a retired path"
else bad "no live notion-dev file names a retired path:"; printf '%s\n' "$hits" | sed 's/^/        /'; fi

echo "== no live file names Carlos =="
# History keeps the name: changelogs, the design docs and cs's own. This harness has to spell it,
# and so does the 3.x migration, file by file: init, the helper, its test, harness and fixtures.
MENTIONS=$(mktemp)
trap 'rm -f "$MENTIONS"' EXIT
git grep --untracked -niI -e carlos -- . ':(exclude)*CHANGELOG.md' ':(exclude)docs/superpowers' \
  ':(exclude)plugins/cs/docs' ':(exclude)scripts/verify-retirement.sh' \
  ':(exclude)plugins/notion-dev/commands/init.md' ':(exclude)plugins/notion-dev/scripts/migrate.py' \
  ':(exclude)scripts/tests/test_migrate.py' ':(exclude)scripts/verify-migration.sh' \
  ':(exclude)scripts/fixtures/migrate/config-3.6.1.json' ':(exclude)scripts/fixtures/migrate/MEMORY.md' >"$MENTIONS"
scanned=$?
if [ "$scanned" -gt 1 ]; then bad "git grep could not scan the tree (exit $scanned)"; fi
assert_absent "no live file mentions carlos, in any case" "$MENTIONS" 1 "$(total_lines "$MENTIONS")" '.'
sed 's/^/        /' "$MENTIONS"
# init.md is excluded above for its migration section; its mentions are pinned by count instead.
IN=$ND/commands/init.md
assert_count "init.md: its deliberate mentions of carlos, in any case" "$IN" 1 "$(total_lines "$IN")" '[Cc][Aa][Rr][Ll][Oo][Ss]' 8

echo "== behaviour: refusals and legacy-runs =="
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_lean_workflow.py' \
     -k test_legacy_refusals >/dev/null 2>&1; then
  ok "test_legacy_refusals: --flow exits 2, schema-4 refuses unchanged, legacy-runs lists flow/schema markers"
else
  bad "test_legacy_refusals: --flow exits 2, schema-4 refuses unchanged, legacy-runs lists flow/schema markers"
fi

if [ "$fails" -gt 0 ]; then echo "verify-retirement: $fails FAIL"; exit 1; fi
echo "verify-retirement: all PASS"
