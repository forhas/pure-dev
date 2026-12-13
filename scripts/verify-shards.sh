#!/usr/bin/env bash
# Standing invariant: CI's Windows shards together run every harness exactly once.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
fails=0
ok() { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p 'test_shards.py'; then
  ok "shard partition, argument and failure behaviour"
else
  bad "shard partition, argument and failure behaviour"
fi

# The real harness set with the real weights, at five shards, as the matrix pin below says. Plain `sort`,
# not `sort -u`, so a harness listed twice shows.
listed=$(for i in 0 1 2 3 4; do bash scripts/run-verifications.sh --list --shard "$i" 5; done | LC_ALL=C sort)
globbed=$(printf '%s\n' scripts/verify-*.sh | LC_ALL=C sort)
if [ "$listed" = "$globbed" ]; then
  ok "five shards list every harness exactly once"
else
  bad "five shards list every harness exactly once"
fi

WF=.github/workflows/verify.yml
L=$(total_lines "$WF")
assert_present "workflow: each Windows shard passes \`strategy.job-index\` and \`strategy.job-total\`" "$WF" 1 "$L" \
  'run: bash scripts/run-verifications[.]sh --shard "\$\{\{ strategy[.]job-index \}\}" "\$\{\{ strategy[.]job-total \}\}"'
assert_present "workflow: \`fail-fast: false\`, so one red shard does not cancel the others" "$WF" 1 "$L" '^      fail-fast: false$'
assert_present "workflow: shards set \`TEMP\`, \`TMP\` and \`TMPDIR\` on the workspace drive" "$WF" 1 "$L" '"TEMP=\$t","TMP=\$t","TMPDIR='
# A shared push group drops pending runs, and a dropped main run is a release never tagged.
assert_present "workflow: a push gets its own concurrency \`group:\` by \`github.run_id\`; pull_request runs share by ref" "$WF" 1 "$L" \
  '^  group: verify-\$\{\{ github[.]event_name == .pull_request. && github[.]ref [|][|] github[.]run_id \}\}$'
assert_present "workflow: a \`ci-ok\` job exists for the branch ruleset to require" "$WF" 1 "$L" '^  ci-ok:$'
# GitHub counts a skipped required check as success, so the job must run even after a failure.
assert_present "workflow: the summary job runs under \`if: always()\`" "$WF" 1 "$L" '^    if: always[(][)]$'
assert_present "workflow: any result other than \`success\` fails the summary job" "$WF" 1 "$L" '\[ "\$r" = success \] [|][|] .*exit 1'
assert_count "workflow: \`needs: [verify, verify-windows, verify-python-floor]\` on the summary and tag jobs" "$WF" 1 "$L" \
  '^    needs: \[verify, verify-windows, verify-python-floor\]$' 2
assert_present "workflow: the Windows matrix is \`shard: [0, 1, 2, 3, 4]\`, named by runner index" "$WF" 1 "$L" \
  '^        shard: \[0, 1, 2, 3, 4\]$'
assert_present "workflow: superseded runs stop, \`cancel-in-progress: true\`" "$WF" 1 "$L" '^  cancel-in-progress: true$'
assert_present "workflow: the summary job's \`RESULTS\` are every needed job's result" "$WF" 1 "$L" \
  '^          RESULTS: .*join[(]needs[.][*][.]result, . .[)]'
# The default temp path was an 8.3 short name (RUNNER~1), which catches unresolved path
# comparisons. The moved temp directory has to stay one, or that coverage is gone.
assert_present "workflow: temp is handed to the suite by its 8.3 \`ShortPath\`" "$WF" 1 "$L" '[$]t = .*[.]ShortPath$'
assert_present "workflow: the job fails if the drive gave no short name (\`throw\`)" "$WF" 1 "$L" 'if [(][$]t -eq [$]long[)] [{] throw '
exit $(( fails > 0 ))
