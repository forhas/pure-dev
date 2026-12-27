#!/usr/bin/env bash
# Run `cs.py hook` (the hook payload is on stdin) with the first interpreter that is really
# Python 3.10 or later.
#
# `command -v python3` is not enough: on Windows an unconfigured `python3` is a Microsoft Store
# alias that is on PATH and exits non-zero. Each candidate is probed by running it. No
# interpreter: exit 0, since a missing interpreter must not block a session.
script="$(dirname "${BASH_SOURCE[0]}")/../cs.py"
for candidate in python3 python py; do
  command -v "$candidate" >/dev/null 2>&1 || continue
  args=()
  [ "$candidate" != py ] || args=(-3)
  "$candidate" "${args[@]}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' </dev/null >/dev/null 2>&1 || continue
  exec "$candidate" "${args[@]}" "$script" hook
done
exit 0
