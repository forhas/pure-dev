---
description: Select the next unblocked ticket from an epic and run the lean ticket workflow.
argument-hint: "<epic-id> [--phase build] [--non-interactive] [| guidance]"
disable-model-invocation: true
---

# /notion-dev:next-task

Resolves exactly one ticket. `--depth` given → stop before any write: "`--depth` was removed
in 1.0.0; use `/notion-dev:run-epic <epic>`".
`--flow` given → stop before any write:
"removed in notion-dev 2.0.0; finish this run with notion-dev 1.x".
Pass `--phase build`, `--non-interactive` and guidance to ticket.

Use the primary checkout's config and configured `knowledge.python` (`python3` in examples).
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/migrate.py" check --root <main>` fails → stop with its line.
Probe GitHub access and required local tools as in `references/lean-intake.md`; cache successful
read-only probes for this invocation, not across plugin reloads.
Confirm the epic via ticket-system: empty parent relation AND
the configured epic-marker checkbox true. A non-epic argument is a stop.

## Select

1. Fetch origin and locate `<knowledge.dir>/epic/<KEY>-<n>-*.md` on `origin/<epicBranch>`. No brief yet →
   epic-doc `record --bootstrap <epic-id>`, which takes the primary lock itself. A failed fetch is not
   a missing brief. Run `knowledge.py epic-goal` as `references/scope.md` §Selection says: its
   `recommendation` binds this selection. Resuming owned unfinished work still comes first.
2. Ask GitHub which ticket is next (exit 2 → stop with its line):
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tickets.py" next <epic> --json
   ```
   `next.key` is the ticket: in the epic's order, the first that is accepted, waits for nothing and is
   not in progress elsewhere; one that is in progress here is resumed. Show every `next.skipped` line
   (`key`, `why`). Never pick a skipped ticket, never accept one and never use `--take-over` on your own:
   those are the owner's decisions.
3. `next.key` is empty → select nothing and give `next.reason` with the skipped lines. An epic that is
   closed is `epic-complete`; any other reason is `none-selected`. Do not invent a ticket.

## Delegate

For the chosen ticket invoke knowledge `retrieve(<epic-id>, <ticket-title>, <ticket-key>)` once.
Pass the brief's revision for reuse; do not repeat the epic fetch.
Invoke `/notion-dev:ticket <key> [flags] | selected: <reason>` via Skill.
Pass the saved ticket/context references, not copied histories. Ticket rechecks live ownership
and requirement freshness before writes.

Report `OUTCOME: resolved` only from the ticket's own `OUTCOME: resolved`; never for pending workers,
a launch acknowledgement, an unmerged PR, failed recording, or an incomplete closeout.
On `claimed-elsewhere` select once more, then delegate that ticket.
A stop/failure ends this run; never pick another ticket over unfinished owned work. A
runtime-authorized wait/yield is unfinished work, not an end.

Report ticket/PR, runtime path, skipped ownership/dependency reasons, and the ticket's
`OUTCOME:` line, `NEW-INFO:` and CLOSEOUT blocks verbatim, every line, not its long report. Last step of
every outcome (resolved, stopped, none selected, epic complete): write the `references/result.md` result with
`workflow.py result-write --project . --from -` (JSON on stdin), copying every field of the ticket run's result except `command`.
