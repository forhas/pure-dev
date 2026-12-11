#!/usr/bin/env bash
# Run scripts/carlos.py <due|guard> with the first interpreter that is really Python 3.
#
# `command -v python3` is not enough: on Windows an unconfigured `python3` is a Microsoft Store
# alias that is on PATH and exits non-zero, so a bare `exec python3 ...` would make the guard
# silently inert for Carlos. Each candidate is probed by running it. No interpreter: exit 0, since
# a missing interpreter must not block a session (the due hook) or a non-Carlos write (the guard).
mode=${1:-}
case "$mode" in due|guard) ;; *) exit 0 ;; esac
script="$(dirname "${BASH_SOURCE[0]}")/../scripts/carlos.py"
for candidate in python3 python py; do
  command -v "$candidate" >/dev/null 2>&1 || continue
  args=()
  [ "$candidate" != py ] || args=(-3)
  "$candidate" "${args[@]}" -c 'import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)' >/dev/null 2>&1 || continue
  exec "$candidate" "${args[@]}" "$script" "$mode"
done
exit 0
