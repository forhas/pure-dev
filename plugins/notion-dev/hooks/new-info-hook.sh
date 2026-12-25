#!/usr/bin/env bash
# Run scripts/offer.py <guard|record-prompt> with the first interpreter that is really Python 3.
#
#   new-info-hook.sh guard    PreToolUse on Skill: vet a model-started new-info call
#   new-info-hook.sh prompt   UserPromptSubmit: record whether the latest prompt is a plain yes (silent)
#
# Same probe as carlos-hook.sh: `command -v python3` is not enough, since on Windows an unconfigured
# `python3` is a Microsoft Store alias that exits non-zero. Each candidate is run to prove it.
# No interpreter: exit 0, since a missing interpreter must not block a session.
mode=${1:-}
case "$mode" in guard) ;; prompt) mode=record-prompt ;; *) exit 0 ;; esac
script="$(dirname "${BASH_SOURCE[0]}")/../scripts/offer.py"
for candidate in python3 python py; do
  command -v "$candidate" >/dev/null 2>&1 || continue
  args=()
  [ "$candidate" != py ] || args=(-3)
  "$candidate" "${args[@]}" -c 'import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)' >/dev/null 2>&1 || continue
  exec "$candidate" "${args[@]}" "$script" "$mode"
done
exit 0
