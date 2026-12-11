# ticket-system — refreshEpicTasks

The epic `## Tasks` refresh, on its own so the record routine does not load the creation
manual. Use the shared guards in `../SKILL.md` and `config.md`; its row also names
`list-children.md` (step 3) and the write manuals `upsertSection` renders through (step 6).

## refreshEpicTasks(epicId)

Re-renders an epic's `## Tasks` section from its live children. **The single owner of that section's format** — callers never render it themselves, so `/notion-dev:create-task` and the epic-update flow cannot drift apart.

1. **If the epic page has no `## Tasks` section, or two, warn once and return without writing.** Step 6 renders through `upsertSection`, which *creates* a section that is absent — correct for an epic this plugin created, wrong for one it was merely pointed at. Measured in a client: an epic organised its children under a hand-authored, curated heading, and creating `## Tasks` beside it would have appended a second ~50-item list that disagrees with the curated one from the first subsequent status change, with nothing on the page saying which governs — the precise opposite of the coherent-document purpose this section exists for. `refreshAcceptanceCriteria` already declines for the same reason (its step 1: *"inventing the section here would fabricate a definition of done"*), so the asymmetry between the two was the defect, not the rule. Creating the section belongs to `/notion-dev:create-task`, which is authoring the epic; never to a refresh.
2. If `parentTaskProperty` is **unusable** on the live DB — absent, **or present but not a self-referential Relation** — warn once and return without re-rendering. Both states degrade identically (see this property under "Property type handling"): with no usable containment relation there is no way to enumerate the epic's children, so any `## Tasks` section this rendered would be empty-by-accident rather than empty-in-fact — worse than leaving the existing one untouched. Record `missing-property:parentTaskProperty` when the property is **absent**, or `wrong-type:parentTaskProperty` when it is present but not a self-referential Relation, per `notion-dev:issue-log`. **Record here, do not defer to `listEpicChildren`**: this step returns before step 3 runs, so `listEpicChildren` never observes the condition on this path and could not record it. (The two are not a double-log risk in any case — both signatures are capped once/run.) This step exists only to return early, before step 4 renders an accidentally-empty section over a good one.
3. `listEpicChildren(epicId)` — applies the same usability check for callers that reach it directly; unreachable-as-unusable from here, since step 2 has already returned in that case.
4. Render one Notion to-do block per child, ordered by id:

```
- [x] [STO-67] Fix stale index — Implemented
- [ ] [STO-68] Add cache metrics — In Progress
- [ ] [STO-69] Backfill historic wallets — Backlog
```

   The box is ticked when the child's `status` is in the **resolved set**. Each line is `[{key}] {title} — {status}` from the `listEpicChildren` entry. **When updating an existing line rather than re-rendering the section, match the backslash-escaped bracket form too** — a read-back line arrives as `- [ ] \[<KEY>-<n>\] <title> — <status>`, and an `old_str` written against the unescaped form fails with `validation_error: No matches found`. The canonical rule is "Title prefix" in create-ops.md.
5. Prepend this note as the section's first paragraph: *"Snapshot as of the last resolution — see the Parent task column for live status."*
6. `upsertSection(epicId, "Tasks", <rendered blocks>)`.

Safe to call repeatedly. `upsertSection` replaces only up to the next top-level heading, so a `## Resolution Log` below it is never touched.
