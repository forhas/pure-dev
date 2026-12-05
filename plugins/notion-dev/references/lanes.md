# Lanes — process weight follows what a change touches

Two lanes. `product` is the full process. `internal` (tooling, CI, docs, ops) is the light
one. Both are Notion tickets: an internal ticket is typed `internal` (`typeMap.internal`,
default label `Internal`) and is filed to `convergence.metaDestination`, never under a product
epic. `/notion-dev:create-task --type internal` does that filing.

`python3` below stands for the `knowledge.python` key, as everywhere.

## Classify at intake

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" lane --project "$REPO_ROOT" --type "<ticket type>" [--path <expected path>]... [--lane <override>]
```

Prints `{"lane", "reason"}`. The lane is `internal` only when the ticket's type is the
resolved `typeMap.internal` label and no path matches `lanes.highRiskPaths` (forward-slash
globs in the config; `**` crosses directories, `*` does not). Anything else is `product`.
`--lane` can only move toward safety: `--lane product` is honoured, `--lane internal`
never overrides a high-risk path and never turns a non-internal ticket internal. Record
the lane in the runtime and the result's `lane` field.

## Re-check at the build end

The paths known at intake are guesses; the diff is the fact.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" lane-recheck --project "$REPO_ROOT" --base <base> --head <branch> --lane <recorded>
```

Prints `{"lane", "changed", "paths"}` from the three-dot name-only diff of base and head. An
`internal` run whose diff touches a high-risk path comes back `lane: product, changed: true`:
write that lane into the result and run the full product process for the rest. A `product`
lane is never downgraded.

`exploration` and `runbook` lanes are not classified here; the coordinator dispatches them.
