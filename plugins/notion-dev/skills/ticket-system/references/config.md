# ticket-system — configuration

Read before the first Notion call of any kind: the one resolution call, how to read its output,
and the property rules the call cannot apply. Referenced from `../SKILL.md`; the write-only
property rules are `config-write.md`, routed with the write operations.

## Resolution — one call

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/notion_config.py" resolve --project "$REPO_ROOT" --schema <file>
```

(`python3` = `knowledge.python`; `--schema`: the live schema, saved outside the tree.) It reads
`ticketSystem` from the primary checkout's config and prints every configured property name
with its default applied, `statusMap` and `typeMap` with missing keys filled, `resolvedSet`,
`staticProperties`, `defaultAssignee` and, from the schema, the live `title` property plus per
key `state` (`present`/`absent`/`wrong-type`), `type`, `usable` and the `signature` an unusable
one records. Use these values; never re-derive a default, a map entry or a property's usability
by hand. `usable: null` on the parent relation means its target is not comparable: check it.
Recording stays with the operation that observes it (below, and each operation's reference).

## Configuration

Config (from `.claude/notion-dev.config.json` → `ticketSystem`):
- `databaseId` — the Notion database
- `dataSourceId` — optional, preferred for queries when set
- `defaultAssignee` — a Notion user id, email, or display name, resolved via `resolveAssignee` at create time. Empty string or absent → `/notion-dev:create-task` prompts interactively. `/notion-dev:init` writes it explicitly (including `""`).
- `staticProperties` — extra properties set on every new ticket (e.g. `{ "Project": "BTC-Gateway" }`). Set once at creation; never modified by `updateTicket` or `upsertSection`. On a fetch they are the "Project scoping guardrail" in `../SKILL.md`.
- `parentTaskProperty` — the self-referential Relation linking a ticket to its Epic container page. **The only relation property this plugin configures**; it expresses containment and nothing else (blocking order is a `## Blocked by` body section, never a relation). Unusable — absent, or present but **not a self-referential Relation** — degrades identically: `fetchTicket` returns `""`, containment falls back to Epic-select tagging, and no operation ever writes to or filters on it. The operation that observes it records the call's `signature` (`missing-property:` or `wrong-type:parentTaskProperty`, per `notion-dev:issue-log`).
- `epicMarkerProperty` — the Checkbox that is the **sole** signal identifying a page as an Epic container; an `epicProperty` Select value is display metadata, not identity. Unusable (absent, or not a Checkbox) → epics cannot be identified at all: `findEpics` returns `null`, every guard treats the page as not an epic rather than guess from shape, and **no operation queries the property**. The full contract, including which operation records which signature, is the "Marker usability rule" under "Epic containers" in `create-ops.md`.
- PR, Assignee, Epic, Phase, Step and Creation Date are absence-tolerant: an unusable one skips its write with the warning and signature its entry below, or `config-write.md`, names — never an abort.

The plugin actively **writes** only `inProgress` (set by `/notion-dev:ticket` at worktree creation, on the ticket and — through `startEpic` — on its epic; `epic-update` also calls `startEpic` at recording time to repair an open epic) and `implemented` (set by `/notion-dev:finalize` post-merge). `done` and `cancelled` are **read-only**: they exist so the epic-close check knows which of the DB's Status options mean resolved. No plugin command ever transitions a ticket into them — that is deliberately out of scope, and release/deployment semantics belong to the host project.

### Resolved set

The **resolved set** is the call's `resolvedSet` (the live option names of `statusMap.implemented`, `.done` and `.cancelled`). A ticket counts as resolved when its status matches any member, case-insensitively. Used wherever a ticket's or epic's resolution is decided — the epic-close check in the record routine, ticking the checkboxes in an epic's `## Tasks` section, and `startEpic`'s refusal to reopen a resolved epic.

A member whose option does not exist on the live DB simply never matches — a status the plugin has not been told about is not resolved, so the epic does not auto-close. Wrong in the safe direction.

## Property type handling

The adapter normalizes these shape differences between the canonical schema and real databases:

- **Title** — every Notion database has exactly one `title`-typed property; the call's `title` names it (`Name`, `Title`, `Task name`, …). Callers pass the title as a plain string; the adapter writes it to that property. Never hardcode a property name for the title. The value written is the caller's bare title with the ID prefix prepended, and the value read is stripped of it — see "Title prefix" in create-ops.md.
- **ID** — read/write as `number` or `unique_id` depending on the live type. `unique_id` is read-only to the MCP; creation does not set it (Notion auto-assigns). Queries filter by numeric id regardless of type.
- **Type** — read: `multi_select` → the first value; `select` → the value. Write: `multi_select` → a single-item list; `select` → the scalar. Empty values round-trip as `null`.
- **Assignee** (People) — write a single-item list of `{ id }` user references. Unusable → skip the write and log **one** warning per run (`"assigneeProperty '<name>' not found or not a People property on DB; skipping assignee write"`), never abort; record the call's `signature`. `assignee` is caller-supplied creation state, not a `staticProperty`: `updateTicket` and `upsertSection` never touch it.
- **Parent task** (Relation, self-referential) — write a **single-element** list of page IDs; a ticket has exactly one parent, and Notion relation writes replace rather than append, so no read-merge is needed. Reject a self-reference (`id == epicId`) with a clear error. Unusable → skip the write, log **one** warning per run (`"parentTaskProperty '<name>' not found on DB; skipping parent write"`), never abort, return `""` from `fetchTicket`, never filter on it; record the call's `signature`.
- **Is Epic** (Checkbox) — written as a boolean only by `createEpic`, only `true`, and only when usable; no path ever writes `false` over an existing epic. `fetchTicket` step 4a owns reading it and recording an unusable one.

## Notion page heading parsing

When reading or updating a page, match headings by base text **ignoring trailing Notion attributes** like `{color="red"}`. Always fetch the current page state before mutating — don't rely on cached structure.
