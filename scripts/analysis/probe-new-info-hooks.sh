#!/usr/bin/env bash
# Live probe of the hook inputs the new-info offer guard rests on
# (spec docs/superpowers/specs/2026-12-24-new-info-in-session-design.md, "Measured").
#
#   bash scripts/analysis/probe-new-info-hooks.sh [--agent]
#
# Loads a scratch plugin (one command, one agent, and logging PreToolUse:Skill and UserPromptSubmit
# hooks) with `claude --plugin-dir`, runs `claude -p` so the model invokes the command through the
# Skill tool, and prints what the hooks received: tool_input.skill, tool_input.args, the prompt
# field, and agent_type. With --agent the session is the plugin's agent (`--agent probe:probe-agent`),
# which shows whether the hook payload carries agent_type. It starts a real session, so it spends a
# few cents and needs a logged-in CLI; that is why run-verifications.sh does not run it. Runs
# unchanged from WSL and from Git Bash on Windows (PYBIN defaults to python3, then python).
set -u
agent=""
[ "${1:-}" != --agent ] || agent=1
if [ -z "${PYBIN:-}" ]; then
  if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys' >/dev/null 2>&1; then PYBIN=python3; else PYBIN=python; fi
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/plugin/.claude-plugin" "$work/plugin/commands" "$work/plugin/agents" "$work/plugin/hooks"
printf '{"name": "probe", "version": "0.0.1"}\n' > "$work/plugin/.claude-plugin/plugin.json"
cat > "$work/plugin/commands/echo.md" <<'MD'
---
description: probe command; run it when asked to use the probe echo command
---
Reply with exactly the text PROBE-RAN-$ARGUMENTS and nothing else.
MD
cat > "$work/plugin/agents/probe-agent.md" <<'MD'
---
name: probe-agent
description: probe agent
---
You are a probe. Do what the user asks, briefly.
MD
cat > "$work/plugin/hooks/log.py" <<'PY'
import json, os, sys
data = json.load(sys.stdin)
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks.log"), "a", encoding="utf-8") as log:
    log.write(json.dumps(data) + "\n")
PY
cat > "$work/plugin/hooks/hooks.json" <<'JSON'
{"hooks": {
  "PreToolUse": [{"matcher": "Skill", "hooks": [{"type": "command", "command": "\"$PYBIN\" \"${CLAUDE_PLUGIN_ROOT}/hooks/log.py\""}]}],
  "UserPromptSubmit": [{"matcher": "*", "hooks": [{"type": "command", "command": "\"$PYBIN\" \"${CLAUDE_PLUGIN_ROOT}/hooks/log.py\""}]}]
}}
JSON
export PYBIN
# Only the Skill tool is pre-approved; nothing bypasses permissions. --allowedTools takes a list,
# so a non-variadic flag follows it and the prompt is never read as a tool name.
flags=(-p --allowedTools Skill --plugin-dir "$work/plugin")
[ -z "$agent" ] || flags+=(--agent probe:probe-agent)
(cd "$work" && claude "${flags[@]}" "Invoke the Skill tool with skill probe:echo and args \"hello --offer\", then say DONE.") >"$work/out.txt" 2>&1
if [ ! -s "$work/plugin/hooks/hooks.log" ]; then echo "no hook payload was logged (claude unavailable, or not logged in)"; exit 1; fi
"$PYBIN" - "$work/plugin/hooks/hooks.log" <<'PY'
import json, sys
for line in open(sys.argv[1], encoding="utf-8"):
    d = json.loads(line)
    event = d.get("hook_event_name")
    if event == "UserPromptSubmit":
        print("UserPromptSubmit prompt=%r agent_type=%r" % (d.get("prompt"), d.get("agent_type")))
    elif event == "PreToolUse":
        ti = d.get("tool_input") or {}
        print("PreToolUse tool=%r skill=%r args=%r agent_type=%r" % (d.get("tool_name"), ti.get("skill"), ti.get("args"), d.get("agent_type")))
PY
# No Skill call logged: show what the session said, so a missing hook and a skipped call can be told apart.
grep -q '"PreToolUse"' "$work/plugin/hooks/hooks.log" || { echo "--- no PreToolUse:Skill logged; session output:"; cat "$work/out.txt"; }
