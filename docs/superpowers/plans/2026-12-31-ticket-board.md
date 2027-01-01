# Ticket Board, Step 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tickets live in GitHub Issues, the `cs` window shows a Board of them, four commands replace the old set, and one command moves a project off Notion.

**Architecture:** notion-dev gets three layers: a `gh` transport, a pure ticket model, and a store that applies the rules, reads back and caches. The `tickets` command, the run engine and the window's provider command all call the store, so there is one place that changes a ticket. `cs` sends JSON requests to the provider and renders what comes back; it knows nothing about GitHub issues.

**Tech Stack:** Python standard library, `gh`, `unittest`, one HTML file with plain JavaScript, bash harnesses in `scripts/`.

**Spec:** `docs/superpowers/specs/2026-12-31-ticket-board-design.md` (step 1 of its "Steps"). Mockup: `docs/superpowers/specs/assets/2026-12-31-ticket-board-mockup.html`. Where they differ, the spec's text wins.

## Global Constraints

- Works unchanged on WSL 2 and Windows Git Bash. No GNU-only flags; child output decoded as `encoding="utf-8"`; generated output is LF. Never assume `python3`.
- `cs`: Python 3.10+. notion-dev scripts: the floor `scripts/verify-python-floor.sh` checks. Standard library only.
- Issue numbers never appear as ticket numbers, nor in commits, branches or pull request titles **or bodies** (a squash commit can copy a body).
- Ticket text is data: it never reaches a command line (request bodies go to `gh` on stdin), and the window renders it with text nodes only.
- Acceptance counts only from the GitHub login in `tickets.owner`.
- Limits: 100 tickets per epic; issue body 65,536 characters; 80 content requests a minute and 500 an hour.
- No Notion tool name in either plugin, except in `scripts/import_notion.py` and its tests.
- All fixtures, tests and docs use invented data (`SHOP-…`, "Dana"). This repository is public.
- Harness assertions come from `scripts/lib/assert.sh`; prove each new one can fail, in an isolated clone.
- Load caps in `scripts/verify-load-budget.sh` only go down.
- Versions, once in this PR: notion-dev 5.0.0, `cs` 3.0.0.
- Commit messages end with the session's attribution line.

## Review Focus

1. An issue somebody opens on GitHub with no `[KEY]` in its title: it appears under To decide as "no number yet", and accepting it gives it the next key. (Tasks 2 and 3)
2. Text edited in GitHub's browser editor: CRLF line ends, `## Open questions` holding "None" or "-", a heading inside a code fence. Neither stage nor acceptance may change because of these. (Task 2)
3. `gh` signed in as somebody other than the owner: `accept` and `create` say so; nothing is silently accepted. (Task 3)
4. The network drops after GitHub took a change but before the reply: repeating creates no second issue, comment or claim. (Tasks 1, 3 and 6)
5. A button clicked twice, or in two windows, or the window closed mid-change: one change, and the next look shows the truth. (Tasks 12 and 14)

## Checked on 2026-12-31 in a throwaway private repository

- A reference `refs/notion-dev/claims/<KEY>` can be created through the API; the second creation fails with `422 Reference already exists`.
- GitHub refuses a circular "blocked by" with 422. Missing labels are created when an issue names them.
- `PATCH …/sub_issues/priority` with `before_id` or `after_id` reorders, and GraphQL `subIssues` returns that order.
- One GraphQL query returns issues, labels, parent, ordered sub-issues, blockers, milestone and comments in about 1 s.

## Order of the work

Tasks 1 to 3 add modules beside the old code. From Task 4 on, harnesses that pin Notion behaviour are changed in the task that removes it; `verify-guide.sh`, `verify-retirement.sh` and `verify-prose-scripts.sh` may stay red until Task 15, and nothing else may. Nothing is released before Task 16.

## Shapes used across tasks

**Config** (`ticketSystem` is removed):

```json
"tickets": {"repo": "owner/name", "owner": "<github login>", "delivers": true}
```

**Ticket v1** (model, cache, `--json`, provider):

```json
{"key": "SHOP-20", "number": 31, "title": "", "type": "feature", "epic": "SHOP-40", "is_epic": false,
 "stage": "can-start", "open": true, "accepted": "yes", "pinned": false,
 "waits_for": [{"key": "SHOP-18", "open": true, "dropped": false}], "hold": "", "questions": [""],
 "release": "", "claim": {"machine": "", "at": "", "mine": true}, "prs": [""], "last_activity": "",
 "url": "", "created": "", "updated": "", "closed": "", "text_sha": "", "problem": ""}
```

`stage`: `to-decide`, `needs-detail`, `can-start`, `blocked`, `on-hold`, `in-progress`, `merged`, `delivered`, `done`, `dropped`. An epic uses only `open`, `done`, `dropped`.
`accepted`: `yes`, `no`, `changed`. `claim` is `null` without one. `key` is `""` for an issue without one.

