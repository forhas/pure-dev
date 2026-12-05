#!/usr/bin/env bash
# notion-dev 2.0.0 retired the pre-0.36 build flows: `references/legacy/`, the
# `--flow=superpowers|feature-dev` override, the skills only those flows reached
# (flow-triage, plan-review, local-code-review) and pre-schema-5 runtime resumes.
# This harness pins that they stay gone and that every entry point refuses with the
# one message naming 1.x as the version that can finish an old run.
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
            "$ND/skills/local-code-review"; do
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
assert_has "runtime.py: \`SCHEMAS\` accepts schema 5 only" "$ND/scripts/runtime.py" 'SCHEMAS = (SCHEMA,)'
assert_lacks "runtime.py: \`init --legacy\` is gone" "$ND/scripts/runtime.py" '"--legacy"'
# 2.0.0 also deleted the code only a schema 1-4 runtime could reach: every state the runtime
# loads is schema 5, so no branch on its schema number may come back.
assert_lacks "runtime.py: no branch reads a runtime's \`state[\"schema\"]\`" "$ND/scripts/runtime.py" 'state["schema"]'
assert_lacks "workflow.py: no branch reads a runtime's \`state[\"schema\"]\`" "$ND/scripts/workflow.py" 'state["schema"]'
assert_lacks "workflow.py: no branch compares \`identity[\"schema\"] >=\`" "$ND/scripts/workflow.py" 'identity["schema"] >='
assert_lacks "workflow.py: no branch compares \`identity[\"schema\"] <\`" "$ND/scripts/workflow.py" 'identity["schema"] <'
assert_has "workflow.py: a runtime read directly is refused through \`supported(read_json(\`" \
  "$ND/scripts/workflow.py" 'supported(read_json('
assert_lacks "ticket: the \`--flow=lean|superpowers|feature-dev\` hint is gone" "$ND/commands/ticket.md" '--flow=lean|'
assert_lacks "next-task: the \`--flow=lean|superpowers|feature-dev\` hint is gone" "$ND/commands/next-task.md" '--flow=lean|'

assert_lacks "issue-log: a routine stop no longer leans on the retired flow-triage ledger" \
  "$ND/skills/issue-log/SKILL.md" 'The ledger already records'

echo "== no live file routes to a retired path =="
# A dangling route is the defect this release could leave behind: every hit is named.
hits=$(grep -rnE 'references/legacy/|notion-dev:(flow-triage|plan-review|local-code-review)|skills/(flow-triage|plan-review|local-code-review)/' \
  "$ND" 2>/dev/null || true)
if [ -z "$hits" ]; then ok "no live notion-dev file names a retired path"
else bad "no live notion-dev file names a retired path:"; printf '%s\n' "$hits" | sed 's/^/        /'; fi

echo "== behaviour: refusals and legacy-runs =="
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_lean_workflow.py' \
     -k test_legacy_refusals >/dev/null 2>&1; then
  ok "test_legacy_refusals: --flow exits 2, schema-4 refuses unchanged, legacy-runs lists flow/schema markers"
else
  bad "test_legacy_refusals: --flow exits 2, schema-4 refuses unchanged, legacy-runs lists flow/schema markers"
fi

if [ "$fails" -gt 0 ]; then echo "verify-retirement: $fails FAIL"; exit 1; fi
echo "verify-retirement: all PASS"
