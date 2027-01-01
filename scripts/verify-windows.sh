#!/usr/bin/env bash
# Windows CLI support — notion-dev works from a Windows-native Claude Code session (Git Bash)
# exactly as it does from WSL: the `knowledge.python` config key `/notion-dev:setup` writes and
# every command reads, LF-forced knowledge.py output, a repo-wide .gitattributes, a
# windows-latest CI job for the script harness, and README prerequisites.
#
# Spec: this PR's brief (Windows CLI support for notion-dev).
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh
. ./scripts/lib/instruction-view.sh

ND=plugins/notion-dev; SCHEMA=$ND/schema/notion-dev.config.schema.json; SETUP=$ND/commands/setup.md; README=$ND/README.md; KPY=$ND/scripts/knowledge.py; WF=.github/workflows/verify.yml
assert_has "schema: knowledge.python key with default python3" "$SCHEMA" '"python": { "type": "string", "default": "python3"'
L=$(total_lines "$SETUP"); SP=$ND/scripts/setup_project.py; LS=$(total_lines "$SP")
assert_present "setup: probes python3, python, py -3 in order" "$SETUP" 1 "$L" 'python3 --version.*python --version.*py -3 --version'
assert_present "setup: says that Windows runs in \`Git Bash\`" "$SETUP" 1 "$L" 'On Windows every command runs in Git Bash, from Git for Windows'
assert_present "setup: names the route to it there, \`winget install Python\`" "$SETUP" 1 "$L" 'winget install Python'
assert_present "setup: names the route to iwe that works on Windows, \`npm i -g @iwe-org/iwe\`" "$SETUP" 1 "$L" 'npm i -g @iwe-org/iwe` .also on Windows'
assert_present "setup_project.py: looks for \`python3\`, \`python\` and \`py -3\` in that order" "$SP" 1 "$LS" 'for name in [(]"python3", "python", "py -3"[)]:'
# Only an interpreter that ran is written, and only when it is not the default: an unusable name
# would outlive the missing interpreter.
assert_present "setup_project.py: writes \`python\` only when one was found and it is not \`python3\`" "$SP" 1 "$LS" \
  'if python and python != .*"python", "python3"'
assert_present "setup_project.py: a \`--python\` that does not run is refused" "$SP" 1 "$LS" 'if given[.]get[(]"python"[)] and not runs[(]python[)]:'
for f in commands/work.md commands/new-info.md commands/knowledge.md references/bundle-only.md skills/knowledge/references/common.md; do
  n=$(total_lines "$ND/$f")
  case "$f" in commands/work.md)
    assert_has "$f: interpreter comes from configuration" "$ND/$f" 'knowledge.python'
    continue ;;
  esac
  assert_present "$f: python3 stands for knowledge.python" "$ND/$f" 1 "$n" '`python3` in every `knowledge.py` line below stands for `knowledge.python`'
done
assert_has "references/fact-routing.md: \`python3\` stands for \`knowledge.python\`" "$ND/references/fact-routing.md" '`python3` below stands for `knowledge.python`'
assert_has "knowledge.py: forces LF and UTF-8 on stdout and stderr" "$KPY" 'reconfigure(newline="\n", encoding="utf-8")'
KPYL=$(total_lines "$KPY")
KI0=$(find_line "$KPY" 1 "$KPYL" '^def iwe\(args, cwd, violations_exit=\(\)\):$')
KI1=$(find_line "$KPY" "$KI0" "$KPYL" '^def iwe_json\(')
assert_present "knowledge.py: the iwe capture decodes the child's output as \`encoding="utf-8"\`, not the locale code page" "$KPY" "$KI0" "$KI1" 'encoding="utf-8"\)$'
# The Windows retry must not be a blanket OSError catch: a vanished directory (a breaker
# retired this lock as stale) and a sharing violation need opposite answers, and retrying
# the first one can move a successor's lock aside.
assert_has "knowledge.py: a vanished lock directory has its own handler, never the retry" "$KPY" 'except FileNotFoundError:'
assert_has "knowledge.py: only a \`PermissionError\` retries the release rename" "$KPY" 'except PermissionError:'
assert_present "knowledge.py: the retry re-reads the owner before renaming again" "$KPY" "$KI0" "$KPYL" '_read_owner\(d\).get\("run"\) != a.run'
ED=$(instruction_view epic-doc)
assert_present "knowledge.py: taking the plan out of a brief writes bytes (\`wb\`), so its line ends stay on Windows" "$KPY" "$(find_line "$KPY" 1 "$KPYL" '^def cmd_brief_plan_out')" "$(find_line "$KPY" 1 "$KPYL" '^def cmd_epic_goal')" 'open\(a[.]brief, "wb"\)'

