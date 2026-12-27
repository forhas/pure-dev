#!/usr/bin/env bash
# /notion-dev:run-epic — the coordinator helper's behaviour, and the command contracts that use it.
#
# The helper is tested against a fake `claude` CLI (scripts/tests/fake_claude.py); the
# behaviour the fake emulates was measured live by scripts/analysis/probe-background-sessions.sh,
# which spends tokens and so is not part of this suite. The assertions below pin the mechanisms
# the command relies on — the helper calls and their order, the refusals — not its prose.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
ND=plugins/notion-dev
RE=$ND/commands/run-epic.md
NT=$ND/commands/next-task.md

echo "== coordinator.py =="
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_coordinator.py'; then
  ok "background sessions, state, outcomes, reports and relays"
else
  bad "background sessions, state, outcomes, reports and relays"
fi

if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_result.py'; then
  ok "the schema-1 JSON result: validation, atomic LF writes, tolerant reads"
else
  bad "the schema-1 JSON result: validation, atomic LF writes, tolerant reads"
fi

# By module name, not a discover pattern: a pattern that matches no file runs nothing and passes.
if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_roles; then
  ok "models by role: the defaults table, config overrides, the schema"
else
  bad "models by role: the defaults table, config overrides, the schema"
fi

echo "== run-epic.md =="
L=$(total_lines "$RE")
assert_present "run-epic is user-invoked only (\`disable-model-invocation: true\`)" "$RE" 1 5 '^disable-model-invocation: true'
assert_present "run-epic argument hint offers \`--serial\` and \`--non-interactive\`" "$RE" 1 5 '^argument-hint: .*--serial.*--non-interactive'
assert_order "one ticket's phase chain: start, build launch, wait, result-view, next-phase, next launch, judge, retire, finish" "$RE" 1 "$L" \
  start 'coordinator.py" start --project' \
  build-launch 'coordinator.py" launch --state "\$STATE" --kind phase --phase build --role build-product --prompt' \
  wait 'coordinator.py" wait --state "\$STATE" --session <session> --seconds 540$' \
  result-view 'coordinator.py" result-view --project' \
  next-phase 'coordinator.py" next-phase --state "\$STATE" --session <session>' \
  next-launch 'coordinator.py" launch --state "\$STATE" --kind phase --phase <phase> --ticket <ticket> --role <role> --parent <session>' \
  judge 'coordinator.py" judge --state "\$STATE" --session <session> --verdict <verdict>' \
  retire 'coordinator.py" retire --state' \
  finish 'coordinator.py" finish --state'
assert_present "the next phase launches with \`--kind phase\`, the helper's \`<phase>\`, \`<role>\` and \`<prompt>\` verbatim" "$RE" 1 "$L" \
  'coordinator\.py" launch --state "\$STATE" --kind phase --phase <phase> --ticket <ticket> --role <role> --parent <session> --prompt "<prompt>"$'
assert_present "the meta epic (\`convergence.metaDestination\` is \`epic:<epic-id>\`) builds with \`--role build-internal\`" "$RE" 1 "$L" \
  '^   when `convergence\.metaDestination` is `epic:<epic-id>`, launch with `--role build-internal`$'
assert_present "the run-epic argument hint offers \`--ticket <key>\` (one unit)" "$RE" 1 5 '^argument-hint: .*\[--ticket <key>\]'
assert_present "one unit builds \`/notion-dev:ticket <key> --non-interactive --phase build\`" "$RE" 1 "$L" \
  'prompt `/notion-dev:ticket <key> --non-interactive --phase build \[\| guidance\]`'
assert_present "a question for the build session goes through \`escalate\` from \`<review-session>\` to \`<build-session>\`" "$RE" 1 "$L" \
  'coordinator\.py" escalate --state "\$STATE" --from <review-session> --to <build-session>$'
assert_present "a remediation resumes on the next tier, \`next-phase\`'s \`remediation_tier\`; \`--relay\` keeps it (spec §5.6)" "$RE" 1 "$L" \
  '^\(`next-phase` shows it as `remediation_tier`\); `--relay` \(rows marked so\) keeps the tier, and a$'
assert_present "run-epic: a \"no higher tier\" refusal is an escalation" "$RE" 1 "$L" '^refusal "no higher tier" is an escalation\.'
assert_count "run-epic: the four non-failure remediations are \`--relay\`" "$RE" 1 "$L" '(remediate|a) `--relay`' 4
assert_present "the \`remediate\` CLI passes \`--relay\` through" "$ND/scripts/coordinator.py" 1 "$(total_lines "$ND/scripts/coordinator.py")" \
  'emit\(remediate\(args\.state, args\.session, args\.prompt, args\.relay\)\)'
