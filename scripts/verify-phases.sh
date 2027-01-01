#!/usr/bin/env bash
# Standing invariant: a product-lane ticket runs as fresh phase sessions -- build, then
# review+merge, then record -- each ending on the JSON result the coordinator chains. The
# build cannot hand over until a script has checked context.md, and each phase is a new host
# session adopting the same run. The mechanisms are code (tested below); these assertions pin
# where each command wires them, never the prose around them.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
ND=plugins/notion-dev
TICKET=$ND/references/run-ticket.md
FIN=$ND/references/finish-run.md
PHASES=$ND/references/phases.md
INTAKE=$ND/references/lean-intake.md
HANDOFF=$ND/scripts/handoff.py

echo "== handoff.py, lane in the runtime, phase-session adoption =="
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_handoff.py'; then
  ok "handoff sections, empty sections, unnamed files, generated paths, explicit no-choices, CLI exit, adoption"
else
  bad "handoff sections, empty sections, unnamed files, generated paths, explicit no-choices, CLI exit, adoption"
fi

echo "== route: where work goes on =="
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_work_route.py'; then
  ok "every state of a ticket, its pull request and its epic; resume-pr looks up the merge and the claim"
else
  bad "every state of a ticket, its pull request and its epic; resume-pr looks up the merge and the claim"
fi
assert_present "work asks \`workflow.py\` \`route\`, with \`--unattended\` for nobody to ask" "$ND/commands/work.md" 1 "$(total_lines "$ND/commands/work.md")" \
  'scripts/workflow[.]py" route --project [.] --target "<key>" .*\[--unattended\]$'
assert_order "work: \`on_yes\` runs before the owner's answers are written with \`tickets.py edit\`, so one yes is enough" "$ND/commands/work.md" 1 "$(total_lines "$ND/commands/work.md")" \
  order 'after the commands of `on_yes`: an edit keeps' edit '`tickets[.]py edit <key> --body-file - --seen <id>`'
assert_present "work: the \`phase\` of the answer is the one to use, not \`--phase\`" "$ND/commands/work.md" 1 "$(total_lines "$ND/commands/work.md")" \
  '^phase, whatever `--phase` said'
assert_present "work: a run that is \`stopped\` asks the owner in its result, \`to: owner\`" "$ND/commands/work.md" 1 "$(total_lines "$ND/commands/work.md")" \
  '^With `stopped`, `why` is also a question `to: owner`, ending "run `/notion-dev:work <key>`'
assert_present "work: \`--non-interactive\` always goes to route as \`--unattended\`" "$ND/commands/work.md" 1 "$(total_lines "$ND/commands/work.md")" \
  '^Add `--unattended` when `--non-interactive` was given'

echo "== run-ticket: the build phase =="
TL=$(total_lines "$TICKET")
assert_present "work: the hint offers \`--phase build|review|record|all\` and \`--lane product|internal\`" "$ND/commands/work.md" 1 5 \
  '^argument-hint: .*--phase build[|]review[|]record[|]all.*--lane product[|]internal'
S3=$(find_line "$TICKET" 1 "$TL" '^## 3\. ')
S4=$(find_line "$TICKET" 1 "$TL" '^## 4\. ')
S5=$(find_line "$TICKET" 1 "$TL" '^## 5\. ')
if [ -z "$S3" ] || [ -z "$S4" ]; then
  bad "run-ticket: sections 3 and 4 exist (the build-phase checks below are scoped to section 3)"
else
  assert_order "run-ticket section 3: \`lane-recheck\` runs before the PR is opened (Open a PR)" "$TICKET" "$S3" "$S4" \
    recheck 'workflow\.py" lane-recheck --project "\$REPO_ROOT" .*--state "\$RUNTIME_STATE"' \
    open '^Push only the ticket branch\. Open a PR against'
  assert_order "run-ticket section 3: \`lane-recheck\`, then \`handoff-check\`, then \`result-write\`" "$TICKET" "$S3" "$S4" \
    recheck 'workflow\.py" lane-recheck --project' \
    handoff 'workflow\.py" handoff-check --state "\$RUNTIME_STATE" --worktree "\$WORKTREE"' \
    result '^`workflow\.py result-write` \(`phase-done`, `phase: build`\)'
  assert_present "run-ticket section 3: the build result is \`phase: build\`, then the marker is stopped and the session stops" \
    "$TICKET" "$S3" "$S4" '`phase: build`\), marker stopped, stop\.'
  assert_present "run-ticket section 3: a product build ends at the PR unless \`phases.splitReview\` is false" \
    "$TICKET" "$S3" "$S4" 'Product lane unless `phases\.splitReview` is false:$'
fi
assert_present "run-ticket section 4: any other \`--phase build\` (internal, or no split review) ends after the confirmed merge as \`phase: review\`" \
  "$TICKET" "${S4:-1}" "$TL" '^Any other `--phase build` ends after the confirmed merge \(`phase: review`'

echo "== finish-run: the review and record phases =="
assert_order "a session that merged its own PR runs \`resume-pr --merged\` before it runs \`ticket\` again (finish-run)" "$FIN" 1 "$(total_lines "$FIN")" \
  rule 'just merged its own PR runs `resume-pr --merged` before it runs `ticket` again' takeover '`--take-over` only after the owner said yes'
assert_present "the same rule in run-ticket, before recording: \`resume-pr --merged\`" "$TICKET" "${S5:-1}" "$TL" 'run `workflow[.]py resume-pr --merged`'
assert_present "finish-run: reads \`references/phases.md\` first" "$FIN" 1 "$(total_lines "$FIN")" \
  '^Read `\$\{CLAUDE_PLUGIN_ROOT\}/references/phases\.md` first'
