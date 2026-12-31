#!/usr/bin/env bash
# The cs plugin: its unit tests, and the plugin shell around them. A standing invariant.
# The hook wrapper is executed here rather than only read: a record appearing, or not, is what
# says the hook ran.
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

CS=plugins/cs
HK=$CS/hooks/hooks.json; SH=$CS/hooks/cs-hook.sh; DONE=$CS/commands/done.md; SETUP=$CS/commands/setup.md; PJ=$CS/.claude-plugin/plugin.json

echo "== the unit tests =="
# cs needs Python 3.10+. Each candidate is run, not merely looked up (Windows Store alias).
PY=()
for candidate in python3 python py; do
  args=()
  [ "$candidate" != py ] || args=(-3)
  "$candidate" ${args[@]+"${args[@]}"} -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1 || continue
  PY=("$candidate" ${args[@]+"${args[@]}"})
  break
done
if [ "${#PY[@]}" -eq 0 ]; then
  bad "cs unit tests: none of python3, python and py -3 is 3.10 or later"
  echo "$fails CHECK(S) FAILED"
  exit 1
fi
# The count is checked too: a discovery that finds nothing exits 0 on some interpreters.
if out=$(cd "$CS" && PYTHONDONTWRITEBYTECODE=1 "${PY[@]}" -m unittest discover -s tests 2>&1) &&
  printf '%s\n' "$out" | grep -qE '^Ran [1-9][0-9]* tests'; then
  ok "cs unit tests pass under ${PY[*]}"
else
  printf '%s\n' "$out"
  bad "cs unit tests pass under ${PY[*]}"
fi

echo "== the plugin shell =="
assert_has "the manifest names the plugin \`cs\`" "$PJ" '"name": "cs"'
assert_has "hooks.json registers \`UserPromptSubmit\`" "$HK" '"UserPromptSubmit"'
assert_has "hooks.json registers \`Stop\`" "$HK" '"Stop"'
assert_count "both hooks run \`cs-hook.sh\` under \`CLAUDE_PLUGIN_ROOT\`" "$HK" 1 "$(total_lines "$HK")" \
  'bash ..[$][{]CLAUDE_PLUGIN_ROOT[}]/hooks/cs-hook[.]sh..",$' 2
assert_has "hooks.json registers \`SessionStart\`" "$HK" '"SessionStart"'
assert_present "the session start runs \`cs-hook.sh\` under \`CLAUDE_PLUGIN_ROOT\` in refresh-wrapper mode" \
  "$HK" 1 "$(total_lines "$HK")" 'bash ..[$][{]CLAUDE_PLUGIN_ROOT[}]/hooks/cs-hook[.]sh.. refresh-wrapper"'
assert_present "the setup command runs \`cs-hook.sh\` under \`CLAUDE_PLUGIN_ROOT\` in setup mode" \
  "$SETUP" 1 "$(total_lines "$SETUP")" '^bash "[$][{]CLAUDE_PLUGIN_ROOT[}]/hooks/cs-hook[.]sh" setup$'
assert_present "the done fallback points at \`/cs:setup\`" "$DONE" 1 "$(total_lines "$DONE")" '/cs:setup'
assert_present "the wrapper probes each interpreter by running it for 3.10+" "$SH" 1 "$(total_lines "$SH")" \
  'sys[.]version_info >= \(3, 10\)'
assert_present "the done command is hidden from the model" "$DONE" 1 "$(total_lines "$DONE")" \
  '^disable-model-invocation: true$'