assert_present "an owner question is relayed with \`--question\`, never composed" "$RE" 1 "$L" \
  'coordinator\.py" relay --state "\$STATE" --session <session> --question "<question>" --asked-at <ASKED>$'
assert_present "the relay's source is the result's \`approvals_needed\`" "$RE" 1 "$L" \
  '^A session that needs the owner stops with it in its result: `approvals_needed` \(each with the$'
assert_present "the relay's other source is the result's \`questions\` addressed \`to: owner\`" "$RE" 1 "$L" \
  '^exact phrase it will accept\) and `questions` addressed `to: owner`'
assert_present "\`result-view\` exit 2 is an open item, never accepted (§5.1)" "$RE" 1 "$L" \
  '`result-view` exit 2 is an open item too\.$'
assert_present "\`none-selected\` ends the run (§7)" "$RE" 1 "$L" '^\(`none-selected`: every remaining child is blocked, or none is left\)'
PROBE=scripts/analysis/probe-background-sessions.sh
assert_present "the live probe's check 9 launches with a role's \`--model\` and \`--effort\` from Python" "$PROBE" 1 "$(total_lines "$PROBE")" \
  '^    bg\("--model", sys\.argv\[2\], "--effort", sys\.argv\[3\], sys\.argv\[4\]\)$'
assert_has "the epic's build session is a \`/notion-dev:next-task\` launched \`--non-interactive --phase build\`" "$RE" '--prompt "/notion-dev:next-task <epic-id> --non-interactive --phase build'
assert_present "next-task passes \`--phase build\` on to ticket" "$NT" 1 "$(total_lines "$NT")" '^Pass `--phase build`, `--non-interactive` and guidance to ticket\.$'
assert_present "result.md: \`blocked\` holds only external causes; a stopped turn's cause is in \`notes\`" "$ND/references/result.md" 1 "$(total_lines "$ND/references/result.md")" \
  '^`failed` with its cause in `notes`; `blocked` holds only external causes'
assert_has "the wait runs in the foreground at the Bash tool's 600000 ms timeout" "$RE" "Bash tool's timeout at 600000 ms"
assert_has "a remediation resumes the ticket's own session through \`remediate\`" "$RE" 'coordinator.py" remediate --state "$STATE" --session <session>'
assert_has "an approval reaches the ticket only through \`relay\`" "$RE" 'coordinator.py" relay --state "$STATE" --session <session> --phrase'
assert_has "a \`--non-interactive\` coordinator never relays" "$RE" '`--non-interactive` coordinator never relays'
assert_has "the approval is asked in plain text, not AskUserQuestion" "$RE" 'plain text — not AskUserQuestion'
assert_has "a confirmed fact launches in a fresh session through a quoted heredoc" "$RE" "--fact \"<fact>\" --prompt \"\$(cat <<'RUN'"
assert_has "the confirmed fact's \`run:\` line runs \`--non-interactive\`" "$RE" '<its run: line, verbatim> --non-interactive'
assert_has "a refusal is exit 2 with an \`error\`, never retried blindly" "$RE" 'Exit 2 is a refusal with an `error`'
assert_has "a coordinator that \`no longer owns\` its run stops at once" "$RE" '`no longer owns` means another session adopted'
assert_has "a \`resume forked\` refusal is retried once after 10 seconds" "$RE" '`resume forked` means the session had not'
assert_has "recording outcomes come from \`record-result.json\`, not the report" "$RE" '`record-result.json` beside its runtime'
assert_has "a declined fact is recorded with \`--fact\`" "$RE" '--verdict declined --fact'
assert_has "an accepted fact is recorded with its \`run:\` line before the coordinator waits" "$RE" '--verdict accepted --fact "<fact>" --run'
assert_has "a resumed run launches every \`pending_facts\` entry without asking again" "$RE" 'entry in `pending_facts` is a yes the user already gave'
assert_has "the new-info launch names the accepted fact it routes (\`--fact\`)" "$RE" '--kind new-info --parent <session> --fact "<fact>" --prompt'

assert_has "the run ends with the \`notion-dev:session-closeout\` workspace pass" "$RE" 'workspace pass of `notion-dev:session-closeout`'
assert_present "run-epic forbids launching with \`claude -p\`" "$RE" 1 "$L" '^with `claude -p`, and never pass'
assert_present "run-epic forbids \`--dangerously-skip-permissions\`" "$RE" 1 "$L" 'never pass a permission-bypass flag \(`--dangerously-skip-permissions`,$'
assert_present "run-epic forbids \`--permission-mode bypassPermissions\`" "$RE" 1 "$L" '^`--permission-mode bypassPermissions`\) to any session'
assert_lacks "run-epic never runs \`claude -p\` itself" "$RE" 'claude -p "'
assert_lacks "run-epic never takes the shared lock" "$RE" 'knowledge.py" lock'
assert_lacks "run-epic never uses AskUserQuestion to ask" "$RE" 'use AskUserQuestion'
assert_lacks "coordinator.py never builds a \`--print\` call" "$ND/scripts/coordinator.py" '"--print"'
assert_lacks "coordinator.py never passes \`--dangerously-skip-permissions\`" "$ND/scripts/coordinator.py" 'dangerously-skip-permissions'