assert_has "gitattributes: LF everywhere" .gitattributes '* text=auto eol=lf'
assert_has "workflow: a windows-latest job runs the harnesses under bash" "$WF" 'runs-on: windows-latest'
WFL=$(total_lines "$WF"); WJ0=$(find_line "$WF" 1 "$WFL" '^  verify-windows:$')
# The Windows leg runs the WHOLE suite, discovered by glob, not one named harness. Pinning the
# glob rather than a filename is what keeps a new scripts/verify-*.sh covered on Windows the
# day it is added: a job listing harnesses by name silently leaves each new one Ubuntu-only,
# which is exactly the gap this job had while it invoked verify-knowledge-py.sh alone.
assert_present "workflow: Windows uses the shared run-verifications.sh runner" "$WF" "$WJ0" "$WFL" 'run: bash scripts/run-verifications[.]sh'
assert_count "workflow: both platform jobs use run-verifications.sh" "$WF" 1 "$WFL" 'run: bash scripts/run-verifications[.]sh' 2
assert_has "runner discovers scripts/verify-*.sh" scripts/run-verifications.sh 'scripts=(scripts/verify-*.sh)'
assert_has "runner tests each harness exit status" scripts/run-verifications.sh 'if bash "$harness"; then'
assert_has "runner checks aggregate failures" scripts/run-verifications.sh 'if [ "$failed" -gt 0 ]; then'
assert_present "workflow: the windows-latest job runs under \`shell: bash\`" "$WF" "$WJ0" "$WFL" 'shell: bash'
assert_has "workflow: the Windows job sets KNOWLEDGE_PY" "$WF" 'KNOWLEDGE_PY: python'
assert_has "verify-knowledge-py.sh: interpreter overridable via KNOWLEDGE_PY" scripts/verify-knowledge-py.sh 'PYBIN=${KNOWLEDGE_PY:-python3}'
KPS=scripts/verify-knowledge-py.sh
assert_lacks "verify-knowledge-py.sh: no hardcoded python3 invocation remains" "$KPS" 'python3 "$PY"'
assert_lacks "verify-knowledge-py.sh: no hardcoded python3 invocation of \$PYABS remains" "$KPS" 'python3 "$PYABS"'
assert_lacks "verify-knowledge-py.sh: no hardcoded python3 invocation via \$OLDPWD remains" "$KPS" 'python3 "$OLDPWD/'
assert_lacks "verify-knowledge-py.sh: no hardcoded python3 heredoc invocation remains" "$KPS" 'python3 -'
assert_has "README: Git for Windows prerequisite" "$README" 'Git for Windows'
assert_has "README: knowledge.python documented" "$README" 'knowledge.python'
LE=$(total_lines "$ED")
assert_present "epic-doc: Windows rename note on the lock" "$ED" 1 "$LE" 'On Windows.*renaming the lock directory can fail while another process holds a handle'

# The Stop guard runs on EVERY stop in every session, on both platforms, and a
# hook that errors on one of them is a hook nobody sees fail. Its behaviour is
# exercised by verify-stop-guard.sh; what belongs here is the platform contract.
GUARD=$ND/hooks/stop-guard.sh
GUARDCODE=$(mktemp)
sed 's/^[[:space:]]*#.*$//' "$GUARD" > "$GUARDCODE"
assert_has  "stop-guard: runs under \`#!/usr/bin/env bash\`, not a Windows shell" "$GUARD" '#!/usr/bin/env bash'
assert_lacks "stop-guard: no \`date -d\` (GNU-only date arithmetic)"   "$GUARDCODE" 'date -d'
assert_lacks "stop-guard: no \`stat -c\`"                              "$GUARDCODE" 'stat -c'
assert_lacks "stop-guard: no \`readlink -f\`"                          "$GUARDCODE" 'readlink -f'
assert_has  "stop-guard: freshness from file mtime via \`-mmin\`, never a parsed timestamp" "$GUARDCODE" '-mmin'
assert_lacks "stop-guard: takes no \`jq\` dependency"                  "$GUARDCODE" 'jq '
assert_has  "hooks.json: the command is invoked through \`bash\` so Windows does not pick the interpreter" \
  "$ND/hooks/hooks.json" '"command": "bash '