echo "== the issue log =="
IS=$CS/cs_tool/issues.py; LI=$(total_lines "$IS")
assert_present "failures go to \`issues.md\` under the cs home" "$IS" 1 "$LI" 'return store[.]home[(][)] / "issues[.]md"$'
assert_present "a section records the \`Occurrences\` field the harvest reads" "$IS" 1 "$LI" '"[*][*]Kind[*][*]: %s · [*][*]Occurrences[*][*]: 1" % kind,'
assert_present "a crash is described without its message: the error type and the cs frames" "$IS" 1 "$LI" 'type[(]error[)][.]__name__, " < "[.]join'
assert_present "a hook crash is recorded" "$CS/cs_tool/hook.py" 1 "$(total_lines "$CS/cs_tool/hook.py")" 'issues[.]crash[(]"hook"'
assert_present "the report command is hidden from the model" "$CS/commands/report.md" 1 "$(total_lines "$CS/commands/report.md")" '^disable-model-invocation: true$'
assert_present "the hook takes \`/cs:report\` before Claude does" "$CS/cs_tool/hook.py" 1 "$(total_lines "$CS/cs_tool/hook.py")" '^REPORT = re[.]compile[(]r"/cs:report'
assert_present "the window reports its own script errors" "$CS/cs_tool/ui.html" 1 "$(total_lines "$CS/cs_tool/ui.html")" '^addEventListener[(]"error"'
assert_present "the harvest always reads this machine's \`~/.claude/cs/issues.md\`" .claude/skills/feedback-harvest/SKILL.md 1 \
  "$(total_lines .claude/skills/feedback-harvest/SKILL.md)" '[*][*]This machine.s `~/[.]claude/cs/issues[.]md` is always a source[*][*]'

echo "== the review =="
UI=$CS/cs_tool/ui.html
assert_present "the Claude call of a review gets no \`--tools\`" "$CS/cs_tool/summarize.py" 1 "$(total_lines "$CS/cs_tool/summarize.py")" '"--tools", ""'
assert_absent "the window never turns text into markup (\`innerHTML\`)" "$UI" 1 "$(total_lines "$UI")" 'innerHTML|insertAdjacentHTML|document[.]write'
assert_present "the README says that unsent drafts go to Claude" "$CS/README.md" 1 "$(total_lines "$CS/README.md")" 'unsent drafts included[*][*]'

echo "== the hook wrapper, executed =="
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
PAYLOAD='{"hook_event_name":"UserPromptSubmit","session_id":"s1","cwd":".","prompt":"hello"}'
# stub <dir> <name>...: an interpreter that is on PATH and fails, like the Store alias.
stub() {
  local dir=$1 name; shift
  mkdir -p "$dir"
  for name in "$@"; do
    printf '#!/bin/sh\nexit 1\n' > "$dir/$name"
    chmod +x "$dir/$name"
  done
}
# hook <cs home> <PATH>
hook() {
  printf '%s' "$PAYLOAD" |
    env -u CS_INTERNAL CLAUDE_CODE_SESSION_ATTENDED=1 CS_HOME="$1" PATH="$2" "$BASH" "$SH" 2>&1
}
recorded() { [ -n "$(grep -rlF '"hello"' "$1" 2>/dev/null)" ]; }

if out=$(hook "$TMP/a" "$PATH") && [ -z "$out" ] && recorded "$TMP/a"; then
  ok "the wrapper passes the payload to cs.py and the prompt is recorded"
else
  bad "the wrapper passes the payload to cs.py and the prompt is recorded ($out)"
fi

# A broken python3 first on PATH: the next candidate must be used.
stub "$TMP/alias" python3
mkdir -p "$TMP/real"
REAL=$(command -v "${PY[0]}")
REAL_ARGS=${PY[*]:1}
printf '#!/bin/sh\nexec "%s" %s "$@"\n' "$REAL" "$REAL_ARGS" > "$TMP/real/python"
chmod +x "$TMP/real/python"
if out=$(hook "$TMP/b" "$TMP/alias:$TMP/real:$PATH") && [ -z "$out" ] && recorded "$TMP/b"; then
  ok "a failing python3 is skipped for the next interpreter"
else
  bad "a failing python3 is skipped for the next interpreter ($out)"
fi

