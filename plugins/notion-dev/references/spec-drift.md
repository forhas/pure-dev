# `new-info --spec-drift` — facts from what changed in the spec

Read only for `/notion-dev:new-info --spec-drift [--since <rev>]`. It builds `FACTS` and their
`EPICS` from the project's `specSources`; `new-info` then runs as written, with its preconditions,
per-epic gate, commit, `--pr`, report and closeout. `python3` is `knowledge.python`.

`--since <rev>` is a revision of this repository: compare against the spec it pinned. Without it
the commit stored in `.claude/notion-dev.spec-checked.json` on `origin/<epicBranch>` is used.

## 1. Tickets

`git -C "$REPO_ROOT" fetch origin`. The epics are `## Scope` steps 1 and 2 together, without any
whose live status is in the resolved set. For each, `listEpicChildren(<epic-id>)`, then
`fetchTicket` every unresolved child. Write each full ticket body to its own file in a temporary
folder, and list them as `[{"key": "<KEY>-<n>", "epic": "<KEY>-<m>", "file": "<path>"}]`.

A ticket that cannot be read stops the run: a partial list would miss a change and then record it
as checked.

## 2. Compare

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/specs.py" drift --project "$REPO_ROOT" --ref origin/<epicBranch> --tickets <list.json> [--since <rev>]
```

A non-zero exit stops the run; report its error. Otherwise print, before any epic: every `changed`
entry (source, ID, status, tickets), every `missing` one (a ticket cites an ID no version has),
and every `unchecked` source (the stored commit had no such path).

- `baseline: true` — nothing is stored and no `--since` was given. Go to step 4 and report
  `baseline recorded at <revision>; nothing was compared`, or, when step 4 records nothing,
  `nothing was compared and no baseline was recorded`.
- `epics` empty — go to step 4 and report that no open ticket cites a changed section.

## 3. Facts

One per `epics` entry, in order: the fact is its `fact` verbatim and its `EPICS` is that one epic.
Do not reword, merge or add to them. `notion-dev:epic-doc` `note` adds the `Re-scope pending`
thread for each.

## 4. Record what was checked

If `## Scope` step 2's `findEpics` returned `null`, record nothing and say why: open epics without a
brief went unchecked. Otherwise record `revision` only when no affected epic failed: every one reads `updated`, `closed`,
`created+updated`, `skipped — epic closed`, `skipped — not an epic` or was skipped by the user at
the gate. A lock timeout, a rejected push, a conflicting rebase or a `failed` apply leaves the
stored commit unchanged, so the next run compares the same change again. A run started with
`--since` must be repeated with the same `--since`: say so in the report.

Inside a new `apply` section (take, work, release as `### Apply` does; under `--pr`, on
`<noteBranch>`, creating it as `## \`--pr\`` step 1 does when no epic did). A run with no facts has
no `<short fact>`: its `<noteBranch>` is `notes/new-info-<YYYYMMDD>-spec-checked`, its pull request
title `docs(spec): spec checked at <revision, 7 chars>`, and the body lists the `changed` and
`missing` entries, or says there were none.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/specs.py" mark --project "$REPO_ROOT" --revision <revision>
git -C "$REPO_ROOT" add .claude/notion-dev.spec-checked.json
git -C "$REPO_ROOT" diff --cached --quiet -- .claude/notion-dev.spec-checked.json || git -C "$REPO_ROOT" commit -m "docs(spec): spec checked at <revision, 7 chars>" -- .claude/notion-dev.spec-checked.json
```

Direct path: push `<epicBranch>`; a rejected push is never forced and adds a `blocked:` line like
a note commit's. Under `--pr` the commit lands with the pull request, so do this before `## \`--pr\``
step 3; an unmerged pull request leaves the stored commit as it was.