**Board v2** (`.claude/notion-dev/tickets.json` and the reply to `list`):

```json
{"version": 2, "repo": "", "synced": "", "owner": "", "delivers": true, "tickets": [],
 "epics": [{"key": "SHOP-40", "title": "", "goal": "", "done_when": [{"kind": "ticket", "key": "SHOP-20", "text": "", "met": false}],
            "order": ["SHOP-20"], "done": 9, "total": 14, "active": true, "url": "", "stage": "open"}],
 "start_next": [{"key": "SHOP-20", "reason": "2 tickets wait for it"}],
 "nudges": [{"kind": "stale", "key": "SHOP-31", "text": "", "since": ""}]}
```

**Provider request and reply** (stdin and stdout of the `tickets` command in `card-provider.json`):

```json
{"version": 1, "op": "move", "args": {"key": "SHOP-20", "to": "dropped", "reason": ""}}
{"version": 1, "ok": true, "message": "", "tickets": [], "board": null, "text": null, "undo": {"op": "move", "args": {}}, "unsure": false}
```

`op` is a command name of the spec with `_` for `-`, plus `list` and `show`. `list` fills `board`. `show` fills `text`: `{"body", "sections", "comments": [{"by", "at", "kind", "text"}]}`. A refusal is `ok: false` with the reason in `message`; `unsure` says that the change may have been made all the same, for example when GitHub did not answer.

**Hidden markers** in comments: first line `<!-- notion-dev:<kind> <id> -->`. Kinds: `accept`, `claim`, `pr`, `implementation`, `resolution`, `delivery`, `epic-log`, `note`, `import`. A write looks for its marker first; if found, it updates or leaves that comment. A created issue carries `<!-- notion-dev:create <id> -->` as the last body line, ignored by the fingerprint.

## Decisions of this plan

- A claim reference points to a parentless commit whose message is the claim as JSON (`machine`, `checkout`, `run`, `at`), so a claim never exists without its owner. The comment is for people.
- The fingerprint is SHA-256 over title and body with: CRLF to LF, trailing spaces removed, tick marks cleared, the `## On hold` section and hidden markers removed. So holding a ticket never costs its acceptance.
- The acceptance comment is edited in place. It counts only if both author and last editor are the owner.
- `tickets next <epic>` is added for the engine: it returns the ticket to take and why each earlier one was skipped.
- The Board's order and nudges are computed in notion-dev. `cs` only removes a `stale` nudge when a session of that ticket is newer.
- A run's link to its pull request is a `pr` comment on the ticket. Pull requests are also found by branch `ticket/<KEY>-…`.
- `work` is one short command file that routes to references loaded only when needed.

---

### Task 1: GitHub transport and a fake GitHub

**Files:**
- Create: `plugins/notion-dev/scripts/github.py`, `scripts/tests/fake_github.py`, `scripts/tests/test_github.py`

**Interfaces:**
- Produces: `class GitHub(repo, project, budget=60)` with `rest(method, path, body=None) -> object`, `graphql(query, variables) -> dict`, `viewer() -> str`, `visibility() -> str`.
- Produces: `class Unavailable(ValueError)` (no `gh`, not signed in, network, rate limit; `.until` holds the time a limit ends) and `class Rejected(ValueError)` (`.status`, `.message`).
- Produces: `fake_github.World(path)`, an in-memory repository behind `NOTION_DEV_GH_FAKE`, with issues, labels, sub-issues, blockers, milestones, comments, references, imports, `viewer`, `fail_next` (refused before the change) and `lose_reply` (change made, reply lost).

- [ ] **Step 1: Failing tests** in `test_github.py`:
  - `test_body_goes_through_stdin`: a body with quotes, backticks, Hebrew and a leading `-` arrives intact, and no recorded argv contains it.
  - `test_reads_are_retried`: two network failures, then success; three calls recorded.
  - `test_a_change_is_never_repeated_blindly`: `lose_reply` on a POST raises `Unavailable`; exactly one POST recorded.
  - `test_messages`: missing `gh` names the install page; signed out names `gh auth login`; a rate limit names the end time.
- [ ] **Step 2:** Run `python3 -m unittest discover -s scripts/tests -p test_github.py`. Expected: FAIL, no module `github`.
- [ ] **Step 3: Implement.** Reuse `workflow.gh_command()` for the executable. Always `gh api … --input -`. Reads: 3 attempts, 1 s and 3 s apart.
- [ ] **Step 4:** Run again. Expected: OK.
- [ ] **Step 5: Commit** `notion-dev: talk to GitHub through one module`.

### Task 2: The ticket model

**Files:**
- Create: `plugins/notion-dev/scripts/ticket_model.py`, `scripts/tests/test_ticket_model.py`

