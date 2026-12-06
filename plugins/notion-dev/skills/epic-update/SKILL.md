---
name: epic-update
description: Record a merged ticket on its epic; load follow-up creation/recovery only when needed.
---

# epic-update

Inputs: ticket id, REPO_ROOT, REVIEW_REPORT, optional FILING_DECISIONS and LOCK_HELD.
Reuse retained ticket identity and report paths, then read live pages before writes.
Use configured status mappings and the ticket-system operation references.

## Route

For fully specified approved FILED items on a lean run, or recovery with their existing approved
JSON packets and child journal, read only
`references/approved-followup.md`; execute it after step 2 below, then continue steps 3–5.
Read `references/with-followups.md` and follow it when findings are incomplete, review/filing
history is missing or unknown without those retained packets, a prior resolution has legacy follow-ups to reconcile,
or this is a legacy workflow. Do not load create-task/interview instructions otherwise.
A missing report is not an empty FILED list and cannot authorize epic closure.

## Resolution-only path

1. Fetch the ticket's live parent relation. Empty and usable means EPIC-UPDATE: none.
   When the parent property is missing or wrong-typed, report it via issue-log, never as a
   known absent epic. Validate the candidate epic: empty parent AND true epic-marker checkbox.
   Invalid parent: write nothing, return the cause. Do not mutate an arbitrary parent ticket.
2. Fetch the epic body and parse any matching Resolution Log entry for this ticket and PR.
   Unknown/failed approved packets use approved-followup's journal reconciliation; missing
   packets or legacy follow-up state use the recovery reference above. Never reinterpret an
   approved JSON packet as a legacy indexed Markdown packet or derive a new finding identity.
   An already-complete matching entry skips only the append: still refresh live children and
   reconsider closure below, then report already-recorded with its known outcomes.
3. List live epic children with ticket-system `listEpicChildren`; re-render the Tasks section
   through ticket-system `refreshEpicTasks`, which owns its format — never render it here. It
   updates only that section, preserving other content and concurrent edits.
   No child-list query error may be treated as an empty, completed epic.
4. **The goal decides closure, not the child count.** Run (configured `knowledge.python`)
   `knowledge.py epic-goal --brief <brief from origin/<epicBranch>> --state <live-state.json>
   --log <epic body with this entry's lines> --window <convergence.rateWindow> --threshold
   <convergence.rateThreshold> --budget <convergence.briefBudget> --retrieve-budget
   <knowledge.retrieveBudget> --retrieve-share <convergence.briefRetrieveShare>` (omit a flag whose key
   is unset) over the live child list from step 3. **Before evaluating closure**, apply any
   spec/decision change from THIS resolution to an in-memory brief with `Re-scope pending`;
   epic-doc record persists that same thread in its existing commit. A
   `recommendation: rescope` vetoes closure and re-home, even with `goal: met` or all children
   resolved; carry the pending decision, never clear it in ordinary recording. Otherwise
   `goal: met` means **goal-complete**. Only ticket items gate it: an open `external:` line
   (a sign-off, a release, outside evidence) is listed in `external_open`, recorded, and never
   holds the epic open. With an empty `rehome` list, close exactly as the fallback does, in
   either mode. With children to re-home, interactive runs propose closing the epic and
   the single re-home batch below; non-interactive runs do not close — they record `goal met`
   in the resolution entry, and `## Next` renders the goal-met form so next-task stops
   recommending this epic's children. `open`/`invalid` leave the epic open (report an
   `invalid` list as an open thread to repair). `undefined` (no `Done when:` list, or one
   naming no ticket) keeps the
   fallback: close only when every child is in the configured resolved set. In every case the
   complete known review has no unfiled wanted follow-ups and existing log/history has no
   unknown or failed filing obligations. A merge is not a deployment: use the plugin's
   implemented mapping, never a release status. Otherwise do not close; state why, and run
   ticket-system `startEpic(<ticket id>)` so an epic left in Backlog by an earlier start is repaired.
   **Re-home on close:** apply the same label/meta routing as filing to each `rehome` child,
   reusing its verified packet/classification. Unknown labels need an explicit destination
   decision, not a blanket backlog default. A route back to this epic prevents closure until
   the user revises the goal or authorizes a suitable gating destination. Present one batch
   with reasons, only after the user confirms apply it. Never delete, merge or drop a ticket
   without that confirmation.
5. Once those operations are checked, append one dated resolution entry through ticket-system
   `appendToSection` (`Resolution Log`). Include ticket,
   PR, absorbed/dropped/blocked outcomes, child counts and
   next blocker or epic complete. Use the established `### [<key>] resolved — <UTC>` shape;
   preserve old entries. Omit empty follow-up lines (never serialize `none` as a follow-up item);
   retain the established **Follow-ups dropped**, **Epic status** and **Next** field names.
   When the approved path filed/deduped items, also include **Follow-ups filed** (goal-blocking
   children) and **Follow-ups filed outside the goal** (`blocks_goal: no`, with destination)
   with actual URLs; epic-goal's follow-up rate counts only the first. With a `Done when:` list
   add **Goal** — `met`, `open: <unsatisfied ticket items>`, or `undefined` (a list naming no
   ticket), then `; external open: <external_open>` when that list is non-empty.
   If that path failed or its outcome is unknown, retain the packet identity and failure explicitly;
   never write a complete resolution or close the epic while a wanted filing is unresolved.
   Journal each provider mutation under the caller's operation when
   RUNTIME_STATE is supplied; a lost response needs readback, not a repeated append.

Return EPIC-UPDATE, EPIC, FILED, ALREADY-FILED, DROPPED, FAILED-TO-FILE, CHILDREN and NEXT as the
existing epic-doc/report consumers expect, plus GOAL (`met|open|undefined|invalid`),
FOLLOWUP_RATE (rate/window/threshold, `rescope` when above it) and GENERATION (maximum
follow-up depth) from epic-goal. Empty buckets say none; unknown is never none.
Failures are best-effort but explicit: record partial:epic-update and return the actual cause.
The caller decides completion from verified outcomes, not from this skill returning.
