# A fact no epic takes

Read by `commands/new-info.md` only. Repo-wide knowledge — tooling, docs, an engineering decision —
often changes no epic brief. It is saved to the knowledge bundle alone.

## When

Per fact, after its last epic, when the scope was empty or every epic in it ended
`unaffected`, `epic closed` or `not an epic`.
So an affected epic rules it out, including one where
the user chose **Skip** at the gate or one that `failed`; so does a stopped run.

## Gate

- Interactive: print the fact and `AskUserQuestion` — **Save** (default) / **Skip**. Under
  `--route` with `gate: true`, print `Source: human — <citation>` above it.
- `--non-interactive`, and `--route` with `gate: false`: save, and list it with the report's
  non-interactive decisions.

Skip writes nothing.

## Save

This is an Apply for the lock and for `--pr`; no lock is held at the gate.

1. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/primary_sync.py" take --project "$REPO_ROOT" --session <run id> --section apply --wait 600`,
   with `--lock-only` under `--pr`. Exit 1 → as `### Apply` says for it.
2. Under `--pr`: when this is the run's first write,
   `git -C $REPO_ROOT checkout -b <noteBranch> origin/<epicBranch>` and record `<startSha>`
   (`` ## `--pr` `` step 1); otherwise `git -C $REPO_ROOT checkout <noteBranch>`, then fetch
   `<epicBranch>` and rebase when it is no longer an ancestor, as `### Apply` does.
3. Invoke `notion-dev:knowledge` `capture --fact <fact>` with **no epic id**, passing `REPO_ROOT`,
   `<epicBranch>`, `LOCK_HELD` (under `--pr`, `--branch <noteBranch>`). `capture.md`'s `--fact`
   rules apply with these differences:
   - The only input is the fact text. There is no `KNOWLEDGE_CONTEXT`, so Collide's bundle search
     is the whole dedupe: run it for each candidate with more than one key phrase.
   - Commit subject: `docs(knowledge): note — <short fact>`.
   - The concept and its `log.md` line name no ticket or epic, and `sources[]` cites what the
     fact names.
   - A fact the Filter drops writes nothing: `KNOWLEDGE: empty`, `COMMIT: none`.
4. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/primary_sync.py" release --project "$REPO_ROOT" --session <run id>`,
   on every path.

`failed` records `partial:knowledge-capture`. A rejected push stops the run and writes the
unpushed commit's `blocked:` line, as `## Report` says for a `capture` push.

## Landing and report

No Notion entry and no ticket comment: no epic changed. Under `--pr` the pull request body lists
the fact as `bundle only`.

The fact's report adds one line:
`bundle only — knowledge: <captured|empty|failed|unavailable>`, or `bundle only — skipped`.
Under `--route` it is part of the outcome returned for the fact's `route:` line.