**Interfaces:**
- Produces (pure, no I/O): `QUERY: str`; `parse(nodes, claims, settings, me, now) -> list[Ticket]`; `board(tickets, activity, now) -> Board`; `next_in(board, epic) -> {"key", "reason", "skipped": [{"key", "why"}]}`; `fingerprint(title, body) -> str`; `sections(body) -> dict[str, str]`; `with_section(body, name, text) -> str`; `questions(body) -> list[str]`; `tick(body, verdicts) -> str`; `goal(body, tickets) -> {"goal", "done_when", "state", "external_open", "errors"}`; `next_key(tickets, project_key) -> str`.

- [ ] **Step 1: Failing tests:**
  - `test_every_stage` and `test_precedence`: a table with every row of the spec's stage table, and closed > in progress > to decide > on hold > blocked > needs detail for issues matching several.
  - `test_waiting_for_a_dropped_ticket_is_not_blocked`: stage `can-start`, `waits_for[0].dropped` true.
  - `test_acceptance`: valid from the owner; not from another login, nor when somebody else edited the comment; `changed` after a text edit; still `yes` after a tick, CRLF, trailing spaces, or a hold.
  - `test_open_questions`: "None", "none.", "-", "N/A", empty and a missing section give `[]`; a heading inside a code fence starts no section.
  - `test_issue_without_a_key`: listed with `key` "" in `to-decide`, whatever its comments say. Pull requests are never listed.
  - `test_broken_ticket_is_one_row`: two issues with one key, or delivered but open, set `problem` and leave every other row intact.
  - `test_start_next_order`: pinned; most waited for; epic nearest to done; the epic's order; lowest key (`SHOP-9` before `SHOP-10`). Each has a reason.
  - `test_nudges`: four active epics; in progress without activity for 3 days; "Done when" complete. At most two.
  - `test_goal`: `[KEY] resolved` computed, an open `external:` line never holds the epic open, an unparsed line gives `invalid`, never met.
  - `test_next_in_epic`: skips blocked, held, undecided and unclear tickets, and those claimed elsewhere, naming each reason; a ticket in progress on this machine comes first.
- [ ] **Step 2:** Run the file. Expected: FAIL, no module.
- [ ] **Step 3: Implement.** Move the "Done when" parsing out of `knowledge.py` (`done_when`, `goal_state`), keeping its line format.
- [ ] **Step 4:** Run. Expected: OK. **Step 5: Commit** `notion-dev: the ticket model`.

### Task 3: The store: every change and its rules

**Files:**
- Create: `plugins/notion-dev/scripts/ticket_store.py`, `scripts/tests/test_ticket_store.py`

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces: `class Store(project, github=None, now=…)` with `load() -> Board` (reads all, writes the cache), `cached() -> Board | None`, `show(key) -> dict`, and one method per change, each returning `Result(ok, message, tickets, undo)`: `create(title, type, body, epic="", waits_for=(), to_decide=False, once="")`, `edit(key, title=None, type=None, epic=None, body=None, seen=None)`, `accept(key, epic="")`, `move(key, to, reason="")`, `close_epic(key, open_tickets="")`, `hold(key, reason)`, `resume(key)`, `block(key, by)`, `unblock(key, by)`, `order(key, before="", after="", pin=None)`, `note(key, text)`, `deliver(keys, release, note="")`.
- Produces for the engine: `comment(key, kind, ident, text) -> Result`, `tick(key, verdicts) -> Result`, `claim(key, run, take_over=False) -> Result`, `release(key)`.
- `class Refused(ValueError)`: the caller shows its text as it is.

- [ ] **Step 1: Failing tests**, one per rule:
  - Repeat safety: every method twice gives the same state, and the second run records no write. With `lose_reply` at each write in turn, running again ends in the same state, with one issue, one comment, one claim.
  - `test_create`: next key from the highest key, dropped tickets included. After a race two issues share a key and the higher-numbered one is renamed. Accepted when the viewer is the owner; otherwise in To decide, and the message says so.
  - `test_create_too_long`: a body over 65,536 characters is refused before any write.
  - `test_accept`: gives an issue without a key the next one; refused when the viewer is not the owner, naming both logins.
  - `test_edit`: refused with the newer text when `seen` no longer matches; renews acceptance only if the old one still matched.
  - `test_move`: every wrong move of the spec refused with its reason; `merged` closes as completed, removes `in progress` and releases the claim; `dropped` closes as not planned; `undo` restores the former stage.
  - `test_close_epic`: with open tickets refused without `keep` or `drop`; `keep` removes them from the epic; `drop` drops them.
  - `test_epic_full`: ticket 101 is refused.
  - `test_deliver`: one unmerged ticket refuses all; a failure midway names the finished ones, and a second run finishes the rest; open sign-offs in the brief are a warning.
  - `test_claims`: of two stores with different machines one wins, and the other is told where and since when; the same machine reuses its own; take-over replaces it; a claim left by a crash between reference and comment is completed.
  - `test_cache`: written atomically; `cached()` works offline and keeps its age.
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3: Implement** (read, check, write, read back; raise `Refused` before the first write). **Step 4:** Run. Expected: OK.
- [ ] **Step 5: Commit** `notion-dev: ticket changes with their rules`.