echo "== next-task, ticket, finalize =="
assert_lacks "next-task no longer takes \`--depth=N\`" "$NT" '--depth=N'
assert_has "next-task stops a \`--depth\` caller before any write" "$NT" '`--depth` given → stop before any write'
assert_has "next-task names the replacement \`/notion-dev:run-epic\`" "$NT" 'use `/notion-dev:run-epic <epic>`'
assert_has "next-task carries the ticket's \`OUTCOME:\` line and \`NEW-INFO:\` and CLOSEOUT blocks, every line" "$NT" '`OUTCOME:` line, `NEW-INFO:` and CLOSEOUT blocks verbatim, every line'
assert_has "next-task copies every field of the ticket's result except \`command\`" "$NT" 'every field of the ticket run'"'"'s result except `command`'
assert_present "next-task writes its result with \`result-write\`" "$NT" 1 "$(total_lines "$NT")" 'workflow.py result-write --project \. --from -'
for f in ticket finalize; do
  assert_present "$f writes its result with \`result-write\`" "$ND/commands/$f.md" 1 "$(total_lines "$ND/commands/$f.md")" 'workflow.py result-write --project "\$REPO_ROOT" --from -'
done
assert_present "new-info writes its result with \`result-write\`" "$ND/commands/new-info.md" 1 "$(total_lines "$ND/commands/new-info.md")" 'workflow.py result-write --project "\$REPO_ROOT" --from -'
assert_present "new-info under \`--route\` leaves the ticket's result alone" "$ND/commands/new-info.md" 1 "$(total_lines "$ND/commands/new-info.md")" 'Under `--route` the calling ticket run writes its own result'
assert_present "result.md: every tracked closeout item is a \`followups\` entry" "$ND/references/result.md" 1 "$(total_lines "$ND/references/result.md")" '^Every `tracked:` item of the closeout is a `followups` entry'
assert_has "run-epic omits \`--epic\` when a fact's epic is \`unknown\`" "$RE" 'Omit `--epic` when `epic` is `unknown`'
assert_present "run-epic writes its own result with \`result-write\`" "$RE" 1 "$L" 'workflow.py result-write --project \. --from -'
for f in ticket finalize next-task new-info run-epic; do
  assert_lacks "$f no longer saves a markdown report (\`save-report\`)" "$ND/commands/$f.md" 'save-report'
done
assert_has "new-info states one \`OUTCOME:\` line for the run" "$ND/commands/new-info.md" "- \`OUTCOME: resolved\` when every epic of every fact reads"
assert_has "run-epic judges a new-info session by its own contract, not §5" "$RE" 'It is not a ticket, so §5 does not apply'
assert_has "ticket may run inside a \`run-epic\` run" "$ND/commands/ticket.md" 'authorized next-task or run-epic run'
assert_has "finalize may run inside a \`run-epic\` run" "$ND/commands/finalize.md" 'authorized ticket/next-task/run-epic run'

assert_present "every launch marks its session with \`NOTION_DEV_LAUNCHED\`" "$ND/scripts/coordinator.py" 1 \
  "$(total_lines "$ND/scripts/coordinator.py")" 'settings = [{]"env": [{]"NOTION_DEV_LAUNCHED": "1"[}][}]'

echo "== policy paths that admit run-epic =="
assert_has "review-accounting admits a \`run-epic\` relay of the typed phrase" "$ND/references/review-accounting.md" 'other sanctioned path is a `run-epic` relay'
assert_has "new-info: a \`run-epic\` background launch on the owner's explicit yes" "$ND/commands/new-info.md" "\`run-epic\` background launch on the owner's explicit yes"
assert_has "fact-routing: a handed-off fact can reach new-info through a \`run-epic\` launch" "$ND/references/fact-routing.md" 'or through a `run-epic` launch'
assert_has "README documents \`/notion-dev:run-epic\`" "$ND/README.md" '| `/notion-dev:run-epic <epic-id>` |'
assert_lacks "README no longer offers \`--depth\` on next-task" "$ND/README.md" 'next-task <epic> --depth'

echo
if [ "$fails" -eq 0 ]; then echo "verify-coordinator: all checks passed"; else echo "verify-coordinator: $fails check(s) failed"; fi
[ "$fails" -eq 0 ]