rm -f "$GUARDCODE"

# Runtime/telemetry use the same interpreter contract; behavioral fixtures are
# discovered by the existing Windows job through verify-runtime.sh.
for helper in runtime telemetry workflow issue_log primary_sync pr_gate closeout setup_project import_notion; do
  assert_has "$helper forces UTF-8 and LF output" "$ND/scripts/$helper.py" 'stream.reconfigure(encoding="utf-8", newline="\n")'
done
assert_has "runtime protocol uses the configured interpreter" "$ND/references/runtime.md" 'Use configured `knowledge.python` for `python3`'
assert_has "runtime harness supports Windows interpreter selection" scripts/verify-runtime.sh 'PYBIN=${KNOWLEDGE_PY:-python3}'

# A bare `bash` is not the Git for Windows bash. Windows `CreateProcess` — what
# `subprocess.run` uses with `shell=False` — searches System32 BEFORE PATH, so the name
# resolves to the WSL launcher stub, which exits 1 without running anything. Both Python
# spawn sites resolve the interpreter instead, or the runtime records a verification that
# never ran as a failure and the Stop-guard regression fails on Windows alone.
assert_has  "runtime resolves the bash interpreter rather than trusting the bare name" "$ND/scripts/runtime.py" 'shutil.which("bash")'
assert_has  "runtime verification spawns the resolved interpreter" "$ND/scripts/runtime.py" 'subprocess.run([bash_exe(),'
assert_lacks "runtime takes no bare \`bash\` spawn" "$ND/scripts/runtime.py" 'subprocess.run(["bash"'
assert_lacks "the runtime regression takes no bare \`bash\` spawn" scripts/tests/test_runtime.py 'subprocess.run(["bash"'
assert_has  "runtime rejects the System32 stub through \`_wsl_stub\`" "$ND/scripts/runtime.py" '_wsl_stub(found)'
assert_has  "runtime walks PATH itself when the stub is what PATH resolved to" "$ND/scripts/runtime.py" 'os.environ.get("PATH", "").split(os.pathsep)'
assert_has  "runtime falls back to the bare name, never to the rejected stub" "$ND/scripts/runtime.py" '_BASH_EXE = found or "bash"'

# A verification receipt is reusable only under the same toolchain, so the signature is
# computed in Python from values both platforms have. Shelling out to `uname` would make
# the signature depend on a tool Windows does not ship, and `stat -c`/`date -d` would
# make it depend on GNU coreutils; neither is available in Git Bash's minimal set the way
# it is on Ubuntu, and a receipt that cannot be fingerprinted is a receipt reused blind.
assert_has  "the environment signature is computed in Python, not by shelling out" \
  "$ND/scripts/runtime.py" '"platform": sys.platform'
assert_has  "the signature names the shell by basename, so an absolute path never splits it" \
  "$ND/scripts/runtime.py" 'os.path.basename(bash_exe())'
assert_lacks "the runtime takes no \`uname\` dependency" "$ND/scripts/runtime.py" 'uname'
assert_lacks "the runtime takes no \`stat -c\`" "$ND/scripts/runtime.py" 'stat -c'
assert_lacks "the runtime takes no \`date -d\`" "$ND/scripts/runtime.py" 'date -d'
# Delta artifacts are named relative to one directory, which is also what keeps a
# Windows absolute path (drive letter, backslashes) out of five separate index entries.
assert_has  "delta artifacts resolve against the index's own directory" \
  "$ND/scripts/runtime.py" 'Path(index["directory"]) / reference["file"]'
# The evaluation fixture's oracle is plain Python run through the configured interpreter:
# a fixture that only reproduces its defects on one platform cannot be the thing both
# CI legs compare against.
assert_has  "the evaluation oracle is selected by an environment variable, not a shell path" \
  scripts/fixtures/evaluation/oracle/test_scheduler.py 'os.environ["EVAL_SCHEDULER"]'
assert_has  "verify-evidence.sh supports Windows interpreter selection" \
  scripts/verify-evidence.sh 'PYBIN=${KNOWLEDGE_PY:-python3}'
