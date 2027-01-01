#!/usr/bin/env bash
# Parallel ticket picking — `claimed-elsewhere` stays a run outcome, the rebase at
# the merge gate, per-invocation run ids and the `new-info --pr` epic-branch rebase;
# and 2.0's work --all --parallel: script waits, compatible batches, the merge turn.
# 2.0.0 removed the legacy ticket/next-task marker prose this also pinned; the lean
# claim and marker live in workflow.py and are unit-tested (verify-lean-workflow.sh).
#
# Spec: docs/superpowers/specs/2026-09-15-brief-freshness-and-parallel-tickets-design.md §7, §8
#       docs/superpowers/specs/2026-12-05-notion-dev-2-design.md §5.5 (waiting; parallel)
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
SIG=$ND/skills/issue-log/references/signatures.md
echo "== signatures: claimed-elsewhere is an outcome =="
LS=$(total_lines "$SIG")
assert_absent "signatures: claimed-elsewhere is a run outcome, never a signature row" "$SIG" 1 "$LS" '^\| `claimed-elsewhere` \|'

echo "== review-and-merge: rebase at the gate (repo-local) =="
for f in .claude/skills/review-and-merge/SKILL.md; do
  n=$(total_lines "$f"); M5=$(find_line "$f" 1 "$n" '^## 5\. Merge'); SR=$(find_line "$f" "$M5" "$n" '^## Safety rules')
  assert_present "$f: reads \`mergeStateStatus\` at the gate" "$f" "$M5" "$SR" 'gh pr view <pr> --json mergeStateStatus'
  assert_present "$f: \`BEHIND\` or \`DIRTY\` → \`git rebase origin/<base>\` in the worktree" "$f" "$M5" "$SR" '`BEHIND`.*`DIRTY`.*git rebase origin/<base>'
  assert_present "$f: the rebase also fires when the head is not a descendant of origin/<base>" "$f" "$M5" "$SR" 'merge-base --is-ancestor origin/<base> HEAD. fails'
  assert_present "$f: re-run verify, then \`git push --force-with-lease\`" "$f" "$M5" "$SR" 'verify.*git push --force-with-lease'
  assert_present "$f: a clean rebase triggers no new review round" "$f" "$M5" "$SR" 'clean rebase.*no new review round'
  assert_present "$f: \`.claude-plugin/plugin.json\` version conflict: take the base's value and re-apply the bump class" "$f" "$M5" "$SR" '\.claude-plugin/plugin\.json.*take the base.s value.*bump class'
  assert_present "$f: bump class recorded before the rebase (merge-base vs head)" "$f" "$M5" "$SR" 'bump class.*merge-base'
  assert_present "$f: any other conflict → \`git rebase --abort\` and the unmergeable stop" "$f" "$M5" "$SR" 'git rebase --abort.*unmergeable'
  assert_present "$f: rebase once, at the gate, never per round" "$f" "$M5" "$SR" 'once, at the gate, never per'
  assert_present "$f: the bump class is recorded before rebasing" "$f" "$M5" "$SR" 'before rebasing.*record the bump class'
  assert_present "$f: no manifest at the merge-base means the branch introduces the plugin — no class, no re-bump" "$f" "$M5" "$SR" 'no manifest at the merge-base → this branch introduces the plugin'
  assert_present "$f: the strictly-greater re-check is unconditional after any rebase" "$f" "$M5" "$SR" 'After any rebase.*unconditionally.*strictly greater'
  assert_present "$f: with no \`BUMP_CLASS\` recorded there is nothing to re-apply and nothing to re-check" "$f" "$M5" "$SR" '`BUMP_CLASS` on the base.s value and commit `chore: re-bump version after rebase`. No class recorded — the branch made no bump, or it introduces the plugin — means there is nothing to re-apply and nothing to re-check'
  assert_present "$f: the bounded re-read distinguishes \`UNKNOWN\` from \`BLOCKED\`" "$f" "$M5" "$SR" '`UNKNOWN`.*wait.*`BLOCKED`.*gate 1'
  assert_present "$f: a merge-ready status — \`CLEAN\`, \`HAS_HOOKS\`, \`UNSTABLE\` — continues rather than stopping" "$f" "$M5" "$SR" 'merge-ready status — `CLEAN`, `HAS_HOOKS`, `UNSTABLE` — is the rebase having settled, so continue'
  assert_present "$f: gate 1 is re-satisfied on the pushed head" "$f" "$M5" "$SR" 're-satisfy gate 1 on the pushed head'
  assert_order "$f: completeness gate, rebase, pre-merge check, merge command" "$f" "$M5" "$SR" \
    completeness '^4\. \*\*Completeness gate\*\*' rebase '^\*\*Rebase at the gate\.\*\*' premerge "Caller's pre-merge check" merge '^gh pr merge <pr> '
  assert_present "$f: the re-bump commit precedes the single push, which precedes gate 1's re-satisfaction" "$f" "$M5" "$SR" 're-bump version after rebase.*git push --force-with-lease.*re-satisfy gate 1 on the pushed head'
