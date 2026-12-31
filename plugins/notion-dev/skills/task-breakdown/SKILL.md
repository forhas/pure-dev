---
name: task-breakdown
description: Decide whether work is one ticket or an epic with several, and propose what to merge, move or drop in an epic that does not converge. Used by /notion-dev:new and /notion-dev:work; it changes nothing itself.
---

# task-breakdown

Pure analysis: the caller shows the result to the owner and makes every change.

## One ticket or an epic

**One ticket is the default.** An epic needs a reason:

- three or more results that could be merged and used on their own, or
- two or more where one cannot start before the other is there, or
- parts that need their own review or release.

Not a reason: several bullets, several files, the same feature seen from different sides (API, screen, config), or
tests, docs and config that belong to a change. A change that is only large to review stays one ticket with
stacked pull requests. Fewer, richer tickets beat many shallow ones.

For an epic:

- **Name**: an initiative or incident somebody recognizes months later ("Receipts at the till"), no date, no key.
- **Goal** and its "Done when" list: name the tickets without which the goal is not reached.
- **Order**: the order in which you would do them; it becomes their order in the epic.
- **Waits for**: only when a ticket cannot start before another is merged, never for a preference.
- **Each text stands alone**: its own slice of the requirements and criteria, and every constraint it must obey.
  Link shared background by source and section; do not copy the full context into every ticket. A link never
  replaces a requirement or a criterion.
- An open question goes to the ticket it affects; when it affects several, to the first of them.

Example: "Add Litecoin" becomes the config schema, the connector (waits for the schema), the failover (waits for the
connector) and an end-to-end test (waits for the failover). "Test login, refresh and logout" is one ticket.

## Re-scope mode — an epic that is not converging

Invoked by `/notion-dev:work` when `knowledge.py epic-goal` recommends `rescope` (its
FOLLOWUP_RATE exceeded `convergence.rateThreshold`, or the brief has a `Re-scope pending` thread
after a spec or decision change), and for a same-surface bundle offer.
Input: the `## Goal` of the epic's issue (with any `Done when:` list) and the open children — titles,
texts, what each was found in, and each child's follow-up GENERATION. Still pure analysis:
the caller performs every change, and only after the user confirms each one.

Output one proposal per open child, each with a one-line reason:

```
{
  kind: "rescope",
  groups: [ { surface: "<shared files or contract item>", keys: ["<KEY>-<n>", …] } ],
  proposals: [
    { key: "<KEY>-<n>", action: "keep" | "merge-into" | "rehome" | "drop", into?: "<KEY>-<n>",
      blocks_goal: "yes" | "no", reason: "…" }
  ],
  done_when?: [ "- [<KEY>-<n>] resolved", … ]   // only when the epic has none and its text states the outcome
}
```

Rules: group children by shared surface first (a follow-up's `## Surface` section names it);
a current, unambiguous fold/land-with declaration proposes `merge-into` that target;
`land before` instead declares a prerequisite. Contradictory or stale text requires judgment,
not automatic merging. Approved merges consolidate all requirements/constraints/criteria into
the target before its new authoritative capture; declaration text is not approval;
`merge-into` folds same-surface work (a sibling defect, a reworded message, a stale comment) into
one ticket so it is one run and one PR; `rehome` moves non-goal work to its computed destination
(`references/scope.md`: `convergence.destinations`, meta-work, `nonGoalDestination`); `drop` is only for a
path with no current consumer or a premise already disproved, with the re-open trigger. A
generation-2+ child whose premise is unverified is proposed for re-verification, never kept
as-is. Prefer fewer, larger tickets that the goal needs over preserving the child count. Record the
dependency order you establish (`tickets block`, `tickets order`) on every surviving child, and remove
the brief's `Re-scope pending` thread only after every open child was re-checked.