# The probe compares BYTES, so the expectation file it is given must be LF. Python's
# default text mode writes CRLF on Windows, which would make a correctly delivered
# payload read as `mangled` on that leg alone -- it did, on this change's first CI run.
assert_has  "the probe regression writes its expectation without newline translation" \
  scripts/tests/test_runtime_evidence.py 'with path.open("w", encoding="utf-8", newline="") as stream'
# `tempfile` hands back Windows' 8.3 short path (`C:\Users\RUNNER~1\...`) while
# `Path.resolve()` — which the runtime applies to every path it stores — returns the long
# one, so any test comparing a raw fixture path against a stored one fails on the Windows
# leg alone against correct code. Fixing it per-site did not hold: it recurred in the next
# test that stored a path. Resolving the fixture root kills the whole class at its source,
# so this pins the ROOT, not the individual comparisons.
assert_has  "the shared fixture root is resolved, so no derived path is a short name" \
  scripts/tests/test_runtime.py 'Path(self.temp.name).resolve()'
assert_has  "the citation regression compares resolved paths on both platforms" \
  scripts/tests/test_runtime_evidence.py 'str(Path(second).resolve())'
assert_has "the host hook and ticket CLI round-trip native paths and UTF-8" \
  scripts/tests/test_boundaries.py 'def test_session_hook_and_ticket_cli_preserve_native_paths_and_utf8(self):'
assert_has "both platform suites execute the host boundary regressions" \
  scripts/verify-lean-workflow.sh "-p 'test_boundaries.py'"
assert_has "review preparation exercises configured steps and native paths" \
  scripts/tests/test_convergence.py 'def test_review_prepare_cli_uses_configured_steps_and_native_paths(self):'
assert_has "both platform suites execute the convergence regressions" \
  scripts/verify-lean-workflow.sh "-p 'test_convergence.py'"
assert_has "both platform suites execute the execution regressions" \
  scripts/verify-lean-workflow.sh "-p 'test_execution.py'"
assert_has "a follow-up keeps its letters under the Windows code page" \
  scripts/tests/test_scoped_execution.py "'PYTHONIOENCODING': 'cp1252'"
# git pathspecs are forward-slash on both platforms; a native Windows separator matches nothing
# and reports zero brief commits instead of failing.
assert_has "epic-goal hands git a forward-slash brief path" \
  plugins/notion-dev/scripts/knowledge.py 'rel = os.path.relpath(os.path.abspath(brief), os.path.abspath(repo)).replace(os.sep, "/")'
assert_has "both platform suites execute the epic-convergence regressions" \
  scripts/verify-decomposition.sh "-p 'test_decomposition.py'"
# Git for Windows writes worktree links as `C:/...`, WSL git as `/mnt/c/...`; neither follows
# the other's, so a run resumes only from the platform that claimed it.
assert_has "a run resumes only on the platform whose path form its worktree has" \
  plugins/notion-dev/scripts/workflow.py 'require(not other_system(path), "run "'
assert_has "a run of the other platform is named, not called lost" \
  plugins/notion-dev/scripts/route.py 'if other_system(where):'
assert_has "a damaged record is no path of the other platform: its raw value is asked, not its text" \
  plugins/notion-dev/scripts/route.py 'where = marker.get("runtime_state") or marker.get("worktree")'
assert_has "worktree paths compare case-insensitively on Windows" \
  plugins/notion-dev/scripts/workflow.py 'os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))'
assert_has "the lean suite defines the cross-platform resume regression" \
  scripts/tests/test_lean_workflow.py 'def test_a_run_claimed_on_the_other_platform_is_not_resumed_here'
assert_has "both platform suites execute the lean workflow regressions" \
  scripts/verify-lean-workflow.sh "-p 'test_lean_workflow.py'"
# The epic coordinator drives `claude --bg` sessions from Git Bash too: it decodes the CLI as
# UTF-8, asks Windows for a stopped session's exit code (os.kill(pid, 0) TERMINATES there), and
# its fixtures resolve the 8.3 short temp name like every other suite.
assert_has "both platform suites execute the coordinator regressions" \
  scripts/verify-coordinator.sh "-p 'test_coordinator.py'"
assert_has "coordinator.py decodes the claude CLI's output as UTF-8" \
  plugins/notion-dev/scripts/coordinator.py 'capture_output=True, encoding="utf-8", errors="replace"'
assert_has "coordinator.py reads a Windows process's liveness from its exit code, never os.kill" \
  plugins/notion-dev/scripts/coordinator.py 'kernel.GetExitCodeProcess(handle, ctypes.byref(code))'
