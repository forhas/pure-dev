# Lanes — process weight follows what a change touches

Two lanes. `product` is the full process. `internal` (tooling, CI, docs, ops) is the light
one. Both are tickets: an internal ticket has the type `internal` and never belongs under a product epic.

`python3` below stands for the `knowledge.python` key, as everywhere.

## Classify at intake

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" lane --project "$REPO_ROOT" --ticket <key> [--path <expected path>]... [--lane <override>] --state "$RUNTIME_STATE"
```

Prints `{"lane", "reason"}`. The lane is `internal` only when the ticket's type is the
`internal` and no path matches `lanes.highRiskPaths` (forward-slash
globs in the config; matching rules below). Anything else is `product`.
`--lane` can only move toward safety: `--lane product` is honoured, `--lane internal`
never overrides a high-risk path and never turns a non-internal ticket internal. `--state`
records the lane in the runtime, where a fresh phase session reads it (`resume-view` prints
`lane`); a recorded `product` is never lowered by a later call. Results carry it in `lane`.

## Recording

An `internal` ticket writes no entry on its epic unless it has follow-ups to file, which
go through `epic-update` as on any lane. When it has an epic, that
epic's brief is still updated by the normal `epic-doc record` step (record.md step 7).

## Matching rules (fail closed)

Every rule can only add matches, so it can only send work to the heavier lane. `**` crosses
directories, `*` and `?` stay inside one; `**/` also matches zero directories. Case is ignored
on every platform, a leading `/` is dropped, and a pattern naming a directory (`src` or `src/`)
matches everything under it. Renames are not detected (`--no-renames`): moving a file out of a
risky directory still lists its old path.

## Re-check before the PR opens

Run it at the end of the build, before the PR is opened (run-ticket.md section 3), so an upgrade
can still change review depth. The paths known at intake are guesses; the diff is the fact.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" lane-recheck --project "$REPO_ROOT" --base <base> --head <branch> --state "$RUNTIME_STATE"
```

Prints `{"lane", "changed", "paths"}` from the three-dot name-only diff of base and head, and
writes the lane back to the runtime. `--state` supplies the recorded lane; `--lane` without
`--state` re-checks a lane given by hand, and with both the safer one is checked. An
`internal` run whose diff touches a high-risk path comes back `lane: product, changed: true`:
write that lane into the result and run the full product process for the rest. A `product`
lane is never downgraded.

`exploration` and `runbook` lanes are not classified here; the coordinator dispatches them.
