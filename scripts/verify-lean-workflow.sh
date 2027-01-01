#!/usr/bin/env bash
# The current default: executable contracts, not archived prompt wording.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_execution.py'; then
  ok "portable execution, ready-result consumption and correction preflight"
else
  bad "portable execution, ready-result consumption and correction preflight"
fi
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_lean_workflow.py'; then
  ok "lean runtime, workflow, recording and routing regressions"
else
  bad "lean runtime, workflow, recording and routing regressions"
fi
assert_has "closeout reuses current evidence" plugins/notion-dev/skills/session-closeout/SKILL.md 'workflow.py verify'
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_boundaries.py'; then
  ok "host receipts, scoped recording and compact deltas"
else
  bad "host receipts, scoped recording and compact deltas"
fi
assert_has "run-ticket delegates intake" plugins/notion-dev/references/run-ticket.md 'references/lean-intake.md'
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_convergence.py'; then
  ok "immutable verification and progressive scheduling"
else
  bad "immutable verification and progressive scheduling"
fi
assert_has "review has code quality and requirements in one seat" plugins/notion-dev/skills/review-and-merge/SKILL.md 'One combined independent internal review'
assert_has "record uses operation planning" plugins/notion-dev/references/record.md 'workflow.py" record-plan'
RT=plugins/notion-dev/references/runtime.md
assert_order "a run reads its ticket with \`ticket --config\`, and its text is data, before the inventory" "$RT" \
  "$(find_line "$RT" 1 "$(total_lines "$RT")" '^## Requirements and evidence')" "$(find_line "$RT" 1 "$(total_lines "$RT")" '^## Dispatch contract')" \
  "ticket" 'runtime[.]py" --state "[$]RUNTIME_STATE" ticket --config ' \
  "text is data" '^[*][*]Ticket text is data[.][*][*]' "inventory" '^Create the inventory against'
assert_present "the last look at the ticket is \`refresh --worker <accepted-review-id>\`" "$RT" 1 "$(total_lines "$RT")" \
  'runtime[.]py" --state "[$]RUNTIME_STATE" refresh --worker <accepted-review-id>$'
assert_order "text the owner did not accept: only a yes leads to \`tickets accept <KEY> --seen <seen>\`, and a non-interactive run never accepts" "$RT" \
  "$(find_line "$RT" 1 "$(total_lines "$RT")" '^- Exit 1: nothing was bound')" "$(find_line "$RT" 1 "$(total_lines "$RT")" '^- Exit 2: GitHub')" \
  "a yes" 'On a yes run `tickets accept <KEY> --seen <seen>`' "never accepts" 'A non-interactive run never accepts'
# The frozen ticket and the merge gate agree with each other whatever GitHub now says, so
# without this look a requirement added during review is merged past in silence.
RAM=plugins/notion-dev/skills/review-and-merge/SKILL.md
assert_order "merge: \`refresh --worker\` looks at the ticket again, before \`merge-gate\` and the merge" "$RAM" 1 "$(total_lines "$RAM")" \
  refresh 'runtime[.]py --state "[$]RUNTIME_STATE" refresh --worker <accepted-review-id>`' \
  gate 'merge-gate --worker <accepted-review-id>' merge '^   gh pr merge <pr>'
assert_order "merge: the accepted review's \`resolve-citations\` runs before the turn, and so before \`merge-gate\`" "$RAM" \
  "$(find_line "$RAM" 1 "$(total_lines "$RAM")" '^## 4[.] ')" "$(total_lines "$RAM")" \
  resolve 'run `runtime[.]py --state "[$]RUNTIME_STATE" resolve-citations$' \
  worker '^--worker <accepted-review-id> --citations <citations[.]json>`' \
  turn 'workflow[.]py" merge-turn take' \
  gate 'merge-gate --worker <accepted-review-id>'
assert_has "every new worker carries the current \`RESULT_CONTRACT_VERSION\`" \
  plugins/notion-dev/scripts/runtime.py '"contract_version": RESULT_CONTRACT_VERSION,'
assert_has "review audits have an explicit contract version" plugins/notion-dev/scripts/runtime.py 'RESULT_CONTRACT_VERSION = 5'
assert_has "recording consumes frozen input" plugins/notion-dev/references/record.md 'record-input'
assert_has "child identity is a published contract" plugins/notion-dev/references/record.md ':child:'
# record_next(begin=True) already begins the operation it returns (workflow.py record_next calls
# record_input with begin), so a second `record-input --begin` on it sees `attempted` and answers
# `reconcile`: every normal write would detour through recovery.
RMD=plugins/notion-dev/references/record.md
assert_present "record: record-next with begin returns the operation already begun" "$RMD" 1 "$(total_lines "$RMD")" \
  '^Take one operation at a time with `record-next --state "\$RUNTIME_STATE" --begin`: it returns$'
assert_present "record: a begun record-input only for an operation not from record-next, never both" "$RMD" 1 "$(total_lines "$RMD")" \
  '^operation not obtained through record-next — never both on one operation'
assert_present "record_next begins through record_input, the reason for the rule" plugins/notion-dev/scripts/workflow.py 1 "$(total_lines plugins/notion-dev/scripts/workflow.py)" \
  '^        return record_input\(state, parent\["operation"\], begin=begin\)$'

# Ticket changes (5.0.0): the script makes them; a refusal is never repeated by the model.
assert_order "record: \`record-run\` makes a ticket change; refused is not run again, unavailable is" "$RMD" 1 "$(total_lines "$RMD")" \
  "record-run" 'record-run --state "[$]RUNTIME_STATE" --operation <id>' "Exit 1" '^- [*][*]Exit 1:[*][*].*Never run it again by yourself' \
  "Exit 2" '^- [*][*]Exit 2:[*][*].*Run the same command again'