assert_has "coordinator.py never runs a claude.cmd/.bat shim through cmd.exe: it runs the shim's target" \
  plugins/notion-dev/scripts/coordinator.py '        return shim_target(found)'
assert_has "the live probe resolves claude through coordinator.py, never the bare name Windows Python cannot find" \
  scripts/analysis/probe-background-sessions.sh '    return coordinator.claude_command()      # exactly what work --all will run'
assert_has "the coordinator's stop-guard test runs Git Bash through \`bash_exe\`, never System32's WSL stub" \
  scripts/tests/test_coordinator.py '    from runtime import bash_exe'
assert_has "the fake claude CLI writes UTF-8 like the real one, whatever the console code page" \
  scripts/tests/fake_claude.py 'stream.reconfigure(encoding="utf-8", newline="\n")'
assert_has "the live probe launches from Python, so Git Bash cannot rewrite a /plugin:command prompt into a path" \
  scripts/analysis/probe-background-sessions.sh 'launch() { tool launch "$1"; }'
assert_has "the coordinator fixtures resolve the temp root, so no path is a short name" \
  scripts/tests/test_coordinator.py 'self.dir = Path(self.temp.name).resolve()'
assert_has "await-review runs the fake gh under this interpreter, never a .cmd cmd.exe would re-parse" \
  "$ND/scripts/workflow.py" '        return [sys.executable, fake]'
assert_has "the script waits decode gh as UTF-8, not the Windows code page" \
  "$ND/scripts/workflow.py" 'encoding="utf-8", errors="replace", timeout=min(60, left))'
assert_has "the fake gh writes UTF-8 and LF whatever the console code page" \
  scripts/tests/fake_gh.py 'stream.reconfigure(encoding="utf-8", newline="\n")'
assert_has "merge_turn.py: a vanished turn directory has its own release handler, never the retry" \
  "$ND/scripts/merge_turn.py" 'except FileNotFoundError:'
assert_has "merge_turn.py: only a \`PermissionError\` (a Windows handle) retries the release rename" \
  "$ND/scripts/merge_turn.py" 'except PermissionError:'
assert_has "merge_turn.py: \`since\` is parsed with \`strptime\` and \`TIME_FORMAT\`, never with 3.8's fromisoformat" \
  "$ND/scripts/merge_turn.py" 'datetime.strptime(str(owner.get("since", "")), TIME_FORMAT)'
assert_has "the merge-turn fixtures resolve the temp root, so no path is a short name" \
  scripts/tests/test_merge_turn.py 'self.dir = Path(self.temp.name).resolve()'

LI=$ND/references/lean-intake.md
assert_present "lean-intake: the \`claim\` command carries no title, so none is rewritten to a path or run by the shell" "$LI" 1 "$(total_lines "$LI")" \
  '^python3 .*workflow[.]py" claim --project "[$]REPO_ROOT" --preflight "[$]RUN_MARKER" --ticket <key> --state "[$]RUNTIME_STATE"$'
assert_present "setup: a \`knowledge.python\` that does not run here is replaced with \`--python\`" "$SETUP" 1 "$L" \
  'knowledge[.]python` of the settings does not run here → give the one that does with `--python`'

assert_has "card.py: stdout and stderr are UTF-8 with LF, whatever the console code page" \
  "$ND/scripts/card.py" 'stream.reconfigure(encoding="utf-8", newline="\n")'
assert_has "facts_card.py: stdout and stderr are UTF-8 with LF, whatever the console code page" \
  "$ND/scripts/facts_card.py" 'stream.reconfigure(encoding="utf-8", newline="\n")'
if (cd scripts/tests && PYTHONDONTWRITEBYTECODE=1 PYTHONIOENCODING=cp1252 ${KNOWLEDGE_PY:-python3} -m unittest test_facts_card.FactsTests.test_path_with_space_and_hebrew) >/dev/null 2>&1; then
  ok "facts_card.py: prints UTF-8 and LF when Python's own default is cp1252"
else
  bad "facts_card.py: prints UTF-8 and LF when Python's own default is cp1252"
fi
assert_has "card.py: on Windows a source's bash is Git for Windows', located from \`git --exec-path\`, never PATH's" \
  "$ND/scripts/card.py" 'ok, out, _ = git(["--exec-path"], root, timeout=GIT_FAST)'
