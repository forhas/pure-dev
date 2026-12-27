---
description: Set up cs on this machine (the terminal command, old-install cleanup, first import)
disable-model-invocation: true
allowed-tools: Bash
---
Run this with the Bash tool, exactly as written:

```bash
bash "${CLAUDE_PLUGIN_ROOT}/hooks/cs-hook.sh" setup
```

It picks the first of `python3`, `python` and `py -3` that is Python 3.10 or later and runs
`cs.py setup`. Report its output to the user as it is: one line per change, or `nothing to change`,
then any warnings. If it fails, report the error and change nothing by hand.