### Task 4: The `tickets` command, its skill and the provider

**Files:**
- Rewrite: `plugins/notion-dev/scripts/tickets.py`, `scripts/tests/test_tickets.py`
- Create: `plugins/notion-dev/bin/tickets`, `plugins/notion-dev/skills/tickets/SKILL.md`, `scripts/verify-tickets.sh`
- Modify: `plugins/notion-dev/scripts/card.py` (`publish`, ticket reading), `plugins/notion-dev/hooks/hooks.json`
- Delete: `plugins/notion-dev/hooks/tickets-hook.sh`

**Interfaces:**
- Produces: the command line of the spec, plus `tickets next <epic>`, `--json` on every command, and `tickets rpc` (one provider request on stdin). Exit 0 done or already so, 1 refused, 2 GitHub not available.
- Produces: `card-provider.json` gets `"tickets": [<python>, <tickets.py>, "rpc"]` when the config has `tickets`.
- Produces: `tickets.py install-launcher --dir <dir>`, used by `setup`.

- [ ] **Step 1: Find out where `bin/` reaches.** With a throwaway plugin directory holding `bin/zz-probe`, run `command -v zz-probe` through `claude --plugin-dir` on WSL and on Windows, each in: a main session, a subagent, a `--bg` session. Record the six answers in this plan under this step. Where the answer is no, the skill and the references call `"${CLAUDE_PLUGIN_ROOT}/bin/tickets"`, and `setup` installs the launcher.
  Measured 2026-12-31, Claude Code 2.1.358: yes in all six. Skills and references call plain `tickets`; the launcher is for normal terminals only.
- [ ] **Step 2: Failing tests:** each command maps to its store method; `--body-file -` reads stdin as UTF-8, CRLF becomes LF; `list` filters combine; a refusal prints one plain sentence and exits 1; `rpc` answers a malformed request with `ok: false` and exit 0; it works from a linked worktree; a project without `tickets` in its config exits 1 and names `/notion-dev:setup --from-notion`.
- [ ] **Step 3: Implement.** `bin/tickets` probes the interpreter as `hooks/new-info-hook.sh` does and passes arguments unchanged. The skill is under 2,500 bytes: when to use it, the commands, "read the refusal, do not work around it".
- [ ] **Step 4: Harness** `verify-tickets.sh`: runs the four test files, `bash -n` on the launcher, and asserts that `hooks.json` has no `PostToolUse` and that the skill's command list equals the parser's.
- [ ] **Step 5:** `bash scripts/verify-tickets.sh`. Expected: all pass. Break the skill's list once in a clone and confirm FAIL. **Step 6: Commit** `notion-dev: the tickets command`.

### Task 5: Runs read tickets from GitHub

**Files:**
- Modify: `plugins/notion-dev/scripts/runtime.py` (`notion_source`, `capture_ticket`, `ticket_source`, `refresh_ticket`, `ticket_freshness`), `host_capture.py`, `workflow.py` (`resume_view`, `record_plan`), `review_inputs.py`, `execution.py`, `references/runtime.md`, `references/boundaries.md`
- Test: `scripts/tests/test_runtime.py`, `test_boundaries.py`, `test_execution.py`, `test_pr_gate.py`

**Interfaces:**
- Produces: `runtime.py ticket --state S --config C` (fetch and bind; prints `source`, `source_sha256`, `key`) and `runtime.py refresh --state S --worker W` (fetch again after the final review; prints `passed`). They replace `capture-ticket`, `ticket-source` and `refresh-ticket`.
- The runtime schema number goes up by one. An older unfinished run is refused with "finish this run with notion-dev 4.x", the pattern already used for retired schemas.

- [ ] **Step 1: Failing tests:** `ticket.md` holds title and body; an unaccepted or changed ticket is not bound without `--confirmed` and prints what changed; ticks, labels and comments made during a run keep `passed: true`; a text edit gives `passed: false`; a refresh older than 300 s, or taken before the final review was accepted, does not satisfy the merge gate; GitHub unavailable leaves the state untouched.
- [ ] **Step 2:** Run the four files. Expected: the new tests FAIL.
- [ ] **Step 3: Implement**, then delete the code that read Notion fetches from transcripts. Keep `exchange`, `calls_since`, `user_approval`, `timestamp` and `session-env`; approvals and Skill hooks use them.
- [ ] **Step 4:** Run. Expected: OK. **Step 5: Commit** `notion-dev: runs read their ticket from GitHub`.

### Task 6: Runs write tickets through the journal