assert_present "finish-run: \`--phase review\` stops after a confirmed merge with \`phase-done\` and \`merge_sha\`" \
  "$FIN" 1 "$(total_lines "$FIN")" '^`--phase review` runs steps .* stops after a confirmed merge: result `phase-done`, `merge_sha`'
assert_present "finish-run: \`--phase record\` needs MERGED and takes the MERGED path through \`resume-pr --merged\`" \
  "$FIN" 1 "$(total_lines "$FIN")" '^`--phase record` needs MERGED and takes the MERGED path .*`resume-pr --merged`'
# The rule is hard-wrapped over two lines: one anchor per line, in order, so each clause is pinned.
assert_order "finish-run: on the \`internal\` lane knowledge is captured only when the session learned something" \
  "$FIN" 1 "$(total_lines "$FIN")" \
  lane 'On the `internal` lane \(runtime `lane`\)$' \
  rule '^   knowledge is captured only when the session learned something[.]$'
# #108: an internal child of an epic still updates that epic, which it may be the last ticket of. epic-doc
# stops only on `EPIC-UPDATE: none`, which is for a ticket without an epic.
REC=$ND/references/record.md
assert_present "record: an interactive run's last message leaves out an empty \`CLOSEOUT:\` block and \`NEW-INFO: none\`" \
  "$REC" 1 "$(total_lines "$REC")" '^`CLOSEOUT:` block, `NEW-INFO: none` and refused commands'
assert_present "intake: \`unpushed\` commits are asked about before the claim, and hold up no unattended run that was begun" "$INTAKE" 1 "$(total_lines "$INTAKE")" '^`unpushed` not empty: interactive, ask now .*go on after a no; non-interactive, go on$'
assert_present "record: \`epic-record\` runs epic-update on both lanes for every ticket with an epic" \
  "$REC" 1 "$(total_lines "$REC")" '[*][*]epic-record:[*][*] on both lanes, with an epic or a follow-up, invoke epic-update'
assert_present "epic-doc record stops for a missing epic on \`EPIC-UPDATE: none\` alone" \
  "$ND/skills/epic-doc/references/record.md" 1 "$(total_lines "$ND/skills/epic-doc/references/record.md")" \
  '`EPIC-UPDATE: none` → return `EPIC-DOC: none` and stop'

echo "== phases.md: ends, handoff, owner questions =="
PL=$(total_lines "$PHASES")
assert_present "phases: a phase marks its marker stopped with \`--cause \"phase-done: <phase>\"\`" "$PHASES" 1 "$PL" \
  'workflow\.py marker --path "\$RUN_MARKER" --phase <phase> --status stopped --cause "phase-done: <phase>"'
assert_present "phases: a product build ends at an open PR with \`handoff-check\` passed: \`phase-done\`, \`phase: build\`" "$PHASES" 1 "$PL" \
  '^\| build, `product` lane \| the PR is open and `handoff-check` passed \| `phase-done`, `phase: build` \|$'
assert_present "phases: review ends at a confirmed merge: \`phase-done\`, \`phase: review\`, \`merge_sha\`" "$PHASES" 1 "$PL" \
  '^\| review \| review-and-merge confirmed the merge \| `phase-done`, `phase: review`, `merge_sha` \|$'
assert_present "phases: record ends \`resolved\`, \`phase: record\`" "$PHASES" 1 "$PL" '^\| record \|.*`resolved`, `phase: record`'
assert_present "run-ticket: documents the handoff check's \`{\"passed\", \"missing\"}\` output" "$TICKET" 1 "$TL" \
  '^fixing context\.md until it passes\. It prints `\{"passed", "missing"\}`'
assert_present "phases: a phase needing the owner stops with \`questions\` and \`approvals_needed\` in its result" "$PHASES" 1 "$PL" \
  '`questions: \[\{"to": "owner", "text": \.\.\.\}\]`, `approvals_needed: \[\{"phrase":'
RP=$ND/references/review-phase.md
assert_present "review-phase: a finding disputing a decision is a \`questions\` entry \`to\` the build session" "$RP" 1 "$(total_lines "$RP")" \
  '`questions: \[\{"to": "build", "text": \.\.\.\}\]`'

echo "== intake: the lane and the handoff sections =="
assert_order "intake: records the lane with \`workflow.py lane\` in the runtime, passing \`--state \"\$RUNTIME_STATE\"\`" \
  "$INTAKE" 1 "$(total_lines "$INTAKE")" \
  lane '\(`workflow\.py lane`\) in the runtime$' \
  state '^with `--state "\$RUNTIME_STATE"` before planning'
assert_order "intake: context.md opens with \`## Decisions\`, then \`## Rejected alternatives\`" "$INTAKE" 1 "$(total_lines "$INTAKE")" \
  decisions '`context\.md` beside the runtime state opens with `## Decisions` and$' \
  rejected '^`## Rejected alternatives`: a bullet per'
# The prose and the checker must name the same sections and the same opt-out phrase.
assert_has "handoff.py checks \`## Decisions\` and \`## Rejected alternatives\`" "$HANDOFF" 'SECTIONS = ("## Decisions", "## Rejected alternatives")'
assert_has "handoff.py's opt-out is \`no non-obvious choices\`" "$HANDOFF" 'NO_CHOICES = "no non-obvious choices"'
assert_has "intake names the same opt-out, \`no non-obvious choices\`" "$INTAKE" '`no non-obvious choices`'

echo
if [ "$fails" -eq 0 ]; then
  echo "All checks passed."
else
  echo "$fails CHECK(S) FAILED"
fi
exit $((fails > 0))
