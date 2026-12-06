#!/usr/bin/env bash
# Standing invariant: the deterministic procedures that used to live as prose the model re-executed
# every run (spec §5.10) are scripts, and each instruction site makes the one call. The scripts are
# tested (scripts/tests/test_<module>.py); this harness runs those tests and pins every call at its
# one site, so a site that drifts back to prose, or calls a script that no longer exists, goes red.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
ND=plugins/notion-dev

unit() {    # unit <test module> <label>
  if PYTHONDONTWRITEBYTECODE=1 $PYBIN -m unittest discover -s scripts/tests -p "$1.py" >/dev/null 2>&1; then
    ok "$2"
  else
    bad "$2"
  fi
}

echo "== issue_log.py =="
IL=$ND/skills/issue-log/SKILL.md
ILPY=$ND/scripts/issue_log.py
unit test_issue_log "header, entry format, dedup on the last heading, note in its own section, redaction refusals, CLI"
assert_present "issue-log makes the one \`issue_log.py\` \`record\` call with \`--evidence-file\`" "$IL" 1 "$(total_lines "$IL")" \
  'scripts/issue_log\.py" record --project "\$REPO_ROOT" --signature .* --kind .* --where .* --evidence-file <file>'
assert_present "issue-log routes a recurrence note through \`--note-file\`" "$IL" 1 "$(total_lines "$IL")" 'goes in `--note-file` on the same call'
assert_absent "issue-log no longer spells out the dedup steps" "$IL" 1 "$(total_lines "$IL")" 'Search for a line matching exactly'
assert_present "the script writes \`notion-dev-issues.md\`" "$ILPY" 1 "$(total_lines "$ILPY")" '^LOG_NAME = "notion-dev-issues\.md"$'
assert_present "the script refuses a field that is not \`one line\`" "$ILPY" 1 "$(total_lines "$ILPY")" 'field \+ " must be one line'
assert_present "the script dedups on the last matching heading, \`starts[-1]\`" "$ILPY" 1 "$(total_lines "$ILPY")" 'start = starts\[-1\]$'

echo
if [ "$fails" -eq 0 ]; then
  echo "All checks passed."
else
  echo "$fails CHECK(S) FAILED"
fi
exit $((fails > 0))
