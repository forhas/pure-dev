#!/usr/bin/env bash
# PostToolUse on the Notion MCP: keep the on-disk ticket list the project card reads
# (scripts/tickets.py). Silent and fail-open: it never fails or blocks a tool call.
#
# Same probe as new-info-hook.sh: `command -v python3` is not enough, since on Windows an unconfigured
# `python3` is a Microsoft Store alias that exits non-zero. Each candidate is run to prove it.
script="$(dirname "${BASH_SOURCE[0]}")/../scripts/tickets.py"
for candidate in python3 python py; do
  command -v "$candidate" >/dev/null 2>&1 || continue
  args=()
  [ "$candidate" != py ] || args=(-3)
  "$candidate" "${args[@]}" -c 'import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)' </dev/null >/dev/null 2>&1 || continue
  PYTHONDONTWRITEBYTECODE=1 "$candidate" "${args[@]}" "$script" hook >/dev/null 2>&1
  exit 0
done
exit 0