stub "$TMP/none" python3 python py
if out=$(hook "$TMP/c" "$TMP/none:$PATH") && [ -z "$out" ] && [ ! -e "$TMP/c" ]; then
  ok "no qualifying interpreter: exit 0, silent, nothing written"
else
  bad "no qualifying interpreter: exit 0, silent, nothing written ($out)"
fi

# Only `py -3` qualifies, as on a Windows install with no python.exe on PATH.
stub "$TMP/launcher" python3 python
printf '#!/bin/sh\n[ "$1" = -3 ] || exit 1\nshift\nexec "%s" %s "$@"\n' "$REAL" "$REAL_ARGS" > "$TMP/launcher/py"
chmod +x "$TMP/launcher/py"
if out=$(hook "$TMP/d" "$TMP/launcher:$PATH") && [ -z "$out" ] && recorded "$TMP/d"; then
  ok "\`py -3\` is used when python3 and python fail"
else
  bad "\`py -3\` is used when python3 and python fail ($out)"
fi

# An interpreter that runs `-c` and reports 3.9. Picked for cs.py, it leaves a `.ran` marker.
mkdir -p "$TMP/old"
for name in python3 python py; do
  cat > "$TMP/old/$name" <<STUB
#!/bin/sh
[ "\$1" != -3 ] || shift
[ "\$1" = -c ] || { : > "\$0.ran"; exit 0; }
exec "$REAL" $REAL_ARGS -c 'import sys; sys.version_info = (3, 9, 0); exec(sys.argv[1])' "\$2"
STUB
  chmod +x "$TMP/old/$name"
done
if [ "$("$TMP/old/python3" -c 'import sys; print(sys.version_info[1])')" = 9 ] &&
  out=$(hook "$TMP/e" "$TMP/old:$PATH") && [ -z "$out" ] && [ ! -e "$TMP/e" ] &&
  [ -z "$(find "$TMP/old" -name '*.ran')" ]; then
  ok "an interpreter below 3.10 is rejected"
else
  bad "an interpreter below 3.10 is rejected ($out)"
fi

echo "== the wrapper modes, executed =="
# A home of their own: these modes read and write under it. Native form for Windows Python.
mkdir -p "$TMP/home/.local/bin"
NEWHOME=$TMP/home
! command -v cygpath >/dev/null 2>&1 || NEWHOME=$(cygpath -m "$NEWHOME")
# mode <name> <home> <PATH>
mode() {
  env HOME="$2" USERPROFILE="$2" CS_HOME="$TMP/f" PATH="$3" "$BASH" "$SH" "$1" 2>&1 </dev/null
}
WRAPPER=$TMP/home/.local/bin/cs
printf '#!/bin/sh\nexec "/gone/python" "/old/root/cs.py" "$@"\n' > "$WRAPPER"
if out=$(mode refresh-wrapper "$NEWHOME" "$PATH") && [ -z "$out" ] &&
  grep -qE '/plugins/cs/cs[.]py" "[$]@"' "$WRAPPER"; then
  ok "\`refresh-wrapper\` silently repoints an old wrapper at this plugin root"
else
  bad "\`refresh-wrapper\` silently repoints an old wrapper at this plugin root ($out)"
fi
if out=$(mode refresh-wrapper "$NEWHOME/none" "$PATH") && [ -z "$out" ] && [ ! -e "$TMP/home/none" ]; then
  ok "\`refresh-wrapper\` creates no wrapper"
else
  bad "\`refresh-wrapper\` creates no wrapper ($out)"
fi
out=$(mode setup "$NEWHOME/old" "$TMP/old:$PATH")
if [ $? -eq 1 ] && printf '%s' "$out" | grep -q 'no Python 3[.]10' && [ ! -e "$TMP/home/old" ]; then
  ok "\`setup\` with no qualifying interpreter says so and fails"
else
  bad "\`setup\` with no qualifying interpreter says so and fails ($out)"
fi

if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "$fails CHECK(S) FAILED"
fi
exit $(( fails > 0 ? 1 : 0 ))
