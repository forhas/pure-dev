---
name: epic-update
description: Record a merged ticket on its epic, create the follow-ups its run filed, and close the epic when its goal is met.
---

# epic-update

The `epic-record` operation of a run, on either lane. Inputs: RUNTIME_STATE, the planned operation, `record-facts.json`,
REPO_ROOT. The follow-ups were settled before planning (`references/follow-ups.md`). Ask nobody anything.

1. **Declare.** `workflow.py record-build --state "$RUNTIME_STATE" --parent <id>` makes one `create` per follow-up
   and, with an epic, the `epic-log` comment on this resolution. Write no entry of your own beside it.
2. **Make them** with `record-next` and `record-run` (`record.md` step 2). The comment comes last: it names the
   new tickets. Refused: report it, make the other follow-ups with `record-run` all the same, and stop here:
   the comment has to wait and the epic stays open.
3. **Read the goal, now that the entry is there.** Without an epic, go to step 5. Take the brief from
   `origin/<epicBranch>` into a scratch file. When this resolution changed the epic's source spec or a
   recorded decision, add the `Re-scope pending` thread to that copy; epic-doc record writes the same one.

   `knowledge.py epic-goal --epic <KEY>-<n> --brief <copy> --window <convergence.rateWindow> --threshold <convergence.rateThreshold> --budget <convergence.briefBudget> --retrieve-budget <knowledge.retrieveBudget> --retrieve-share <convergence.briefRetrieveShare>`

   Omit a flag whose key is unset, and `--brief` when there is no brief. Exit 2 is a failed read: close nothing.
4. **Close only on a met goal:** `recommendation: close`, `rehome` empty and `errors` empty, and the merged change
   had an accepted review. Then declare the late child, and make it with `record-run`:

   `workflow.py record-child --state "$RUNTIME_STATE" --parent <id> --name close-epic --target <epic key> --payload -` with `{"ticket_call":{"op":"close_epic","args":{"key":"<epic key>"}}}` on stdin.

   Otherwise leave the epic open and report why: tickets in `rehome` (the owner moves them, or closes the epic
   with `tickets close-epic <key> --open-tickets keep|drop`), each `errors` line, a goal that is `invalid` or
   `undefined`. A "Done when" line whose ticket was dropped is not met: name that line, only the owner can
   change it. An open `external:` line never holds an epic open; name it. When the goal is `undefined` and no ticket
   is open, tell the owner: "all tickets are done; close it with `tickets close-epic <key>` or add a Done when list".
5. Confirm the operation (`record.md` step 2) and return, `none` for an empty list:

```
EPIC-UPDATE: none | updated | closed | partial — <cause>
EPIC: [<KEY>-<n>] <name> · <url>
FILED: [<KEY>-<n>] <title> · <url> — in <epic> | waits for a decision
FAILED-TO-FILE: <title> — <reason>
GOAL: met | open: <lines> | undefined | invalid: <errors>; external open: <lines>
FOLLOWUP_RATE: <rate>/<threshold> over <window>
GENERATION: <deepest follow-up>
```

`EPIC-UPDATE: none` means the ticket is in no epic. A failure is recorded as `partial:epic-update` with its cause.
