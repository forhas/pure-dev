---
name: ticket-system
description: Use when a notion-dev command needs to read or write a ticket in the configured Notion ticket database. Implements the logical ticket operations (fetchTicket, createTicket, updateStatus, …) over the Notion MCP, driven by .claude/notion-dev.config.json.
---

# ticket-system

Provides the ticket operations for the notion-dev commands over the configured Notion database. Commands invoke this skill by naming an operation; this file defines the operation contract and how each operation is fulfilled with the Notion MCP (`mcp__notion__*` tools).

Resolve the configuration with `notion_config.py resolve` (`references/config.md`): it reads the **primary checkout's** `.claude/notion-dev.config.json` from any worktree — callers often invoke this skill from inside a ticket worktree, which may not contain the config file — and exits 2 when the file or `ticketSystem.databaseId` is missing; then fail clearly and tell the user to run `/notion-dev:init`.

## Operation routing

Load `references/config.md` once before the first call. Cache resolved read-only config/schema
by primary-config hash and provider schema identity within this invocation only; revalidate
on drift/error. Live page identity, status, ownership and pre-write content are NEVER cached.
Before an operation, read every reference its row names and nothing else, never the whole
operations catalog. Additional return shape details for uncommon callers live in
`references/operations.md` (on demand).

| Operation | Reference |
|---|---|
| fetchTicket | `references/fetch-ticket.md` |
| findEpics | `references/find-epics.md` |
| getEpicContext | `references/epic-context.md` |
| listEpicChildren | `references/list-children.md` |
| updateStatus / startEpic / setPullRequest / postComment | `references/write-ops.md`, `references/config-write.md` |
| updateTicket / upsertSection / appendToSection / refreshAcceptanceCriteria | `references/write-ops.md`, `references/config-write.md`, `references/styling.md` |
| createTicket / createEpic / resolveAssignee / setDependencies / setParent / getSelectOptions / addSelectOption | `references/create-ops.md`, `references/config-write.md`, `references/styling.md` |
| refreshEpicTasks | `references/refresh-tasks.md`, `references/list-children.md`, `references/write-ops.md`, `references/config-write.md`, `references/styling.md` |

When an operation queries a data source, read `references/query.md` before its first query;
a direct page fetch does not need it. The write rows name the write-only property rules and,
where page content is rendered, the styling conventions; a fetch or query needs neither.
The complete source comes from fetchTicket, never a status query.
For schema-5 post-merge ticket-status/resolution with a frozen record plan, use
`workflow.py record-capture` and `record-build` after the live schema/scope checks. The builder
owns exact status/AC/resolution rendering; do not recreate its payload in prose or Python.
Unsupported structures and unknown-coverage recovery retain the write-ops adapter and journal.
For shared title-prefix/marker rules, read only the `Title prefix` and `Marker usability rule`
sections in `references/create-ops.md` when needed; do not load its unrelated creation procedures.

## ID normalization

Callers may pass an `id` as a **logical key** — `STO-285`, `STO285`, or `285`. Normalize by stripping the configured `project.key` prefix and any separator, then parsing the remainder as an integer, then resolving it through the `idProperty` lookup. A **Notion page id or page URL** is also accepted, resolving the page directly.

**The value read back off the page needs the same normalization**, and this is not symmetry for
its own sake. A `unique_id` column carries its own prefix, and the two MCP access paths disagree
about whether they apply it: `notion-fetch` returns the property as the *prefixed string*
(`"userDefined:ID": "PDS-1"`), while `notion-query-data-sources` returns the bare integer (`1`) —
verified against a live database. So `fetchTicket` normalizes whatever it read — strip a leading
`<live unique_id prefix>` or `<KEY>` and any separator, then parse the remainder as an integer —
before putting it in `metadata` as the `idProperty` value. Every caller that says "the numeric
`<id>`" (the ticket claim derives branch, worktree and file names from it) depends
on that value already being numeric; taken unnormalized it yields `ticket/PDS-PDS-1-<slug>`.

A `number` ID column is unaffected — it has no prefix to strip — and the normalization is a
no-op there.

## Project scoping guardrail

When `staticProperties` is configured, those same properties act as a **fetch-side scope check**: a DB shared across projects will have tickets from other projects, and every per-ID operation starts from `fetchTicket`. After resolving a page, compare each `[name, expected]` in `staticProperties` against the fetched page's value for that property:

- **Match** (or property absent from the live DB) → proceed silently.
- **Mismatch** → abort with: *"`<PREFIX>-<id>` has `<prop>`=`<actual>`; this project is pinned to `<prop>`=`<expected>`. Refusing to operate on a ticket from a different project."* When it aborts, record `abort:project-scope` per `notion-dev:issue-log`.

This is a hard abort — crossing project boundaries is always a user error in a multi-project DB setup. The guardrail applies to `fetchTicket` (and therefore to every operation that reaches a page through it: `updateTicket`, `updateStatus`, `setPullRequest`, `upsertSection`, `postComment`). `createTicket` is unaffected — it sets the pinned values, it doesn't verify them.

When `staticProperties` is empty or absent, the check is skipped — single-project DBs behave as before.

## MCP unavailability

There is no useful CLI fallback for Notion. If the MCP is unreachable, fail with: *"Notion MCP is unavailable. Re-check `.mcp.json`, confirm the `notion` server is listed, and retry."* When it fails, record `mcp-unavailable:notion` per `notion-dev:issue-log`.