done

echo "== per-invocation run ids (#44) =="
for f in plugins/notion-dev/commands/new-info.md plugins/notion-dev/commands/knowledge.md; do
  n=$(total_lines "$f")
  assert_present "$f: defines \`<run id>\` once as a per-invocation token with \`date -u +%Y%m%dT%H%M%SZ\`" "$f" 1 "$n" '<run id>.*\$\(date -u \+%Y%m%dT%H%M%SZ\)'
  assert_absent "$f: no bare per-command label remains as the run id" "$f" 1 "$n" '`<run id>` is `(new-info|knowledge|create-task|next-task <KEY>-<n>)`'
done
echo "== new-info --pr rebase (#46) =="
NI=plugins/notion-dev/commands/new-info.md; LI=$(total_lines "$NI"); A0=$(find_line "$NI" 1 "$LI" '^### Apply'); A1=$(find_line "$NI" 1 "$LI" '^### Epic note')
assert_present "apply: a failed ancestry check rebases the note branch onto origin/<epicBranch>" "$NI" "$A0" "$A1" 'git -C \$REPO_ROOT rebase origin/<epicBranch>'
assert_present "apply: a conflicting rebase aborts, releases, and stops with the remaining epics skipped" "$NI" "$A0" "$A1" 'git -C \$REPO_ROOT rebase --abort.*release.*skipped'
assert_present "apply: on a later epic under --pr, the note branch is rebased only when \`origin/<epicBranch>\` is no longer an ancestor of HEAD" "$NI" "$A0" "$A1" 'git -C \$REPO_ROOT merge-base --is-ancestor origin/<epicBranch> HEAD'
assert_present "apply: the epic branch is fetched before the ancestry check" "$NI" "$A0" "$A1" 'git -C \$REPO_ROOT fetch origin <epicBranch>'
assert_present "apply: the fetch runs on every epic, so the first epic's recorded-sha comparison is meaningful" "$NI" "$A0" "$A1" 'on \*\*every\*\* epic.*`git -C \$REPO_ROOT fetch origin <epicBranch>`. Not only on a later one'
assert_present "apply: a successful rebase re-derives the proposal and re-enters \`### Gate\` on a changed \`DIFF\`" "$NI" "$A0" "$A1" 're-enter `### Gate` only when the new `DIFF` differs from the accepted one. Applying the pre-rebase proposal'
assert_present "apply: a rebase re-runs the live child lookup rather than keeping the pre-rebase \`CHILDREN\`" "$NI" "$A0" "$A1" '\*\*and re-run the live child lookup\*\* — do not keep the `CHILDREN` already in hand'
assert_present "apply: a successful rebase re-checks \`BOOTSTRAP\` before re-deriving" "$NI" "$A0" "$A1" '\*\*re-check `BOOTSTRAP` first\*\* — the rebase can have landed the very brief whose absence set it'
assert_present "apply: the \`BOOTSTRAP\` re-check covers every freshness path, not only the rebase" "$NI" "$A0" "$A1" 'The `BOOTSTRAP` re-check belongs to every one of these paths and not only to the rebase'
assert_present "apply: the first epic re-derives when \`origin/<epicBranch>\` moved since \`read\`" "$NI" "$A0" "$A1" 'Record the sha `read` resolved the brief at; on the first Apply, when `origin/<epicBranch>` no longer names that sha, re-derive'
assert_present "apply: every later direct Apply runs the same recorded-sha comparison" "$NI" "$A0" "$A1" '\*\*A later epic on the direct path needs that same comparison\.\*\*.*every later direct Apply runs the same recorded-sha comparison'
assert_order "apply: take, re-checkout, fetch, rebase" "$NI" "$A0" "$A1" \
  take 'primary_sync\.py" take --project "\$REPO_ROOT" --session <run id> --section apply' \
  recheckout 'git -C \$REPO_ROOT checkout <noteBranch>` under `--pr`.*`checkout`, never `checkout -b`' \
  fetch 'git -C \$REPO_ROOT fetch origin <epicBranch>' \
  rebase 'git -C \$REPO_ROOT rebase origin/<epicBranch>'

