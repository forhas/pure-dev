# Project card: `cs` joins pure-dev, Carlos retired — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A project card in the `cs` window for notion-dev repos, computed fresh at look time. Carlos is replaced by the card plus `/notion-dev:status`, and `cs` ships from pure-dev as a second plugin.

**Architecture:** notion-dev's `card.py` prints card JSON v1. `cs` finds it through `.claude/notion-dev/card-provider.json` and draws it. A PostToolUse hook keeps an on-disk ticket list. Per-project `sources[]` cover mail and Slack.

**Tech Stack:** Python standard library (cs ≥ 3.10, notion-dev's existing floor), bash hooks, `scripts/lib/assert.sh` harnesses, unittest.

**Spec:** `docs/superpowers/specs/2026-12-27-project-card-design.md`

## Global Constraints
- Must work unchanged from WSL 2 Ubuntu and from Windows Git Bash. No GNU-only flags, LF output, UTF-8 child decoding.
- notion-dev's Python always runs through `knowledge.python`. Card sources run as `bash -c` (Git for Windows `bash.exe` on Windows).
- Standard library only. Every harness assertion comes from `scripts/lib/assert.sh`, and each new check is mutation-proven.
- One PR. notion-dev goes to 4.0.0 and cs to 1.0.0 (each `plugin.json`). CHANGELOG entries for both.
- No Slack token in the repo, config, transcript or chat. The card never blocks or slows `cs` (20 s provider cap, 15 s per source).

## Review Focus
- The provider file points at a plugin root removed by an update. Expect "card unavailable", and the next SessionStart rewrites the file (Task 4 test).
- A source prints nothing, or exits non-zero. Expect zero new, or one `warn` line, never "1 new" (Task 3 test).
- A Notion response that can't be parsed, or a truncated full query. The ticket list stays unchanged and nothing is dropped (Task 5 test).
- A pre-plugin `cs` install is still in `settings.json`. `/cs:setup` removes it, so hooks never run twice (Task 8 test).
- The window regains focus while the owner is reading. `since` stays fixed within a visit (Task 9 test).

---

### Task 1: Import cs into the repo, with its history and in plugin shape
**Files:** create `plugins/cs/` (subtree of forhas/claude-sessions), `plugins/cs/.claude-plugin/plugin.json` (1.0.0), `plugins/cs/hooks/hooks.json`, `plugins/cs/commands/done.md`. Modify `.claude-plugin/marketplace.json`, `scripts/verify-mirror.sh`, `CLAUDE.md`. Create `scripts/verify-cs.sh`.
- [ ] `git subtree add --prefix plugins/cs https://github.com/forhas/claude-sessions main`, then commit.
- [ ] hooks.json: UserPromptSubmit and Stop run `bash "${CLAUDE_PLUGIN_ROOT}/hooks/cs-hook.sh"` (interpreter probe for 3.10+, exit 0 when none is found).
- [ ] verify-cs.sh runs `python -m unittest discover -s plugins/cs/tests` and asserts PASS. verify-mirror asserts the marketplace lists exactly `notion-dev` and `cs`.
- [ ] Run `bash scripts/run-verifications.sh` and expect green. Commit.

### Task 2: Card JSON v1 and a shared fixture
**Files:** create `plugins/notion-dev/schema/card.v1.schema.json` and `scripts/fixtures/card/basic.json`.
**Produces:** `{"version":1,"project","generated","since","sections":[{"title","lines":[{"text","tag":"fact|stale|warn","ref?"}],"note?"}],"actions":[{"label","prompt"}]}`.
- [ ] Both sides' tests load `basic.json`: card.py output must validate against the schema, and cs must render the same file.

### Task 3: `card.py` provider, sources and `inflight`
**Files:** create `plugins/notion-dev/scripts/card.py`. Move `inflight()` and helpers out of `carlos.py`. Tests in `scripts/verify-card.sh` and fixtures.
**Interfaces:** `card.py --root <main> --since <iso>` prints JSON v1 and exits 0. Functions: `inflight(root, now)`, `epics(root)`, `tickets(root)`, `done_since(root, since)`, `run_sources(root, since)`.
- [ ] Failing tests:
  - sections appear in the order In flight, Waiting, Epics, Tickets, Done since, Sources
  - an empty source gives 0 new
  - a non-zero source gives a `warn` line with the reason
  - a source over 15 s gives `warn: timed out`
  - `{python}` and `{plugin}` are substituted
  - git fetch failure gives "local refs" in the note
  - a broken brief gives one `warn` line and exit 0
- [ ] Implement. Sources run in parallel threads with `bash -c`. On Windows, bash is resolved from `git --exec-path`/../../bin/bash.exe.
- [ ] Run the harness and expect green. Mutation-test each new check. Commit.

### Task 4: Publish the provider
**Files:** modify `plugins/notion-dev/hooks/session-env.sh`. Add assertions to `scripts/verify-card.sh` and `verify-windows.sh`.
- [ ] The SessionStart hook writes `<main>/.claude/notion-dev/card-provider.json` `{"version":1,"argv":[python, card.py],"written"}` when a config exists and the argv changed. It is silent and fails open.
- [ ] Test: a stale plugin path is rewritten, a repo without a config gets no file, and paths use forward slashes on Windows.

### Task 5: On-disk ticket list
**Files:** create `plugins/notion-dev/scripts/tickets.py` and `plugins/notion-dev/hooks/tickets-hook.sh`. Modify `hooks/hooks.json` (PostToolUse matcher `mcp__notion__notion-(fetch|query-data-sources|create-pages|update-page)`).
**Interfaces:** `tickets.py hook` (stdin payload) and `tickets.py show --root`. The file is `.claude/notion-dev/tickets.json` v1, as in spec §6.
- [ ] Failing tests use captured live responses as fixtures:
  - a page from another database is ignored
  - a status change sets `statusChanged`
  - a full query sets `synced` and drops absent tickets
  - a truncated or paginated result drops nothing
  - garbage input leaves the file unchanged and writes an issue-log entry
- [ ] Implement, test, commit.

### Task 6: Slack reader
**Files:** create `plugins/notion-dev/scripts/slack_source.py` and tests with a stubbed HTTP opener.
**Interfaces:** `read --team T --since D --dm U.. --channel C..`, `set-token --team T` (hidden stdin, file `~/.claude/notion-dev/slack-<team>.token`, chmod 600 where supported), and `resolve --team T "#name" "@user"`.
- [ ] Tests:
  - lines come out as `<iso> · <#c|@u> · <author> · <120 chars>`, newest first
  - no messages gives no output
  - a missing token exits 1 with a one-line reason
  - 429 with Retry-After is honoured within the cap
  - the token never appears in stdout or stderr
- [ ] Implement, test, commit.

### Task 7: `/notion-dev:status`, and Carlos removed
**Files:** create `plugins/notion-dev/commands/status.md`. Delete `agents/carlos.md`, `hooks/carlos-hook.sh`, `scripts/carlos.py` and `scripts/verify-carlos.sh`. Modify:
- `hooks/hooks.json`
- `scripts/offer.py` (drop the `is_carlos` branch)
- `scripts/roles.py` (drop the carlos roles)
- `schema/notion-dev.config.schema.json` (add `sources[]` and `priorityOrder[]`, remove `carlos`)
- `references/offer.md`
- `commands/new-info.md`
- `scripts/verify-guide.sh` (command map = README table, no Carlos)
- `verify-windows.sh`
- [ ] status.md steps:
  1. a full ticket query
  2. `card.py` plus full source reads
  3. briefs
  4. the report in the IN FLIGHT / BLOCKED ON YOU / DUE / WAITING ON / DONE SINCE / NEXT / INCONSISTENCIES layout, ordered by `priorityOrder`, with facts offered through `--offer`
- [ ] verify-retirement asserts that no `carlos` survives outside CHANGELOG and specs. Green, then commit.

### Task 8: `/cs:setup` and the terminal wrapper
**Files:** create `plugins/cs/commands/setup.md` and `plugins/cs/cs_tool/setup.py`. Modify `install.py` (reuse its wrapper writer) and add a cs SessionStart hook.
- [ ] Tests:
  - the wrapper points at the current root
  - the SessionStart hook rewrites it when the root changes
  - old settings.json hook entries and `~/.claude/commands/done.md` are removed and records kept
  - `cleanupPeriodDays` is set only when unset, with a backup written
  - import runs only when there are no records
  - running it twice changes nothing
- [ ] Implement, test, commit.

### Task 9: cs project selector, card, visits and dated notes
**Files:** modify `cs_tool/{store,server,cli,topics}.py` and `ui.html`. Create `cs_tool/card.py` (provider runner) and `cs_tool/projects.py` (visits).
**Interfaces:**
- `run_provider(root, since) -> dict | {"error": str}`
- `visit(project, now) -> since`, stored in `projects.json` `{visit_start, since, last_render}`
- `add_note(text, due=None, project=None)`
- [ ] Tests:
  - the provider fixture renders
  - a missing provider gives no card
  - timeout, bad JSON and non-zero exit each give "card unavailable: <reason>"
  - a new visit starts only after 2 h, or on mark seen
  - the first visit uses 7 days
  - a note before its due date is under Waiting, and on or after it is under Needs you
  - the Due section lists notes due within 7 days
  - an action button opens `claude "/notion-dev:status"` in the main checkout
- [ ] CLI: `cs card [<project>]` and `cs add --due --project`. Implement, test, commit.

### Task 10: `/notion-dev:init`: sources, seeding and 3.6.x migration
**Files:** modify `plugins/notion-dev/commands/init.md`, and add assertions to `scripts/verify-card.sh` (or a new `verify-migration.sh`). Create a fixture 3.6.1 config and a Carlos MEMORY.md.
- [ ] New steps:
  - sources (none / mail / Slack via `resolve`, printing the `set-token` terminal command when there is no token)
  - a seeding query
  - the provider write
  - a cs check that prints `/plugin install cs@pure-dev` and `/cs:setup`
- [ ] Migration steps, each shown first and then applied on a yes:
  1. config rename
  2. pick note / ticket / drop for each unchecked follow-up and open item
  3. offer to remove duplicate sources
  4. remove the carlos-state worktree, then the branch on a separate yes
  5. remove the exclude line
  6. report
- [ ] A `migrate_config()` helper in `notion_config.py` is tested on the fixture: it produces a valid 4.0.0 config, with `draftsDir`, `policyFile` and `models.carlos*` gone.

### Task 11: READMEs, CHANGELOGs and version bumps
**Files:** root `README.md`, `plugins/notion-dev/README.md`, `plugins/cs/README.md`, both CHANGELOGs, both `plugin.json`.
- [ ] READMEs:
  - the notion-dev guide is rewritten around the spec §11 workflow, with Upgrading from 3.x, Sources and Ticket list sections
  - the cs README covers plugin install and migration from the standalone install
  - the root README covers the two plugins and how they fit
- [ ] Keep every README fragment the harnesses pin, or update its harness in the same commit.
- [ ] Run the full `bash scripts/run-verifications.sh` and expect green on both legs in CI.

### Task 12: Ship
- [ ] PR. Then `review-and-merge`, a release tag for each plugin, and `session-closeout`.
- [ ] After merge, on the owner's yes:
  - archive forhas/claude-sessions
  - BTC-Gateway migration: re-run init, and change talles-mail.js to print nothing when empty
  - LAST-Contracts: sources plus Slack token
