#!/usr/bin/env bash
# `specSources` (3.2.0): opt-in cited spec sections in the review packet. A standing invariant:
# the mechanism is unit-tested; this pins what must stay true of the wiring so a project without the
# key cannot start paying for it. Default off: no import, no read beyond one config file, no new field.
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
SP=$ND/scripts/specs.py; RI=$ND/scripts/review_inputs.py; WF=$ND/scripts/workflow.py; RT=$ND/scripts/runtime.py
SCHEMA=$ND/schema/notion-dev.config.schema.json; README=$ND/README.md; LOG=$ND/CHANGELOG.md

echo "== the unit tests =="
PYBIN=${KNOWLEDGE_PY:-python3}
# By module name, not a discover pattern: a pattern that matches no file runs nothing and passes.
if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_spec_sources; then
  ok "specSources: no-key shapes, opt-in freeze, failures contained, client config shapes"
else
  bad "specSources: no-key shapes, opt-in freeze, failures contained, client config shapes"
fi

if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_spec_drift; then
  ok "specSources drift: folder and submodule pins, one fact per epic, broken commands stop"
else
  bad "specSources drift: folder and submodule pins, one fact per epic, broken commands stop"
fi

NI=$ND/commands/new-info.md; SD=$ND/references/spec-drift.md; NOTE=$ND/skills/epic-doc/references/note.md

echo "== claim checks citations (#120) =="
assert_present "claim imports specs.py only when the worktree opted in" "$WF" 1 "$(total_lines "$WF")" '^                    from specs import digests$'
assert_present "a claim that fails takes back the worktree it created" "$WF" 1 "$(total_lines "$WF")" '^    if worktree[.]exists[(][)]: quietly[(]"worktree", "remove", "--force"'

echo "== new-info --spec-drift (#121) =="
assert_present "new-info names the flag and reads the reference" "$NI" 1 "$(total_lines "$NI")" '^- `--spec-drift`: .*references/spec-drift[.]md'
assert_present "the reference runs specs.py drift" "$SD" 1 "$(total_lines "$SD")" 'specs[.]py" drift --project "\$REPO_ROOT"'
assert_present "the reference records the checked commit with specs.py mark" "$SD" 1 "$(total_lines "$SD")" 'specs[.]py" mark --project "\$REPO_ROOT"'
assert_present "the mark waits for every affected epic" "$SD" 1 "$(total_lines "$SD")" 'only when no affected epic failed'
assert_present "an incomplete ticket read stops before comparing" "$SD" 1 "$(total_lines "$SD")" 'A ticket that cannot be read stops the run'
assert_present "a drift fact always adds the Re-scope pending thread" "$NOTE" 1 "$(total_lines "$NOTE")" '`Spec change in` fact .*always fires'

echo "== default off: the feature is reached only through the key =="
assert_present "review_inputs enters the spec path only when specs were passed" "$RI" 1 "$(total_lines "$RI")" \
  '^    if specs:    # opt-in only'
assert_present "specs.py is imported lazily, inside that branch" "$RI" 1 "$(total_lines "$RI")" '^        from specs import snapshot$'
assert_absent "no module imports specs.py at the top level" "$RI" 1 "$(total_lines "$RI")" '^(import specs|from specs import)'
assert_absent "workflow.py never imports specs.py at the top level" "$WF" 1 "$(total_lines "$WF")" '^(import specs|from specs import)'
assert_absent "runtime.py never imports specs.py (the packet charge keys off a repeated prefix)" "$RT" 1 "$(total_lines "$RT")" '(import specs|from specs import)'
assert_present "workflow.py reads the key through one tolerant helper" "$WF" 1 "$(total_lines "$WF")" '^def spec_config\(worktree\):$'
assert_present "the helper imports specs.py only after the key is found" "$WF" 1 "$(total_lines "$WF")" '^    from specs import sources$'
HS=$(grep -n '^def spec_config' "$WF" | cut -d: -f1); HE=$((HS + 12))   # the helper body, before the next def
assert_absent "the helper runs no git command (no new command for a keyless project)" "$WF" "$HS" "$HE" 'git[(]|primary[(]|subprocess'
assert_present "the packet charge is added only for a completeness packet with a spec input" "$RT" 1 "$(total_lines "$RT")" \
  'if role == "completeness" and any\(name.startswith\(SPEC_INPUT_PREFIX\)'
assert_present "the repeated label prefix is the same literal specs.py uses" "$RT" 1 "$(total_lines "$RT")" '^SPEC_INPUT_PREFIX = "specsource-"$'
assert_present "specs.py names the same label prefix" "$SP" 1 "$(total_lines "$SP")" '^LABEL_PREFIX = "specsource-"$'

echo "== resolve is argv, never a shell =="
assert_absent "specs.py never spawns through a shell" "$SP" 1 "$(total_lines "$SP")" 'shell=True|os[.]system|os[.]popen'
assert_present "specs.py runs the resolver with no stdin and a timeout" "$SP" 1 "$(total_lines "$SP")" \
  'stdin=subprocess.DEVNULL, timeout=TIMEOUT'
assert_absent "specs.py uses no GNU-only flag" "$SP" 1 "$(total_lines "$SP")" 'readlink -f|date -d|stat -c|sed -i'

echo "== schema, docs, release =="
assert_present "the schema declares the optional specSources key" "$SCHEMA" 1 "$(total_lines "$SCHEMA")" '^    "specSources": \{$'
assert_present "the schema makes resolve an array, not a string" "$SCHEMA" 1 "$(total_lines "$SCHEMA")" \
  '"resolve": \{ "type": "array"'
assert_absent "specSources is not a required key" "$SCHEMA" 1 "$(total_lines "$SCHEMA")" '"required": \[[^]]*specSources'
assert_present "the CHANGELOG states there is no behavior change without the key" "$LOG" 1 "$(total_lines "$LOG")" \
  'No behavior change unless `specSources` is set'
GUIDE=$ND/references/spec-sources.md
assert_has "the README links the guide" "$README" '(references/spec-sources.md)'
assert_present "the guide has its title, with \`specSources\`" "$GUIDE" 1 "$(total_lines "$GUIDE")" '^# Review against an external spec: `specSources`'
assert_present "the guide says it is off by default" "$GUIDE" 1 "$(total_lines "$GUIDE")" 'Off by default; nothing changes unless the key is set'

if [ "$fails" -eq 0 ]; then echo "ALL CHECKS PASSED"; else echo "$fails CHECK(S) FAILED"; fi
exit $(( fails > 0 ? 1 : 0 ))
