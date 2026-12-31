## `read(<epic-id>, <current-ticket-id>?, KNOWLEDGE_CONTEXT?)` → `EPIC_CONTEXT` or `null`

Read-only. Runs before any worktree exists, so it **writes nothing** — not the brief, not a bootstrap, nothing in the primary checkout. `read` is now a thin parse over a `retrieve` result: the fetch itself lives in `notion-dev:knowledge`, and `read` never runs `iwe` or `git` on its own.

1. `KNOWLEDGE_CONTEXT` supplied by the caller → use it, **no fetch of any kind — not GitHub, not git.** Otherwise invoke the `notion-dev:knowledge` skill, operation `retrieve(<epic-id>, <ticket-title>?, <current-ticket-id>)` once — the id goes in the **third** argument; the id goes only there, never where the title belongs — it checks itself that this is an epic; not an epic → return `null` — and take its result as `KNOWLEDGE_CONTEXT`.
2. Return `EPIC_CONTEXT` — the root document (`KNOWLEDGE_CONTEXT`'s first fenced document, frontmatter stripped) — plus the fields `parse.md` names: `CHILDREN` (the list read inside `retrieve`; when `<current-ticket-id>` is given, that ticket is marked `(this ticket)`), `BOOTSTRAP` and `SEED`. `BOOTSTRAP: true` (with `SEED: <path>` or `SEED: notion`) means the brief does not exist yet — `retrieve` bootstrapped it **in memory**; the file is created later by the first `record` — a resolution's, or `/notion-dev:work`'s `record --bootstrap`.

Callers treat `EPIC_CONTEXT` as **background, not requirements** — the ticket body remains the single source of truth for what to build, whatever this context says.