**Files:**
- Modify: `plugins/notion-dev/scripts/recording.py`, `workflow.py` (`record_build`, `record_run`, `record_children`, `record_next`, `record_receipt`), `references/record.md`
- Delete: `plugins/notion-dev/scripts/record_recovery.py`, `references/record-recovery.md`, and `record-capture`, `record-page`, `record-reconcile`, `record-discrepancy`, `record-accept-discrepancy`
- Test: `scripts/tests/test_lean_workflow.py`, `test_convergence.py`, `test_scoped_execution.py`

**Interfaces:**
- Consumes: the `Store` methods of Task 3.
- Produces: a third kind of child, `{"ticket_call": {"op": "<store method>", "args": {…}}}`, beside `host_call` (Skill hooks) and `local_command`. `record-run` executes it. `op` is one of `create`, `comment`, `tick`, `move`, `accept`, `close_epic`. The journal operation id is the marker id and the value of `once`.

- [ ] **Step 1: Failing tests:**
  - `test_status_and_resolution`: `record-build` gives `move merged`, `tick` with the review's verdicts (`unverified` changes nothing), and one `resolution` comment with today's content as plain Markdown.
  - `test_reply_lost`: the child is `unknown-outcome`; `record-next` returns it for execution, and running it leaves exactly one comment.
  - `test_frozen`: a changed payload is refused, as today. `test_dropped_ticket`: status is never moved from dropped or delivered.
  - `test_unknown_op`: any other `op` is refused when declared.
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3: Implement**; delete `page_id`, `page_data`, `equivalent_write`, `write_effect_present`, `same_property`, `WRITE_TOOLS`. Keep `measured_fact`, `pr_body`, `followup_body`.
- [ ] **Step 4:** Run. Expected: OK. **Step 5: Commit** `notion-dev: record a run on GitHub`.

### Task 7: Claims, selection and epics without a plan in the brief

**Files:**
- Modify: `plugins/notion-dev/scripts/workflow.py` (`claim`, `dismiss_run`, `complete`), `knowledge.py`, `coordinator.py`, `parallel.py`, `skills/epic-doc/**`, `skills/knowledge/references/retrieve.md`
- Delete from `knowledge.py`: `next`, `retrieval-plan` and their helpers; `skills/epic-doc/references/schedule.md`, `refresh.md`
- Test: `scripts/tests/test_lean_workflow.py`, `test_parallel.py`, `test_coordinator.py`; `scripts/verify-knowledge-py.sh`, `verify-epic-doc.sh`

**Interfaces:**
- Produces: `knowledge.py epic-goal --epic KEY [--brief PATH]`, with the same output fields as today; goal, children and log come from the store, sign-offs, threads and budget from the brief.
- Produces: `knowledge.py brief-plan-out --brief PATH [--write]`: prints `{"goal", "done_when"}` and removes Goal, `## Next` and the status line from the brief. Used by the move (Task 10).
- `workflow.py claim` calls `Store.claim` before it creates the worktree. If the worktree fails, it releases a claim it created itself.

- [ ] **Step 1: Failing tests:** a claim held elsewhere stops before any Git change and names machine and time; `--take-over` starts from the last pushed commit of the ticket's branch; `dismiss-run` and `complete` release the claim; `epic-goal` equals today's results for the fixtures under `scripts/fixtures/knowledge`, converted to issues; `brief-plan-out` keeps decisions, threads and obligations byte for byte, and a second run changes nothing; `compatible` takes `waits_for` from the store.
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3: Implement**; the brief template in `format.md` loses the three parts. **Step 4:** Run the tests and both harnesses. Expected: OK.
- [ ] **Step 5: Commit** `notion-dev: GitHub holds the plan, the brief holds the knowledge`.

### Task 8: `work`

**Files:**
- Create: `plugins/notion-dev/commands/work.md`; `references/run-ticket.md`, `references/finish-run.md`, `references/drive-epic.md` (moved from the old commands with `git mv`, then edited)
- Delete: `commands/ticket.md`, `next-task.md`, `finalize.md`, `run-epic.md`
- Modify: `scripts/workflow.py` (new `route`), `result.py`, `coordinator.py` (prompts), `facts_card.py` (`PROMPTS`), `references/{lean-intake,phases,result,lanes}.md`, `hooks/stop-guard.sh`, `scripts/load_chain.py`, `scripts/verify-load-budget.sh`
- Test: `scripts/tests/test_work_route.py`, `test_coordinator.py`, `test_result.py`, `test_load_chain.py`

**Interfaces:**
- Produces: `workflow.py route --project P --target <key|pr> [--phase F] [--all] [--unattended]` prints `{"action", "key", "why", "pr", "state"}`. `action`: `start`, `continue`, `review`, `record`, `ask`, `take-over`, `pick`, `drive`, `skip`, `refuse`.
- Produces: `/notion-dev:work <key> [--all] [--parallel] [--phase build|review|record|all] [--lane …] [--non-interactive] [| guidance]`.