assert_has "card.py: a timed-out source's whole process tree is killed on Windows too" \
  "$ND/scripts/card.py" '["taskkill", "/T", "/F", "/PID", str(process.pid)]'
assert_has "the tickets command probes python3 by running it, so a Windows Store stub is skipped" \
  "$ND/bin/tickets" "sys.version_info >= (3, 8)"
assert_has "the tickets command tries python3, python and py in turn" \
  "$ND/bin/tickets" 'for candidate in python3 python py; do'
assert_has "the tickets command sets \`MSYS_NO_PATHCONV\`, so a title starting with / is never rewritten to a path" \
  "$ND/bin/tickets" 'export MSYS_NO_PATHCONV=1'
SHELLTESTS=$(mktemp)
# What Git Bash does to arguments, line ends and stdin shows only in a real call.
if (cd scripts/tests && PYTHONDONTWRITEBYTECODE=1 PYTHONIOENCODING=cp1252 ${KNOWLEDGE_PY:-python3} -m unittest test_tickets_shell) >"$SHELLTESTS" 2>&1; then
  ok "the tickets command: a Hebrew title, one that starts with /, paths with spaces, and rpc with CRLF on stdin"
else
  cat "$SHELLTESTS"; bad "the tickets command: a Hebrew title, one that starts with /, paths with spaces, and rpc with CRLF on stdin"
fi
rm -f "$SHELLTESTS"
assert_has "the new-info hook wrapper probes python3 by running it, so a Windows Store stub is skipped" \
  "$ND/hooks/new-info-hook.sh" "sys.version_info[0] == 3"
assert_has "the new-info hook wrapper tries python3, python and py in turn" \
  "$ND/hooks/new-info-hook.sh" 'for candidate in python3 python py; do'
NH=$ND/hooks/new-info-hook.sh
assert_present "the new-info hook wrapper ends in \`exit 0\` with no interpreter, so a session is never blocked" \
  "$NH" 1 "$(total_lines "$NH")" '^exit 0$'
assert_has "hooks.json: the Skill guard runs through bash, never a bare script" \
  "$ND/hooks/hooks.json" 'bash \"${CLAUDE_PLUGIN_ROOT}/hooks/new-info-hook.sh\" guard'
assert_has "hooks.json: the prompt recorder runs through bash, never a bare script" \
  "$ND/hooks/hooks.json" 'bash \"${CLAUDE_PLUGIN_ROOT}/hooks/new-info-hook.sh\" prompt'
assert_has "test_offer.py: the hook test resolves bash on PATH, so Windows runs Git Bash, not the System32 WSL launcher" \
  scripts/tests/test_offer.py 'subprocess.run([shutil.which("bash") or "bash", str(hook), "guard"]'
assert_has "offer.py: stdio is UTF-8 with LF, whatever the console code page" \
  "$ND/scripts/offer.py" 'stream.reconfigure(encoding="utf-8", newline="\n")'
assert_has "specs.py: a resolver's output is decoded as UTF-8 and CRLF is folded to LF, whatever the code page" \
  "$ND/scripts/specs.py" 'text = text.replace("\r\n", "\n")'
assert_has "specs.py: knowledge.python that names an existing file is one executable, so a Windows path with spaces survives" \
  "$ND/scripts/specs.py" 'out.extend([python] if os.path.exists(python) else python.split())'
assert_has "specs.py: drift unpacks git's archive with tarfile, never a tar binary" \
  "$ND/scripts/specs.py" 'with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:'
CARD=$ND/scripts/card.py
assert_present "card.py: the published argv has forward slashes (\`slashed\`)" "$CARD" 1 "$(total_lines "$CARD")" \
  'argv = \[slashed[(]word[)] for word in words [+] \[os.path.abspath[(]__file__[)]\]\]'
assert_present "card.py: the configured interpreter splits into words, a path to an existing file stays one" "$CARD" 1 "$(total_lines "$CARD")" \
  'words = \[python\] if os.path.isfile[(]python[)] else python.split[(][)]$'
SENV=$ND/hooks/session-env.sh
assert_present "session-env.sh: publishes through the launcher's -3 flag where only py exists" "$SENV" 1 "$(total_lines "$SENV")" \
  '\[ "[$]card_py" != py \] \|\| card_args=[(]-3[)]'

if [ "$fails" -gt 0 ]; then echo "verify-windows: $fails FAIL"; exit 1; fi
echo "verify-windows: all PASS"
