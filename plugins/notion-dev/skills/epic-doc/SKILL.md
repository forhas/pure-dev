---
name: epic-doc
description: Use when a ticket that belongs to an epic starts (read the epic's markdown brief from origin/<base> as context), when a ticket resolves (rewrite that brief and commit it to the base branch), and `note`, which runs only inside /notion-dev:new-info (any path) — never edit a brief directly for a conversation fact. The single owner of the epic brief — see "The file" below for its path.
---

# epic-doc — operation router

One brief per epic at `<knowledge.dir>/epic/<KEY>-<n>-<slug>.md`; lookup by key, never slug.
Read/write branch: `git.prTargetBranch` or `git.baseBranch`, from the primary config.
Background only. GitHub holds the plan: the epic's issue has its goal, its tickets and their order,
and `tickets next <epic>` says which ticket is next. The brief holds the knowledge.
Operations are best-effort. Report failures.

Load ONLY the requested operation under `${CLAUDE_PLUGIN_ROOT}/skills/epic-doc/references/`:

| Operation | Reference |
|---|---|
| parse (already-retrieved root) | `parse.md` |
| read | `read.md` |
| record / record --bootstrap | `record.md` |
| note / note --apply | `note.md` |

Writers additionally load `format.md`, `write-path.md`, `output.md`; bootstrap loads
`bootstrap.md` only when missing.
`note --apply` also reads record's preconditions. Readers do not load any writer manual.
Use configured `knowledge.python` (`python` on native Windows Git Bash; `python3` on WSL
unless configured otherwise). Reuse unchanged read-only config/instructions in this invocation.