- [ ] **Step 1: Failing test** `test_work_route.py`: one case per cell of the spec's "What may start" table; an open pull request gives `review`; a merged one with an unfinished record gives `record`; an epic gives `pick`, with `--all` `drive`; `--parallel` without `--all`, or on a ticket, is refused; an old command name stored in a run or result file still reads.
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3: Implement `route`**, then the texts. `work.md` stays under 4,000 bytes: parse, call `route`, read the one reference its action names.
- [ ] **Step 4:** Update the chains in `load_chain.py` and lower each cap to the measured total rounded up to 1,024. Run `verify-load-budget.sh`, `verify-phases.sh`, `verify-coordinator.sh`, `verify-continuous-execution.sh`, `verify-stop-guard.sh` at the same time. Expected: all pass.
- [ ] **Step 5: Commit** `notion-dev: one command to work on a ticket or an epic`.

### Task 9: `new`, follow-ups and `new-info`

**Files:**
- Create: `plugins/notion-dev/commands/new.md`; Delete: `commands/create-task.md`, `skills/ticket-system/**`
- Modify: `skills/{ticket-interviewer,task-breakdown,input-source,epic-update}/**`, `commands/new-info.md`, `references/{scope,offer,fact-routing,bundle-only}.md`, `scripts/scope.py`, `recording.py` (`followup_body`)
- Delete: `skills/input-source/notion-page.md`
- Test: `scripts/tests/test_fact_routing.py`, `test_convergence.py`; `scripts/verify-{decomposition,new-info,offer,completeness}.sh`; replace `scripts/verify-ticket-system.sh`

**Interfaces:**
- Consumes: `tickets create|edit|accept|note`, `ticket_call`.
- Produces: `scope.route_followup(...)` also returns `accepted: bool`: true when the follow-up blocks the epic's goal or a label rule names the epic, else false with a proposed epic in the text.

- [ ] **Step 1: Failing tests:** the truth table of `accepted`; a follow-up that is not accepted becomes a `create` with `to_decide`, no epic, evidence and "Proposed epic: SHOP-40" in Context; a run never asks about it, interactive or not.
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3: Implement**, then write `new.md` (under 12,000 bytes): duplicate search over `tickets list --json`, at most one round of questions that change the work, draft shown, created on yes, epic and "waits for" set by the command. `new <KEY>` edits. `new --file <path>` reads the text from a file.
- [ ] **Step 4:** `epic-update` writes the epic log as one `epic-log` comment per ticket and closes the epic with `close_epic`. `new-info` changes ticket text with `tickets edit` and briefs as today.
- [ ] **Step 5:** Run the tests and harnesses above. Expected: pass. **Step 6: Commit** `notion-dev: new, and follow-ups that wait for a decision`.

### Task 10: `setup` and the move from Notion

**Files:**
- Create: `plugins/notion-dev/commands/setup.md`, `scripts/setup_project.py`, `scripts/import_notion.py`, `scripts/tests/test_setup_project.py`, `scripts/tests/test_import_notion.py`, `scripts/fixtures/notion/*.json` (recorded shapes, invented content)
- Delete: `commands/init.md`, `scripts/notion_config.py`, `scripts/tests/test_notion_config.py`
- Modify: `scripts/migrate.py`, `schema/notion-dev.config.schema.json`, `scripts/fixtures/configs/*.json`

**Interfaces:**
- Produces: `setup_project.py detect|write|check --root R`. `check` replaces `migrate.py check` in every command: exit 1 with "This project's tickets are still in Notion. Run /notion-dev:setup --from-notion." for a config with `ticketSystem`.
- Produces: `import_notion.py set-token` (no echo; file readable only by the user), `preview --root R [--map FILE]`, `run --root R`, `verify --root R`, `finish --root R`. Progress is in `.claude/notion-dev/import.json`.

- [ ] **Step 1:** Read the current Notion API pages for query a data source, page markdown and comments, and GitHub's page on issue events caused by imports. Note the version header used as a comment in the module.
- [ ] **Step 2: Failing tests:**
  - The status map gives every row of the spec's table; `--map` changes it; an unknown status is listed and stops `run`.
  - Key order; epics before their tickets; original dates, comments and Notion link kept; "Blocked by" sections become links and leave the text; goals come from `brief-plan-out`, epic logs become `epic-log` comments.
  - `@name` and `#12` in old text become inert and still read the same.
  - Stopped after any single call, then run again: same result, no duplicates. An import GitHub reports as `pending` is waited for; `failed` names the ticket and goes on.
  - The import call not available (404 or 415): normal creation, dates in the text, paced to the limits.
  - A truncated page, or one with blocks Notion does not name, is reported, never copied silently.
  - A live run, or `gh` not signed in as the owner, refuses before the first write. A public repository does too, unless `--public-ok` is given, which `setup` passes only after the owner confirmed. The preview names who can see the tickets.
  - `verify` reports a missing key, a wrong epic, a lost link and a different count.