echo "== 2.0: script waits, compatible batches, the merge turn =="
PYBIN=${KNOWLEDGE_PY:-python3}
# By module name, not a discover pattern: a pattern that matches no file runs nothing and passes.
if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_merge_turn test_parallel; then
  ok "merge turn (exclusive, stale after 60 min, owner-only release), await-review against a fake gh, batches"
else
  bad "merge turn (exclusive, stale after 60 min, owner-only release), await-review against a fake gh, batches"
fi
RM=$ND/skills/review-and-merge/SKILL.md; LR=$(total_lines "$RM")
S4=$(find_line "$RM" 1 "$LR" '^## 4\. Final gates and merge'); SF=$(find_line "$RM" "$S4" "$LR" '^## Safety')
assert_order "review-and-merge: \`merge-turn take\`, rebase onto \`origin/<base>\`, \`workflow.py\" verify\`, \`pr_gate.py\" check\`, the pre-merge \`merge-turn confirm\`, merge, \`merge-turn release\`" "$RM" "$S4" "$SF" \
  take '^python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/workflow\.py" merge-turn take --ticket <key>$' \
  rebase '^git fetch origin <base> && git rebase origin/<base>$' \
  verify '^python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/workflow\.py" verify --project "\$REPO_ROOT" --state "\$RUNTIME_STATE" --worktree "\$WORKTREE"$' \
  pr-gate '^python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/pr_gate\.py" check --project "\$WORKTREE" --pr <pr> --head <reviewed-head> --base <base> --state "\$RUNTIME_STATE"$' \
  confirm '^   python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/workflow\.py" merge-turn confirm$' \
  merge '^   gh pr merge <pr> --<strategy> --match-head-commit <reviewed-head>$' \
  release '^   python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/workflow\.py" merge-turn release$'
assert_present "review-and-merge waits for a review in the script: \`await-review\` reads the snapshot" "$RM" 1 "$S4" \
  '^`python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/workflow\.py" await-review --pr <pr>` \(reads that snapshot\)\.$'
assert_present "review-and-merge snapshots the known ids with \`review-seen\` at its fixed path before every trigger" "$RM" 1 "$S4" \
  '^Before EVERY trigger snapshot the known IDs: `workflow\.py review-seen --pr <pr>` \(fixed path\);$'
assert_lacks "review-and-merge passes no shell variable from the snapshot call to the wait (\`\$SEEN\`)" "$RM" '$SEEN'
assert_has "the snapshot's fixed path is review-seen-<pr>.json in the primary's \`local_dir\`" \
  "$ND/scripts/workflow.py" '    return local_dir(primary(project)) / ("review-seen-" + str(int(pr)) + ".json")'
