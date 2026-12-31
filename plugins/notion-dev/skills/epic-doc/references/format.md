## The file

**Path:** `<knowledge.dir>/epic/<KEY>-<n>-<slug>.md`. `knowledge.dir` comes from `.claude/notion-dev.config.json` (default `knowledge`). `<KEY>-<n>` is the epic's ticket key; `<slug>` is the epic title kebab-cased exactly as the ticket claim slugs a branch (lowercase, non-alphanumerics → `-`, collapse repeats, trim, 40 characters). The H1 carries the exact epic title. **Lookup is always `<KEY>-<n>-*.md`, never by slug**, so a changed title cannot orphan the file.

**Branch.** The brief lives on the branch pull requests merge into — `git.prTargetBranch`, falling back to `git.baseBranch` — called `<epicBranch>` below. `read` and `record` use that one branch for every read and every commit; a brief read from one branch and written to another is stale on the next run, and `/notion-dev:work` would bootstrap a second, divergent copy.

**Template.** Frontmatter (the epic root concept, OKF v0.2) plus four mandatory sections, always in this order, and one optional `## Release obligations` section at the end:

```
---
type: Epic
title: "[STO-60] Wallet Indexing"
description: "<why the epic exists, in one line>"
status: stable
epic: STO-60
generated: { by: notion-dev:epic-doc, at: 2026-09-13T00:00:00Z }
sources:
  - { id: epic, resource: "<notion url>", title: "[STO-60] Wallet Indexing" }
---
# [STO-60] Wallet Indexing
Seeded from docs/STO-67-release-plan.md (last at a1b2c3d) · 2026-09-13

## Why
<2-4 sentences: the motivation — from the epic's issue or the seed>

## Where we stand
<3-6 sentences: what has landed, what changed the picture recently>

## Open threads
- **Waiting on requester logs** for v1.4.2 deployed 2026-07-20 — blocks STO-22, STO-23.
  Unblocked by: logs attached to STO-22.
- **Caveat** — the cache TTL chosen in STO-67 assumes ≤10k wallets; revisit in STO-71.

## Decisions & constraints
- <epic-level facts a ticket needs: versions, environments, agreed approaches, rejected
  approaches with why>

## Release obligations
- [STO-67] new status value in the public schema — sign-off: yes — gate: none — released: no
- commitment: retry fix for the requesting team — for: v1.5 — ticket: [STO-70] — released: no
```

**Every dynamic frontmatter value is written as a double-quoted YAML string with `"` and `\` escaped — a JSON string literal**: the title, the description, the epic's URL, and the source title. A title carrying a quote, or a description that begins `Target: deploy`, would otherwise break the block and fail every later `check`; `migrate` serializes the same four values the same way.

**The title is quoted.** Left unquoted, `[STO-60] Wallet Indexing` opens a YAML flow sequence
and then trails a scalar, so the document has no parseable frontmatter at all and `check` reports
every required property missing — which makes the next `capture` write nothing. The quoted form
above is the only one to write, and `sources[].title` is quoted for the same reason.

**The brief carries an `index.md` bullet.** It is the bundle's root concept and it is
`status: stable`, so `scripts/knowledge.py check` requires one bullet in `<knowledge.dir>/index.md`
resolving to it — and a failing `check` makes `notion-dev:knowledge` `capture` write nothing on
every later merge. So every operation here that writes the brief — `record`, `record --bootstrap`
and `note --apply` — first ensures that bullet exists: when no bullet in `index.md` resolves to
`<brief path>`, add `- [<epic title>](epic/<KEY>-<n>-<slug>.md) — <the description>` under
the `# epic/` section, creating that section at the top of the file when it is absent. Nothing
else in `index.md` is touched, and `<knowledge.dir>/index.md` joins the commit's pathspec so the
bullet lands in the same commit as the brief. When the bullet is already there, this writes
nothing.

The `Seeded from` line exists only on a brief distilled from a pre-existing hand-written plan (see "Bootstrap" below). A bullet under `## Decisions & constraints` or `## Open threads` may link a concept plus one clause instead of stating the fact in prose (`- [Offline deploy](../decision/offline-deploy.md) — binds STO-70.`); `record` and `note` write the link form whenever a concept for the fact exists, and the prose form otherwise.

**No goal, no order, no status.** The epic's issue holds them: its `## Goal` with the `Done when:`
list, its tickets in their order, and what each one waits for. `knowledge.py epic-goal --epic <KEY>-<n>`
reads the list. It names tickets of the epic with their required state (`- [STO-70] resolved`, or
`verdict recorded` for a build-or-drop decision) and conditions outside it
(`- external: the requester confirms the fix — open`). A ticket item is met once the ticket is merged,
delivered or done; a dropped ticket, an unknown one and a line that does not parse are never met.
Only the ticket items gate closure: a merge is not a deployment, so an `external:` line never holds
the epic open, and `epic-goal` lists the open ones as `external_open`. Without a list, or
with one naming no ticket, the goal is `undefined` and only the owner closes the epic. Never invent a
list from the current child count.

**`## Release obligations` is one ledger** (`references/boundaries.md`): `released` means the
change reached its consumers — a versioned release, a deployment or an activation, whichever the
project ships by. Every merged-but-undelivered obligation as `- [<KEY>-<n>] <obligation> — sign-off: yes|no — gate: <gate|none> —
released: yes|no`, and every deliverable promised to someone as `- commitment: <deliverable> —
for: <whom, or which release or deployment> — ticket: [<KEY>-<n>] — released: yes|no`. Sign-off is requested once per
release from this list. A released item is removed at the next `record`.

**Rules of content.**

- **A `- **Re-scope pending** — <what changed>, <date>. Unblocked by: task-breakdown re-scope.` thread** marks a spec or decision change the open children were not re-checked against; `epic-goal` recommends a re-scope pass while it exists, and only that pass removes it.
- **Every `## Open threads` bullet names what it blocks or which ticket it informs**, and — for a wait on someone else — what would clear it (`Unblocked by:`). A bullet that names neither is not a thread and is not written.
- **No ticket history, no status table.** GitHub is the ledger. The brief holds only what the tickets cannot say: why, where we stand and what is waiting on whom.
- **A thread stops no ticket.** Selection reads GitHub only. A wait that must keep a ticket from
  being started is also put on the ticket, with `tickets hold <KEY>-<n> --reason "<the wait>"`, and
  taken off with `tickets resume <KEY>-<n>` when it is over. Name the command in the report.
- **Budget:** both `convergence.briefBudget` lines (default 150) and `briefRetrieveShare` of
  `knowledge.retrieveBudget` (estimated from UTF-8 bytes, not a tokenizer guarantee). Over either,
  `record` prunes settled decisions into linked concepts. It never prunes unresolved threads,
  `Re-scope pending` or undelivered obligations; if protected content alone
  exceeds budget, report it rather than truncate. `epic-goal` reports `brief.over_budget`.
- **Human edits are first-class.** A person may edit the file (for example, "logs arrived — STO-22 unblocked") and commit it. `record` applies a diff evidenced by its inputs and preserves every line it has no evidence to change.