- [ ] **Step 3:** Run. Expected: FAIL. **Step 4: Implement.** `setup.md` stays under 16,000 bytes: detect, one screen of questions, who can see the tickets, write, optional commit. `finish` writes the config, takes the plan out of the briefs under the primary lock, deletes the token file and lists project files that still mention Notion.
- [ ] **Step 5:** Run the tests and `bash scripts/verify-migration.sh`. Expected: pass. **Step 6: Commit** `notion-dev: setup, and moving a project off Notion`.

### Task 11: Facts, status and align on the new tickets

**Files:**
- Modify: `plugins/notion-dev/scripts/{facts_card,card,align,facts,catchup,closeout}.py`, `commands/{status,align,knowledge}.md`, `schema/facts-card.v1.schema.json`, `schema/card.v1.schema.json`
- Test: `scripts/tests/test_facts_card.py`, `test_card.py`, `test_align.py`; `scripts/fixtures/card/*.json`

**Interfaces:**
- Produces: Facts v1 with the same fields. `status` holds the stage; `claimed` and `blocked` come from the ticket. `apply` gets `"direct": ["set_ticket_status", "close_epic"]`. `set_ticket_status.status` is `merged` or `dropped`.
- `prompts`: `start` = `/notion-dev:work {key}`, `finish` = `/notion-dev:work {key}`, `write` = `/notion-dev:new --file {file}`, `improve` = `/notion-dev:new {key}`.

- [ ] **Step 1: Failing tests:** facts from a fake repository; the cached list with a warning when GitHub is not available; undecided tickets are listed as such, so a review never proposes starting them; `align` accepts `clear_run` and `add_fact` only and refuses the other two with "this is applied in the window".
- [ ] **Step 2:** Run. Expected: FAIL. **Step 3: Implement.** **Step 4:** Run with `verify-card.sh` and `verify-align.sh`. Expected: pass. **Step 5: Commit** `notion-dev: facts, status and align read GitHub`.

### Task 12: `cs`: the Board's data and changes

**Files:**
- Create: `plugins/cs/cs_tool/board.py`, `plugins/cs/tests/test_board.py`
- Modify: `cs_tool/{card,pages,server,fixes,judge}.py`; Test: `tests/test_{pages,server,fixes,judge}.py`, `tests/demo.py`

**Interfaces:**
- Consumes: the provider request and reply shapes.
- Produces: `card.request(root, body, timeout) -> (reply, problem)`: like `execute`, with the request on stdin.
- Produces: `class Boards(wake, clock)` with `look(project)` (at most once in 60 s), `change(project, op, args) -> reply`, `text(project, key) -> reply`, `view(project, records) -> dict | None`. `view` is the Board plus `age`, `offline` (a reason or `""`), `other` (matters without a ticket: `{"id", "title", "state", "move", "person", "next"}`), and each ticket's `sessions` (records whose `refs` or typed branch name the key).
- Server actions: `ticket` (`op`, `args`), `ticket_text` (`key`), `write` (starts `/notion-dev:new --file`). `MAX_BODY` becomes 128 KB, so a full issue body fits.

- [ ] **Step 1: Failing tests:** a project without the third command has no Board and no error; a reply of the wrong shape is a warning, and the last list stays; two equal changes at once reach the provider once and both get its reply; changes to one project run one after another; a list older than a finished change never replaces it; offline keeps the last list with its age and a reason; `other` holds exactly the matters whose `key` is no ticket or epic, and a finished one leaves it; a `stale` nudge goes when a session of that ticket is newer.
- [ ] **Step 2: Failing tests for fixes:** `set_ticket_status` and `close_epic` go to the provider at once, are stored as done and can be undone; `clear_run` and `add_fact` still open one session; a refusal is shown with the fix still open.
- [ ] **Step 3:** Run `python3 -m unittest` in `plugins/cs`. Expected: FAIL. **Step 4: Implement**; remove `pages.plan`. **Step 5:** Run. Expected: OK. **Step 6: Commit** `cs: the Board's data, and ticket fixes at once`.

### Task 13: `cs`: the Board page

**Files:**
- Modify: `plugins/cs/cs_tool/ui.html`; Test: `plugins/cs/tests/test_page.py`; `tests/demo.py`

**Interfaces:**
- Consumes: `pages[project].board` from Task 12.
- Produces: `boardPage()`, which replaces `planPage()`; `ticketRow(t, buttons)`; `sendTicket(op, args, say)`, which shows the change at once and takes it back on a refusal; `show("ticket:" + key)`.