assert_lacks "review-and-merge has no \`sleep\` loop" "$RM" 'sleep'
assert_lacks "review-and-merge no longer waits with a host mechanism the model polls" "$RM" 'blocking host/task mechanism'
assert_present "review-and-merge force-pushes only inside the merge turn" "$RM" 1 "$S4" 'force-push outside the merge turn'
MT=$ND/skills/review-and-merge/references/merge-turn.md; LM=$(total_lines "$MT")
assert_present "merge-turn.md: a conflicting rebase aborts with \`git rebase --abort\`, releases, stops" "$MT" 1 "$LM" \
  '^- A conflicting rebase: `git rebase --abort`, release, stop as unmergeable\.$'
assert_present "merge-turn.md: a failed gate, stop or error releases too" "$MT" 1 "$LM" \
  '^- A failed verify, gate or `merge-gate`, or a stop or error of any kind: release, then stop or$'
assert_present "merge-turn.md: a moved HEAD is pushed with \`git push --force-with-lease\`, then rechecked" "$MT" 1 "$LM" \
  '`git push --force-with-lease`.*then recheck the$'
assert_present "merge-turn.md: the recheck is \`review-prepare --previous <accepted-worker>\` in the turn" "$MT" 1 "$LM" \
  '`review-prepare --previous <accepted-worker>`\) while holding$'
assert_present "merge-turn.md: required checks are waited on in \`gh pr checks <pr> --required --watch --interval 30\`, not polled" "$MT" 1 "$LM" \
  'Wait in `gh pr checks <pr> --required --watch --interval 30`'
assert_present "merge-turn.md: step 4 runs \`merge-turn confirm\` immediately before \`gh pr merge\`, never a take" "$MT" 1 "$LM" \
  '^session.s rebase\. So step 4 runs `merge-turn confirm` immediately before `gh pr merge`, never a$'
assert_present "merge-turn.md: anything but \`held: true\` at the confirm..." "$MT" 1 "$LM" '^`take`: anything but `held: true`$'
assert_present "merge-turn.md: \`merge-turn confirm\` never creates a turn" "$MT" 1 "$LM" \
  '^\| `merge-turn confirm` \| .*never creates a turn \| 0 held; 1 anything else: stop \|$'
assert_present "merge-turn.md: ...for this session stops the merge; never merge on an earlier take" "$MT" 1 "$LM" \
  '^for this session stops the merge; never merge on an earlier take\. Which stop it is:$'
assert_present "merge-turn.md: a failed confirm on this session's own \`stale: true\` turn is still its turn" "$MT" 1 "$LM" \
  '^- `stale: true` with `owner` naming this session: still your turn, only older than 60 minutes\.$'
assert_present "merge-turn.md: ...so release it (or take it again), then rebase and re-verify again" "$MT" 1 "$LM" \
  '^  Release it \(or take it again\), then rebase and re-verify again before any merge\.$'
assert_present "merge-turn.md: nothing to release only for a turn another session owns (\`owner\`)" "$MT" 1 "$LM" \
  '^- `owner` naming another session, or no turn at all: not yours, so nothing of yours to release\.$'
assert_present "merge-turn.md: the confirm row documents its \`stale\` key" "$MT" 1 "$LM" \
  '^\| `merge-turn confirm` \| `\{"held", "owner"\}`, plus `stale` when not held;'
assert_present "merge-turn.md: adoption only when the run marker names the caller (\`claude_session\`)" "$MT" 1 "$LM" \
  'ticket.s run marker names the caller \(`claude_session`\); otherwise it waits for the stale rule'
assert_present "merge-turn.md: a refused release is never retried; \`take\` again before any merge" "$MT" 1 "$LM" \
  '^and is no longer yours: never retry it, and `take` again before any merge\.$'
RE=$ND/references/drive-epic.md; LE=$(total_lines "$RE")
assert_present "work's argument hint offers \`--all\` and \`--parallel\`" "$ND/commands/work.md" 1 5 '^argument-hint: .*\[--all\] \[--parallel\]'
assert_lacks "drive-epic no longer refuses \`--parallel\` as not available" "$RE" 'is not available yet'
assert_present "drive-epic --parallel batches through \`compatible --project . --epic <epic>\`" "$RE" 1 "$LE" \
  '^python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/coordinator\.py" compatible --project \. --epic <epic>$'