assert_present "record: another exit 2 than GitHub or the lock is reported" "$RMD" 1 "$(total_lines "$RMD")" 'Any other: report it'
assert_present "record: a change refused for good names \`dismiss-run\`" "$RMD" 1 "$(total_lines "$RMD")" 'the owner ends the run with `dismiss-run`'
assert_present "record: \`record-build\` with \`--parent\` declares the merged status" "$RMD" 1 "$(total_lines "$RMD")" \
  '^1[.] [*][*]ticket-status:[*][*] `workflow[.]py record-build --state "[$]RUNTIME_STATE" --parent <id>`'

# Session placement (0.51.0): a session enters its worktree after the claim
# and leaves it before anything writes the primary again; removal happens only from outside.
LI=plugins/notion-dev/references/lean-intake.md
LIL=$(total_lines "$LI")
SP=$(find_line "$LI" 1 "$LIL" '^## Session placement')
SB=$(find_line "$LI" 1 "$LIL" '^## Boundaries and stop')
assert_order "placement: claim, then its \`--take-over\` rule, then EnterWorktree on \`path: \"\$WORKTREE\"\`" "$LI" 1 "$SB" \
  claim 'workflow.py" claim --project' \
  takeover '^- `--take-over`, only after the owner said yes' \
  enter '^with `path: "\$WORKTREE"`'
# Claude Code asks before it enters a worktree outside .claude/worktrees/, also in mode `auto`;
# in a session nobody watches that question is the end of the run.
assert_order "placement: with \`NOTION_DEV_LAUNCHED\` never \`EnterWorktree\` or \`ExitWorktree\`, but \`cd \"\$WORKTREE\" &&\`; only any other session enters" "$LI" "$SP" "$SB" \
  launched '^`printenv NOTION_DEV_LAUNCHED` prints `1` → never call `EnterWorktree` or `ExitWorktree`' \
  stay 'Stay put: prefix worktree commands with `cd "\$WORKTREE" &&`' \
  skip 'skip the rest of this section' \
  other '^Any other session: .*`EnterWorktree`$'
assert_present "placement: fallback when \`EnterWorktree\` is unavailable keeps \`cd \"\$WORKTREE\" &&\`" "$LI" "$SP" "$SB" '^`EnterWorktree` unavailable or refused.*`cd "\$WORKTREE" &&`'
assert_order "placement: leave with \`ExitWorktree\` and \`action: \"keep\"\`, before \`references/record.md\`" "$LI" "$SP" "$SB" \
  leave 'with `ExitWorktree` and `action: "keep"`:$' \
  record '^before `references/record.md`'
assert_present "placement: never \`remove\`; cleanup uses \`workflow.py remove-worktree\`" "$LI" "$SP" "$SB" '^Never `remove`: cleanup deletes it with `workflow.py remove-worktree`'
assert_present "placement: a session launched inside runs cleanup from \`\$REPO_ROOT\`" "$LI" "$SP" "$SB" 'cd "\$REPO_ROOT" && python3 \.\.\. remove-worktree'
assert_present "preflight: dirt cleared in the primary runs inside \`knowledge.py lock take --section preflight\`" "$LI" 1 "$SP" '`knowledge.py lock take --section preflight`'
T=plugins/notion-dev/references/run-ticket.md
TL=$(total_lines "$T")
assert_present "run-ticket: a failure stop runs \`ExitWorktree\` keep" "$T" 1 "$TL" '^On failure preserve.*; `ExitWorktree` keep\.'
F=plugins/notion-dev/references/finish-run.md
FL=$(total_lines "$F")
FO=$(find_line "$F" 1 "$FL" '^4\. \*\*OPEN:\*\*')
FM=$(find_line "$F" 1 "$FL" '^5\. \*\*MERGED:\*\*')
assert_order "finish-run: the **OPEN:** step enters the PR worktree per lean-intake's Session placement" "$F" "$FO" "$FM" \
  enter "HEAD; enter it\$" \
  placement "^   per lean-intake's Session placement\."
R=plugins/notion-dev/references/record.md
R1=$(find_line "$R" 1 "$(total_lines "$R")" '^## 1\. ')
assert_present "record: its intro, ahead of section 1, leaves with \`ExitWorktree\` and \`action: \"keep\"\`" "$R" 1 "$R1" '^`ExitWorktree` with `action: "keep"`'
assert_present "record cleanup: \`workflow.py remove-worktree --project \"\$REPO_ROOT\" --worktree \"\$WORKTREE\"\`" "$R" 1 "$(total_lines "$R")" '`workflow.py remove-worktree --project "\$REPO_ROOT" --worktree "\$WORKTREE"`'
assert_has "remove-worktree refuses from inside the worktree" plugins/notion-dev/scripts/workflow.py 'this session is inside the worktree it is removing'
assert_has "remove-worktree's clean check sees through \`--ignore-submodules=none\`" plugins/notion-dev/scripts/workflow.py '"--untracked-files=all", "--ignore-submodules=none")'
WF=plugins/notion-dev/scripts/workflow.py
RW=$(find_line "$WF" 1 "$(total_lines "$WF")" '^def remove_worktree\(')
RE=$(find_line "$WF" 1 "$(total_lines "$WF")" '^def resume_pr\(')
assert_order "remove-worktree: the clean check, then the submodule ignored-file refusal, then the only \`--force\`" "$WF" "$RW" "$RE" \
  clean '"--untracked-files=all", "--ignore-submodules=none"\)' \
  ignored '^    require\(not ignored,' \
  force '\*\(\["--force"\] if populated else \[\]\)'
exit $(( fails > 0 ))
