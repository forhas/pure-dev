#!/usr/bin/env bash
# The primary-checkout lock — every section that commits from the primary checkout or rewrites
# the Notion epic page takes it through `primary_sync.py take` (which wraps `knowledge.py lock
# take`, then fetches, checks out and fast-forwards the base) and releases it through
# `primary_sync.py release`, with the wait spec §4 assigns; `read` never takes it. The take's
# lock-then-sync order and its release-on-failure are primary_sync.py's, proven by
# scripts/tests/test_primary_sync.py through verify-prose-scripts.sh.
#
# Spec: docs/superpowers/specs/2026-09-15-brief-freshness-and-parallel-tickets-design.md §4, §6
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh
. ./scripts/lib/instruction-view.sh

ND=plugins/notion-dev
NI=$ND/commands/new-info.md
KC=$ND/commands/knowledge.md
CT=$ND/commands/create-task.md
ED=$(instruction_view epic-doc)
KS=$(instruction_view knowledge)

TAKE='primary_sync\.py" take --project "\$REPO_ROOT" --session <run id> --section '
REL='primary_sync\.py" release --project "\$REPO_ROOT" --session <run id>'

# section <label> <file> <start-ere> <end-ere> <section-word> <wait>
section() {
  local label=$1 f=$2 s_re=$3 e_re=$4 word=$5 wait=$6
  local L; L=$(total_lines "$f")
  local s; s=$(find_line "$f" 1 "$L" "$s_re")
  [ -n "$s" ] || { bad "$label: start anchor not found ($s_re)"; return; }
  local e; e=$(find_line "$f" "$((s + 1))" "$L" "$e_re"); [ -n "$e" ] || e=$L
  assert_present "$label: takes the lock with \`primary_sync.py\` \`take\`, \`--section $word\` and \`--wait $wait\`" "$f" "$s" "$e" "${TAKE}${word} --wait ${wait}"
  assert_present "$label: releases it with \`primary_sync.py\` \`release\`" "$f" "$s" "$e" "$REL"
  assert_order "$label: take before release" "$f" "$s" "$e" take "${TAKE}${word}" release "$REL"
  assert_absent "$label: no hand-written \`pull --ff-only\` left beside the call" "$f" "$s" "$e" 'pull --ff-only origin <epicBranch>'
}

echo "== epic-update: the gate is silent under the lock =="
EU=$ND/skills/epic-update/references/with-followups.md; LEU=$(total_lines "$EU")
assert_present "epic-update: FILING_DECISIONS in context means the gate asks nothing" "$EU" 1 "$LEU" \
  'With `FILING_DECISIONS` in context this gate asks nothing'

echo "== epic-doc read takes nothing =="
LE=$(total_lines "$ED"); R0=$(find_line "$ED" 1 "$LE" '^## `read\('); RB=$(find_line "$ED" 1 "$LE" '^## Bootstrap')
assert_absent "epic-doc read never takes the lock" "$ED" "$R0" "$RB" 'lock take'

echo "== new-info.md =="
section "new-info apply" "$NI" '^### Apply' '^### Notion epic' apply 600
LI=$(total_lines "$NI"); A0=$(find_line "$NI" 1 "$LI" '^### Apply'); A1=$(find_line "$NI" 1 "$LI" '^### Notion epic')
# The lock is released between epics, so a later Apply must not assume the primary is still
# on the branch the previous epic left it on — an intervening locked writer may check out
# <epicBranch>, and note --apply then fails its HEAD-branch assertion.
assert_present "new-info apply: a later epic checks the branch out again after its take" "$NI" "$A0" "$A1" \
  'On a later epic, check the branch out again rather than assuming it survived'
assert_present "new-info apply: the later-epic checkout is \`checkout <noteBranch>\`, never \`checkout -b\`" "$NI" "$A0" "$A1" \
  'git -C \$REPO_ROOT checkout <noteBranch>` under `--pr`.*`checkout`, never `checkout -b`'
assert_present "new-info apply: \`note --apply\` receives \`LOCK_HELD\`" "$NI" "$A0" "$A1" 'operation `note --apply <epic-id>`.*LOCK_HELD'
assert_present "new-info apply: \`capture --fact\` receives \`LOCK_HELD\`" "$NI" "$A0" "$A1" 'operation `capture --fact <fact> <epic-id>`.*LOCK_HELD'
assert_present "new-info apply: \`record --bootstrap\` receives \`LOCK_HELD\`" "$NI" "$A0" "$A1" 'operation `record --bootstrap <epic-id>`.*LOCK_HELD'
echo "== knowledge.md =="
section "knowledge capture" "$KC" '^## `capture <ticket-id> <merge-sha>`$' '^## `migrate`$' capture 600
section "knowledge migrate" "$KC" '^## `migrate`$' '^## `curate`$'  migrate 600
section "knowledge curate"  "$KC" '^## `curate`$'  '^## Report$'   curate 600
# No interactive gate is ever held under the primary lock: the lock goes stale in 60 minutes,
# so questions answered under it are a live lock another run breaks while this one still writes.
LKC=$(total_lines "$KC"); CU0=$(find_line "$KC" 1 "$LKC" '^## `curate`$')
CU1=$(find_line "$KC" "$((CU0 + 1))" "$LKC" '^## Report$'); [ -n "$CU1" ] || CU1=$LKC
assert_order "knowledge curate: \`AskUserQuestion\` comes before the lock take" "$KC" "$CU0" "$CU1" \
  AskUserQuestion 'put it to the user with `AskUserQuestion`' take "${TAKE}curate"
echo "== create-task.md =="
section "create-task create" "$CT" '^### 3\.2 ' '^## Phase 4' create 600
LC=$(total_lines "$CT"); C0=$(find_line "$CT" 1 "$LC" '^### 3\.2 '); C1=$(find_line "$CT" 1 "$LC" '^## Phase 4')
assert_present "create-task 3.2: \`refresh(<epic-id>, create <key>)\` after the page has a parent" "$CT" "$C0" "$C1" 'operation `refresh\(<epic-id>, create <key>\)`'
assert_present "create-task 3.2: skipped under \`LOCK_HELD\` (epic-update filing)" "$CT" "$C0" "$C1" 'skip.*invoked with `LOCK_HELD`'
echo "== knowledge skill: capture commits through the write path =="
LK=$(total_lines "$KS")
assert_present "knowledge capture: commits and pushes through \`## The write path\`" "$KS" 1 "$LK" 'through `## The write path`'
assert_absent "knowledge capture: no longer states its own push (\`Then push as\`)" "$KS" 1 "$LK" 'Then push as `epic-doc record` pushes'
echo "== signatures =="
SIG=$ND/skills/issue-log/references/signatures.md; LS=$(total_lines "$SIG")
assert_present "signature \`lock-stale:primary\`"   "$SIG" 1 "$LS" '^\| `lock-stale:primary` \| unexpected \|'
assert_present "signature \`lock-timeout:primary\`" "$SIG" 1 "$LS" '^\| `lock-timeout:primary` \| degraded \|'
assert_present "signature \`partial:epic-doc\` now covers \`refresh\` in \`next-task.md\` and \`create-task.md\`" "$SIG" 1 "$LS" '^\| `partial:epic-doc` \| degraded \| `ticket.md`, `finalize.md`, `next-task.md`, `create-task.md` \|.*refresh'

if [ "$fails" -gt 0 ]; then echo "verify-primary-lock: $fails FAIL"; exit 1; fi
echo "verify-primary-lock: all PASS"