- [ ] **Step 1: Failing tests** in `test_page.py`, with its existing DOM stub: a title holding `<img onerror=…>` stays text; Start, Accept, Drop and **Mark delivered…** send the right request; a refusal puts the row back and shows the reason; Other work lists a matter without a ticket; `planPage` is gone; the groups are in the spec's order; every button has a tooltip.
- [ ] **Step 2: Implement** the six groups, Other work inside Where we stand, epics not started folded, search, epic filter, nudges, tick boxes with **Mark delivered…** (asks for the release; suggestions are existing releases), Accept, Accept into, Drop, Undo in the message. Disabled buttons say why. No sentence per epic (step 2 of the spec).
- [ ] **Step 3: Look at it.** `python3 -m tests.demo`, screenshots in light and dark at 1400 and 900 px. Check against the mockup; check an empty project, 300 tickets, offline, a broken ticket, a Hebrew title, keyboard only.
- [ ] **Step 4:** Run the tests. Expected: OK. **Step 5: Commit** `cs: the Board`.

### Task 14: `cs`: the ticket page and quick capture

**Files:**
- Modify: `plugins/cs/cs_tool/ui.html`, `cs_tool/server.py`; Test: `plugins/cs/tests/test_page.py`, `test_server.py`

**Interfaces:**
- Consumes: `ticket_text`, `ticket`, `write` from Task 12.
- Produces: `ticketPage(key)` for tickets and epics; `newTicketForm()`.

- [ ] **Step 1: Failing tests:** saving sends `seen`; after a refusal for newer text, the typed text stays in the form and both are shown; an update that arrives while typing does not touch the form; **New ticket** sends `to_decide`; a second click during a change sends nothing; closing the window mid-change does not stop the change.
- [ ] **Step 2: Implement.** Stage and next step with its button; text as headings, lists and ticks built with `h()`; type, epic, waits for, on hold; sessions and pull requests by key; history; an epic's goal, "Done when" and its tickets with move up and down; close epic with its open tickets listed; **Work on it with Claude**; **Open on GitHub** (the URL must start with `https://github.com/`).
- [ ] **Step 3:** Screenshots as in Task 13. **Step 4:** Run. Expected: OK. **Step 5: Commit** `cs: the page of a ticket, and quick capture`.

### Task 15: No Notion left, documents and versions

**Files:**
- Create: `scripts/verify-no-notion.sh`
- Modify: both `README.md` and `CHANGELOG.md`, both `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `skills/issue-log/**`, `scripts/verify-{guide,retirement,windows,prose-scripts,runtime-feedback}.sh`, `scripts/shard-weights.txt`, `CLAUDE.md`, `.claude/skills/feedback-harvest/**`

- [ ] **Step 1: Harness:** no `mcp__notion`, `notion-fetch`, `notion-update-page`, `notion-create-pages`, `notion-query-data-sources` and no `ticketSystem` outside `import_notion.py`, `setup_project.py`, their tests and the changelogs; no old command name outside the README's old-to-new table, the changelogs and `result.py`; every `/notion-dev:<name>` that is mentioned exists as a command. Confirm FAIL for each in a clone.
- [ ] **Step 2: Windows:** `verify-windows.sh` gets: `bin/tickets` with a title in Hebrew, one starting with `/`, and a path with spaces; the `rpc` round trip with CRLF on stdin.
- [ ] **Step 3: Documents.** READMEs: four commands first, old-to-new table, the ticket model, delivery, the `tickets` command for project skills, who sees tickets, what a review sends, and how a project that stays on Notion keeps notion-dev 4.x. Changelog entries. Versions 5.0.0 and 3.0.0.
- [ ] **Step 4:** Run every harness, four at a time. Expected: all pass. **Step 5: Commit** `notion-dev 5.0.0, cs 3.0.0`.

### Task 16: Live check, review and merge

- [ ] **Step 1: Script** `scripts/analysis/live-tickets.py` (not part of CI) creates a private throwaway repository and runs: create, epic, order, waits for, hold, accept, claim from two places at once, close, deliver, import of three invented tickets with resume, then deletes only the repository it created. Independent parts run at the same time. Run it on WSL and from Windows Git Bash. Expected: every line `ok`.
- [ ] **Step 2:** In that kind of repository, run one invented ticket through `new`, `work` and `deliver` with real sessions, with the window open. Expected: each step shows on the Board without a manual refresh of tickets.
- [ ] **Step 3:** Whole-branch review by a fresh reviewer, with the Review Focus list. One fix pass. All harnesses again.
- [ ] **Step 4:** Pull request, then `review-and-merge`, then `session-closeout`.

### Task 17: Move the main client project (with the owner, after the merge)

- [ ] **Step 1:** Update both plugins on each machine that works on it. The owner creates the read-only Notion token and types it into a terminal.
- [ ] **Step 2:** `/notion-dev:setup --from-notion`: the owner checks the preview, then the move runs. Expected: `verify` reports no difference.
- [ ] **Step 3:** One pull request in the client repository: release command, publish command, title-prefix skill removed, instructions, pull request template, CI pin. Its contents are not described in this public repository.
- [ ] **Step 4:** One real ticket from `new` to delivered. Measure the context cost of ticket access and compare it with 34,000 tokens. Report both numbers to the owner.
- [ ] **Step 5:** The second project moves after this one has passed.
