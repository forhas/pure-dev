# Parse an already-retrieved brief

No provider fetch, Git call, writer instructions or sibling-body reads. The caller supplies
the root document (first fenced markdown document in an iwe result, frontmatter stripped)
and the live child list, if already read at this selection boundary.

Return EPIC_CONTEXT unchanged, CHILDREN, BOOTSTRAP and SEED. Preserve all constraints,
historical decisions and release obligations in the root; do not summarize them away.
Requirements still come from the selected full ticket, never this background. The next ticket
comes from `tickets next <epic>`, and closure from `knowledge.py epic-goal`: a goal, an order or a
status that an old brief still carries counts for nothing. Missing or failed reads remain
unavailable, never an empty or completed epic.
