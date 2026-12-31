# Pick a ticket — the next one of an epic

`/notion-dev:work <epic>` reads this file. It resolves exactly one ticket. `route` asked GitHub: `key` is
the ticket, in the epic's order the first that is accepted, waits for nothing and is not in progress
elsewhere; one that is in progress here comes first. `skipped` says why each one before it was passed
over. Never take a skipped ticket, never accept one and never use `--take-over` on your own: those are
the owner's decisions.

1. Show every `skipped` line (`key`, `why`).
2. **Goal check**, unless `then` is something other than `start`: unfinished work comes first. Fetch
   origin and locate `<knowledge.dir>/epic/<KEY>-<n>-*.md` on `origin/<epicBranch>`. No brief yet →
   epic-doc `record --bootstrap <epic>`, which takes the primary lock itself. A failed fetch is not a
   missing brief. Run `knowledge.py epic-goal` as `references/scope.md` §Selection says: its
   `recommendation` binds this selection.
3. `key` is empty → select nothing and give `why` with the skipped lines. Do not invent a ticket. `outcome`
   says which result to write.
4. Tell the owner which ticket it is and why. Pass on the brief's path and revision, so nothing is fetched
   twice, then read `${CLAUDE_PLUGIN_ROOT}/references/run-ticket.md` and follow it. Only when `then` is
   `review` or `record`, read `references/finish-run.md` instead.

A claim that answers `claimed-elsewhere`: run `route` for the epic once more and take what it names. A
stop or failure ends this run; never pick another ticket over unfinished owned work. A
runtime-authorized wait/yield is unfinished work, not an end.

The ticket's run writes the result. When none was selected (`none-selected`, `epic-complete`), write it here:
the `references/result.md` result with `workflow.py result-write --project . --from -` (JSON on stdin).