assert_present "drive-epic --parallel waits on every open session in one \`wait\`" "$RE" 1 "$LE" \
  'coordinator\.py" wait --state "\$STATE" --session <session> --session <session> --seconds 540$'
assert_present "drive-epic: a ticket that was passed over is shown and never accepted" "$RE" 1 "$LE" '^lines and go on: never accept a ticket'
assert_present "drive-epic --parallel: a begun ticket in \`needs_owner\` stops the run before any launch" "$RE" 1 "$LE" '^`needs_owner` is not empty → launch nothing'
assert_present "drive-epic: a question that names \`/notion-dev:work <key>\` is never relayed back" "$RE" 1 "$LE" '^[*][*]A question that names `/notion-dev:work <key>`[*][*] is never relayed'
assert_present "drive-epic: a follow-up that waits for a decision starts after the yes and \`tickets accept <key> --seen <id>\`" "$RE" 1 "$LE" 'On their yes run `tickets accept <key> --seen <id>`.*launch only when that succeeded'
assert_present "drive-epic --parallel: the \`goal.recommendation\` of \`close\` or \`rescope\` begins nothing new" "$RE" 1 "$LE" 'on a `goal[.]recommendation` of `close` or `rescope` only$'
assert_present "drive-epic: the last message leaves out the \`CLOSEOUT:\` block" "$RE" 1 "$LE" '^waits for the owner[.] No `CLOSEOUT:` block'
assert_present "drive-epic: the last message is capped, at most 80 words" "$RE" 1 "$LE" '^[*][*]The last message: at most 80 words[*][*]'
assert_present "drive-epic: a block that stays (\`again: true\`) ends the run with the \`attach\` line" "$RE" 1 "$LE" '^[|] `blocked` [|].*tell the user the `attach` line.*`again: true`: end the run'
assert_present "drive-epic: a ticket whose \`## Surface\` list is missing runs alone" "$RE" 1 "$LE" '^`## Surface` lists are disjoint.*; a ticket$'
assert_present "drive-epic: a ticket of a batch (§3a) that has nothing to do ends alone" "$RE" 1 "$LE" '^   [|] `end` [|].*[(]§3a[)] only that ticket ends'
assert_present "drive-epic waits for the merge commit's CI with \`await-ci\` in the script" "$RE" 1 "$LE" \
  '^   `python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/workflow\.py" await-ci --project \. --ref <sha> --seconds 540`$'
assert_lacks "drive-epic no longer re-reads CI from the model every 60 s" "$RE" 're-read every 60 s'
assert_present "drive-epic: \`none\` only when no workflow runs on the push" "$RE" 1 "$LE" \
  '`none` \(no workflow runs on a push of those files\)$'
assert_present "drive-epic: runs not listed yet are \`pending\` (exit 1)" "$RE" 1 "$LE" \
  '`pending` \(exit 1, including runs not listed yet\) means run it$'
assert_present "drive-epic: \`superseded\` (runs \`cancelled\` by a later push) re-checks \`--ref <base branch>\`" "$RE" 1 "$LE" \
  '^   again\. `superseded` \(a later push `cancelled` the runs\) means run it with `--ref <base branch>`;$'
assert_present "drive-epic: still \`pending\` or \`superseded\` after 20 minutes is an escalation (one clock)" "$RE" 1 "$LE" \
  'Still `pending` or `superseded` after 20 minutes is an escalation\.$'
assert_present "drive-epic reports a \`blocked\` session once per block" "$RE" 1 "$LE" '^\| `blocked` \| .*reported once per block'
assert_lacks "README no longer says \`--parallel\` is not available" "$ND/README.md" 'is not available yet'

if [ "$fails" -gt 0 ]; then echo "verify-parallel: $fails FAIL"; exit 1; fi
echo "verify-parallel: all PASS"
