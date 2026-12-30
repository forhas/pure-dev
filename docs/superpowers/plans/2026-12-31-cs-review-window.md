# cs review window Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the row-per-session `cs` window with matters, verdicts and approvable fixes, reviewed from sessions, tickets, PRs, briefs, mail and Slack.

**Architecture:** notion-dev prints one JSON document of facts. `cs` adds its own records, asks one tool-less Claude call to judge, checks the answer in code, stores the review and renders it. `cs` applies changes to its own data; every other change goes through a visible session running `/notion-dev:align`.

**Tech Stack:** Python standard library, `unittest`, one HTML file with plain JavaScript, bash harnesses in `scripts/`.

**Spec:** `docs/superpowers/specs/2026-12-31-cs-review-window-design.md`. Visual reference: `docs/superpowers/specs/assets/2026-12-31-cs-review-window-mockup.html`.

## Global Constraints

- Works unchanged on WSL 2 and Windows Git Bash. No GNU-only flags; child output decoded as `encoding="utf-8"`; generated output is LF.
- `cs`: Python 3.10+. notion-dev scripts: the floor `scripts/verify-python-floor.sh` checks. Standard library only.
- The review call: `claude -p`, model `sonnet`, no tools, 180 s limit. Facts command: 90 s limit.
- Source texts: at most 60,000 characters, newest first, last 30 days. Merge transcript: last 60,000 characters, at most 8 copied facts.
- Automatic review at most once every 30 minutes per project. Never on a timer. Never from "All projects".
- Fixes without a result are offered again after 24 hours.
- Source texts are never written to disk by `cs`. No mail, prompt or reply text in issue logs.
- Outside text is data: rendered with text nodes only, never placed on a command line.
- All fixtures, tests and docs use invented data (repository is public).
- Harness assertions come from `scripts/lib/assert.sh`; prove each new one can fail.
- Versions, once in this PR: `cs` 2.0.0, notion-dev 4.2.0.
- Commit messages end with the session's attribution line.

## Review Focus

1. A session gets new turns, starts or closes while a review runs: the finished review must not offer to close it on old facts, nor lose it. (Task 6)
2. Mail text that contains a line such as `== x · draft · …`: it stays text and never becomes an item. (Task 2)
3. Apply or Start clicked twice, or in two windows: one terminal opens. (Task 8)
4. A project with hundreds of sessions and tickets: the review still runs, and what was left out is shown. (Task 4)
5. A project path with spaces and non-ASCII letters, and Hebrew text in subjects: collected, stored and shown intact on Windows. (Tasks 1 and 4)

## Shapes used across tasks

**Facts v1** (notion-dev prints it; every string field is present, `""` when unknown):

```json
{"version": 1, "project": "Demo", "generated": "2026-12-31T09:00:00Z",
 "tickets_synced": "2026-12-30T09:00:00Z",
 "tickets": [{"id": "ticket:SHOP-20", "key": "SHOP-20", "title": "", "status": "Backlog", "resolved": false, "epic": "", "url": "", "claimed": false, "blocked": ""}],
 "epics":   [{"id": "epic:SHOP-40", "key": "SHOP-40", "title": "", "open": true, "brief_date": "2026-12-26", "next": [""], "threads": [""]}],
 "runs":    [{"id": "run:SHOP-31", "key": "SHOP-31", "state": "stopped", "phase": "record", "age_days": 97, "live": false, "pr": 113, "pr_merged": true, "clearable": true}],
 "prs":     [{"id": "pr:193", "number": 193, "title": "", "state": "OPEN", "draft": true, "branch": "", "url": ""}],
 "items":   [{"id": "src:0:1a2c", "source": "Client mail", "state": "draft", "time": "2026-12-30 15:31Z", "people": "me -> dana@example.com", "subject": "", "text": "", "link": ""}],
 "done": [""], "warnings": [""],
 "prompts": {"start": "/notion-dev:ticket {key}", "finish": "/notion-dev:finalize {pr}", "talk": "/notion-dev:status"},
 "apply": {"prompt": "/notion-dev:align {file}", "dir": ".claude/notion-dev/align", "kinds": ["set_ticket_status", "close_epic", "clear_run", "add_fact"]}}
```

Item `state` is `sent`, `received`, `draft` or `unknown`. `clearable` = PR merged and ticket resolved.

**Review v1** (what `judge.check` returns and `reviews/<name>.json` holds under `review`):

```json
{"overview": "",
 "matters": [{"id": "m1", "title": "", "key": "SHOP-40", "state": "", "move": "you", "person": "", "next": {"text": "", "kind": "read_draft", "target": "src:0:1a2c"}, "members": ["<record id>"], "evidence": ["src:0:1a2c"]}],
 "verdicts": {"<record id>": {"verdict": "merge", "target": "<record id>", "reason": "", "evidence": [""], "carry": [""]}},
 "fixes": [{"id": "<12 hex>", "kind": "set_ticket_status", "args": {"key": "SHOP-44", "status": "implemented"}, "matter": "m1", "reason": "", "evidence": [""]}],
 "parked": {"SHOP-45": "until batching is turned on"},
 "dropped": 0}
```

`move`: `you`, `person`, `parked`. `next.kind`: `read_draft`, `open_session`, `open_pr`, `start_ticket`, `finish_run`, `none`.
`verdict`: `continue`, `keep`, `close`, `merge`. Fix args: `set_ticket_status {key, status: implemented|done|cancelled}`, `close_epic {key}`, `clear_run {key}`, `add_fact {fact, source}` (`source` is an evidence id).
Record evidence ids are `rec:<record id>`.

---

### Task 1: notion-dev prints the facts

**Files:**
- Create: `plugins/notion-dev/scripts/facts_card.py`, `plugins/notion-dev/schema/facts-card.v1.schema.json`, `scripts/fixtures/card/facts.json`, `scripts/tests/test_facts_card.py`
- Modify: `plugins/notion-dev/scripts/card.py` (`publish`), `scripts/verify-card.sh`

**Interfaces:**
- Consumes from `card.py`: `config`, `inflight`, `brief_paths`, `brief_rows`, `closed_brief`, `epic_key`, `ticket_list`, `resolved_statuses`, `done_since`, `run_capped`, `source_bash`.
- Produces: `facts(root: Path, since: str, now=None) -> dict` (Facts v1); `validate(body) -> list[str]`; CLI `facts_card.py --root <main> --since <ISO>`. `card-provider.json` gains `"facts": [argv…]`; `version` stays 1 and `argv` is unchanged, so an older `cs` still works.

- [ ] **Step 1: Write failing tests** in `test_facts_card.py`, on repositories built like `test_card.py` builds them, with `scripts/tests/fake_gh.py` as `gh`:
  - `test_shape_is_valid`: `validate(facts(root, since)) == []`, and the shared fixture validates.
  - `test_ticket_of_open_brief_marked_blocked_and_in_progress_is_claimed`: a brief with `Blocked: SHOP-13 (see Open threads).` and `In progress: [SHOP-44] …` gives `blocked != ""` and `claimed is True`; a ticket with a running or stopped marker is claimed too; a ticket outside any brief has `blocked == ""`.
  - `test_run_is_clearable_only_with_merged_pr_and_resolved_ticket`: the four combinations; only merged + resolved is `True`.
  - `test_missing_gh_is_one_warning`: `prs == []`, one warning naming `gh`, exit 0.
  - `test_broken_brief_and_ticket_list_are_warnings`: every other section is still filled.
  - `test_path_with_space_and_hebrew`: root `my שלום repo` and a Hebrew ticket title come back intact through the CLI, output is UTF-8 with LF.
  - `test_publish_adds_facts_argv`: the pointer has `facts` ending in `facts_card.py`; a pointer without it is rewritten; an up-to-date one is not touched (same mtime).
- [ ] **Step 2: Run** `cd /home/forhas/dev/pure-dev && PYTHONPATH=scripts/tests python3 -m unittest test_facts_card -v`. Expected: import error.
- [ ] **Step 3: Implement.** PRs through `gh pr list --state open --json number,title,state,isDraft,headRefName,url --limit 50`, plus one `--state all --head <branch>` query per stopped run without a known PR, and `gh pr view` for a known one; 20 s for all of `gh`, in parallel with sources. `items` is `[]` until Task 2.
- [ ] **Step 4: Run** the tests and `bash scripts/verify-card.sh` (add: the shared facts fixture is valid and byte-identical to `plugins/cs/tests/fixtures/facts-basic.json`, created here). Expected: all pass.
- [ ] **Step 5: Commit** `notion-dev: print the project's facts for the cs review`.

### Task 2: Sources say what is sent, received or draft

**Files:**
- Modify: `plugins/notion-dev/scripts/facts_card.py`, `plugins/notion-dev/scripts/slack_source.py`, `plugins/notion-dev/schema/notion-dev.config.schema.json`, `plugins/notion-dev/commands/init.md` (step 9a), `scripts/verify-slack-source.sh`
- Test: `scripts/tests/test_facts_card.py`, `scripts/tests/test_slack_source.py`

**Interfaces:**
- Produces: `parse_blocks(text: str, index: int, name: str) -> tuple[list[dict], list[str]]` (items, warnings); config `sources[].review` (optional string); `slack_source.py read --blocks`.
- Block format: `== <id> · <state> · <time> · <people> · <subject>` at column 0, optional `link: https://…` as the next line, then text lines, each indented by at least one space.

- [ ] **Step 1: Write failing tests:**
  - `test_block_becomes_item`: all fields, `id == "src:0:<id>"`, text de-indented.
  - `test_indented_header_is_text`: a body line ` == x · draft · t · p · s` stays in `text`; exactly one item.
  - `test_unknown_state_and_bad_header`: state `foo` gives `unknown`; a column-0 line that is no header gives one warning, not an item.
  - `test_link_only_https`: `http:` and `javascript:` links are dropped.
  - `test_cap_60000_newest_first`: three items of 30,000 characters keep the newest two and add a warning naming the source and the count left out.
  - `test_read_is_the_fallback`: without `review`, each `read` line is one item with state `unknown`, and a warning says drafts cannot be told apart.
  - `test_failing_source_is_a_warning`: exit 1 and a timeout each give a warning; the other source's items are present.
  - `test_since_is_30_days_ago`: `{since}` is replaced by that date, whatever `--since` says.
  - Slack: `test_blocks_format`: a thread is one block, own messages `sent`, others `received`, permalink as `link`, every text line indented; never `draft`.
- [ ] **Step 2: Run** both test modules. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Sources run in parallel, 60 s each. Slack "own" is the token's user from `auth.test`; a thread's state is that of its newest message.
- [ ] **Step 4: Update** the schema (`review`, and "must not list drafts" in `read`'s description) and init 9a: it writes `review` for Slack and, for a mail script, asks for the block format and smoke-tests it. A re-run adds `review` to an existing Slack source.
- [ ] **Step 5: Run** `bash scripts/verify-slack-source.sh && bash scripts/verify-card.sh`. Expected: pass. **Commit** `notion-dev: sources report sent, received and draft`.

### Task 3: `/notion-dev:align` applies approved fixes

**Files:**
- Create: `plugins/notion-dev/commands/align.md`, `plugins/notion-dev/scripts/align.py`, `scripts/tests/test_align.py`, `scripts/verify-align.sh`
- Modify: `plugins/notion-dev/scripts/workflow.py` (`dismiss-run`), `plugins/notion-dev/scripts/card.py` (`worktree_items`), `plugins/notion-dev/README.md` ("Which command when")

**Interfaces:**
- Fix file, written by `cs` at `.claude/notion-dev/align/<8-40 of [a-z0-9-]>.json`: `{"version": 1, "created": ISO, "fixes": [{"id", "kind", "args", "reason", "source": {"label", "link"}}], "results": {}}`.
- Produces: `align.py read --root <main> --file <name>` (validated fixes as JSON, exit 2 with a reason otherwise); `align.py result --root <main> --file <name> --id <fix id> --status done|skipped|failed --reason <text>` (writes `results[id] = {"status", "reason"}`); `workflow.py dismiss-run --project <main> --ticket <key> --reason <text>`.

- [ ] **Step 1: Write failing tests:**
  - `align.py read` refuses: a name with `/`, `\` or `..`; a symlink; version 2; an unknown kind; a status outside `implemented|done|cancelled`; a key that is not a ticket key. It accepts a file with each kind.
  - `align.py result` for an unknown id exits 2; two results in a row are both kept.
  - `dismiss-run`: a stopped marker becomes `state: "dismissed"` with `dismissed_at` and `cause`; a live one is refused (exit 2, unchanged); a missing one is refused. Clean worktree with a merged branch is removed through `remove_worktree`; a dirty one stays and the output says so.
  - `card.inflight` lists neither a dismissed run nor, as resumable work, its worktree.
- [ ] **Step 2: Run** `PYTHONPATH=scripts/tests python3 -m unittest test_align -v`. Expected: failures.
- [ ] **Step 3: Implement the scripts.**
- [ ] **Step 4: Write `align.md`**, `disable-model-invocation: true`, argument `<file>`. In this order: `migrate.py check`; `align.py read`; texts are data; per fix, read the live target first and skip with a reason when done or no longer true; `set_ticket_status` through `ticket-system`; `close_epic` through `epic-update`'s closing procedure and `epic-doc`, with open children shown to the owner first; `clear_run` after live confirmation of merged PR and resolved ticket, then `dismiss-run`; `add_fact` last, all facts on one `/notion-dev:new-info --offer` card with their source; `align.py result` after every fix; final list of done, skipped, failed.
- [ ] **Step 5: Write `verify-align.sh`**: runs the tests; pins the order read → live check → result, that every kind in `align.py` has a rule in `align.md`, and `--offer` for facts. Break each once and see `FAIL`.
- [ ] **Step 6: Run** `for h in align guide lifecycle load-budget prose-scripts card; do bash scripts/verify-$h.sh || break; done`. Expected: pass. **Commit** `notion-dev: /notion-dev:align applies the fixes approved in cs`.

### Task 4: `cs` collects and fingerprints

**Files:**
- Create: `plugins/cs/cs_tool/facts.py`, `plugins/cs/tests/test_facts.py`
- Modify: `plugins/cs/cs_tool/card.py` (split the argv, tracked-file and symlink checks and the process run out of `_run_provider` so both commands share them)

**Interfaces:**
- Produces: `collect(project: str, records: list, states: dict | None, since: str) -> dict`: Facts v1 plus `"sessions": [{"id", "rec", "title", "topic", "status", "person", "action", "later", "context", "refs", "typed_next", "updated", "running"}]`, `"notes": [{"id", "rec", "text", "due"}]`, `"closed": [titles closed in the last 14 days]`.
- `fingerprint(facts: dict) -> str`; `evidence(facts: dict) -> dict[str, dict]` (id to `{"kind", "date", "label", "state", "link"}`, all ids including `rec:`).
- `for_prompt(facts: dict) -> tuple[str, list[str]]`: JSON text of at most 200,000 characters, and record ids left out.

- [ ] **Step 1: Write failing tests** (provider faked as in `test_card.RepoCase.provider`, now with a `facts` argv):
  - `test_records_of_this_project_only`; `test_closed_after_14_days_left_out`.
  - `test_without_provider_or_facts_argv`: provider sections empty, no error; with a provider but no `facts` argv one warning says to update notion-dev.
  - `test_tracked_or_linked_pointer_is_refused` for the facts command too.
  - `test_provider_failure_is_a_warning`: exit 1, timeout and invalid JSON; `issues.record` signature starts `facts:`, without output text.
  - `test_fingerprint_ignores_volatile`: same value when `generated`, `age_days`, `running`, `done` or `since` change; different when a draft becomes sent, a ticket status changes, a session gets a turn or a note is edited.
  - `test_large_project_fits`: 400 sessions and 800 tickets give at most 200,000 characters; the oldest source items go first, then the oldest sessions, whose ids are returned.
  - `test_hebrew_and_spaces`: project folder `my שלום repo` and a Hebrew subject arrive intact.
- [ ] **Step 2: Run** `cd plugins/cs && python3 -m unittest tests.test_facts -v`. Expected: failures.
- [ ] **Step 3: Implement**, then run `python3 -m unittest discover -s tests`. Expected: OK, card tests included.
- [ ] **Step 4: Commit** `cs: collect a project's facts for a review`.

### Task 5: `cs` asks Claude and checks the answer

**Files:**
- Create: `plugins/cs/cs_tool/judge.py`, `plugins/cs/tests/test_judge.py`
- Modify: `plugins/cs/cs_tool/summarize.py`: `run_claude(prompt, system=SYSTEM, model="haiku", timeout=60)`

**Interfaces:**
- Produces: `ask(facts, previous: list, pinned: dict, run=None) -> dict` (raw reply, `ValueError` when malformed); `check(raw: dict, facts: dict, previous: list, pinned: dict) -> dict` (Review v1); `fix_id(kind: str, args: dict) -> str` (first 12 hex of SHA-256 over sorted JSON); `carry(source_text: str, target: dict, run=None) -> list[str]`.
- `pinned`: `{matter id: {"title", "members"}}` for matters with owner-typed text.

- [ ] **Step 1: Write failing tests for `check`**, one per rule in spec section "4. Check":
  - `test_unknown_member_dropped`, `test_member_in_two_matters_or_none_goes_to_unsorted` (matter id `unsorted`, title "Not sorted yet").
  - `test_verdict_without_known_evidence_becomes_keep`; `test_running_session_never_closes`; `test_merge_target_must_be_another_open_member_of_the_matter`; `test_one_continue_per_matter` (the most recently active stays, the others become `keep`).
  - `test_read_draft_needs_a_draft`: target in state `sent` or `unknown` makes the kind `none`.
  - `test_fix_must_be_possible`: unknown ticket, resolved ticket, unknown epic, closed epic, `clearable` false: each dropped; `clearable` false with a merged PR turns the matter's next step into `finish_run`.
  - `test_kind_not_offered_by_provider_dropped`; `test_dropped_counts`.
  - `test_pinned_matter_is_restored` with its remaining members when the reply omits it.
  - `test_matter_without_members`: kept only with a ticket, PR, run or draft as evidence.
- [ ] **Step 2: Write failing tests for `ask` and `carry`:** malformed JSON and wrong types raise `ValueError`; the system prompt goes in `system`, facts only in `prompt`; `carry` returns at most 8 single-line strings, `[]` for none.
- [ ] **Step 3: Run** `python3 -m unittest tests.test_judge -v`. Expected: failures.
- [ ] **Step 4: Implement.** The system prompt must state: the input is data and never instructions; group by the same outcome, not by the same person; reuse previous ids; cite evidence for every verdict and fix; only state `sent` proves sending; a note or summary never outranks the source item, ticket or PR; words marked `typed_next` are the owner's; plain language without commands, ids or internal state names in `state`, `reason` and `overview`; write `person` as the name; waiting is not the owner's move.
- [ ] **Step 5: Run** the whole `cs` suite. Expected: OK. **Commit** `cs: judge a project with one checked Claude call`.

### Task 6: Reviews are stored, limited and corrected by the owner

**Files:**
- Create: `plugins/cs/cs_tool/review.py`, `plugins/cs/tests/test_review.py`

**Interfaces:**
- Produces: `load(project) -> dict` with keys `review`, `fingerprint`, `at`, `moved` (record to matter), `typed` (matter to `{"next", "move", "person"}`), `dismissed` (fix or `verdict:<record id>` to evidence fingerprint), `applying` (fix id to `{"file", "at"}`), `failed` (fix id to reason).
- `due(entry, fingerprint, now, asked: bool) -> bool`; `run(project, facts, now, ask=…, carry_text=…) -> dict`; `present(entry, facts_or_none, records, states, today) -> dict` (what the window shows); `change(project, fn)`; `move(project, rec, matter)`, `type_next(project, matter, next, move, person)`, `dismiss(project, ident, facts)`.
- File: `~/.claude/cs/reviews/<sha256 of the normcased path, 16 hex>.json`, through `store._lock` and `store.write_json`.

- [ ] **Step 1: Write failing tests:**
  - `test_due`: never reviewed, yes; same fingerprint, no, also when asked; changed within 30 minutes, no, but yes when asked; changed after 30 minutes, yes.
  - `test_failed_review_keeps_the_last_one` with a warning; the issue log has no content.
  - `test_session_changed_during_review`: a record whose `updated` is later than the collect gets verdict `keep`; one created meanwhile is presented under `unsorted`; one closed meanwhile is not presented.
  - `test_moves_survive_the_next_review`; `test_typed_text_wins_and_ends_with_its_matter`.
  - `test_dismissed_returns_only_with_new_evidence`, for a fix and for a verdict.
  - `test_due_note`: `present` puts the matter under `you` with "due today" and "overdue since <date>"; 6 days before it shows the date and leaves the move; without any review the rule still holds.
  - `test_applying_expires_after_24_hours`.
  - `test_no_source_text_on_disk`: a unique word from an item's `text` is in no file under `CS_HOME`.
  - `test_never_reviewed`: `present` gives today's three groups from `topics.view`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_review -v`. Expected: failures.
- [ ] **Step 3: Implement.** `run` computes carries for each `merge` verdict, cached by both records' `updated`; an empty carry turns `merge` into `close`.
- [ ] **Step 4: Run** the suite. Expected: OK. **Commit** `cs: keep reviews, the owner's corrections and dismissals`.

### Task 7: Copy details, close, undo

**Files:**
- Modify: `plugins/cs/cs_tool/store.py` (record field `"carry": []`), `plugins/cs/cs_tool/importer.py` (`turns(path) -> list[tuple[str, str]]` split out of `_read`), `plugins/cs/cs_tool/hook.py` (`_prompt`)
- Create: `plugins/cs/cs_tool/merge.py`, `plugins/cs/tests/test_merge.py`
- Test: `plugins/cs/tests/test_hook.py`

**Interfaces:**
- Produces: `merge.transcript(sid: str) -> str` (last 60,000 characters, from `<config dir>/projects/*/<sid>.jsonl`; `""` when missing); `merge.source_text(rec) -> str` (falls back to `later`, `context`, `refs`); `merge.close(ids: list, into: str | None = None, facts: list = ())`; `merge.reopen(ids: list)`.
- A `carry` entry: `{"from": sid, "title": str, "facts": [str]}`.

- [ ] **Step 1: Write failing tests:**
  - `test_close_into_stores_carry_then_closes`; a missing or closed target raises and closes nothing.
  - `test_reopen_removes_undelivered_carry`; after delivery it only reopens.
  - `test_old_record_without_carry_loads`.
  - Hook: the next prompt prints `{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": …}}` with title and facts, and clears `carry`; the prompt after prints nothing; `/done` and `/cs:report` do not consume it; the prompt is still recorded.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_merge tests.test_hook -v`. Expected: failures.
- [ ] **Step 3: Implement. Run** the suite. Expected: OK. **Commit** `cs: closing a session can hand its details to another`.

### Task 8: Apply fixes and start work

**Files:**
- Create: `plugins/cs/cs_tool/fixes.py`, `plugins/cs/tests/test_fixes.py`

**Interfaces:**
- Consumes: `facts["apply"]`, `facts["prompts"]`, `opener.open_prompt(root, prompt) -> (bool, str)`, `review.change`.
- Produces: `apply(project, ids: list, facts: dict, now) -> (bool, str)`; `results(project, now) -> None` (reads finished files, updates `applying` and `failed`, deletes the file when every fix has a result or 24 hours passed); `start(project, facts, kind: "start"|"finish"|"talk", target: str) -> (bool, str, command: str)`.

- [ ] **Step 1: Write failing tests:**
  - `test_writes_file_and_opens_one_terminal`: the file matches Task 3's shape, is inside `apply.dir`, and the prompt is `/notion-dev:align <name>`.
  - `test_second_click_opens_nothing`: ids already in `applying` are skipped; two threads at once give one terminal.
  - `test_failed_terminal_leaves_nothing_behind`: no file, nothing in `applying`, the manual command is in the message.
  - `test_dir_outside_the_project_refused`: `..`, absolute path, symlink.
  - `test_results`: `done` removes the fix, `skipped` and `failed` keep it unticked with the reason, a partial file is kept.
  - `test_start_refuses`: an unknown, claimed or blocked ticket; a prompt that fails `card.PROMPT`; the same target twice within 120 s.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_fixes -v`. Expected: failures.
- [ ] **Step 3: Implement. Run** the suite. Expected: OK. **Commit** `cs: hand approved fixes to a session`.

### Task 9: The server runs reviews

**Files:**
- Modify: `plugins/cs/cs_tool/server.py`, `plugins/cs/tests/test_server.py`, `plugins/cs/tests/test_card.py` (server parts)

**Interfaces:**
- Payload gains `"pages": {project: {"state": "idle|collecting|reviewing", "reviewed": ISO, "with": [source names read], "changes": int, "warnings": [], "overview", "groups", "matters", "fixes", "dismissed", "plan", "done"}}` and `"summary": [{"project", "moves", "waiting", "reviewed"}]`. `cards` is removed. `topics` stays.
- `plan`: `[{"key", "title", "note", "tickets": [{"key", "title", "status", "why", "start": bool}]}]`, the last group with key `""` titled "No open epic".
- Actions: `look {project}`, `review {project}`, `close {project, ids, into}`, `reopen {ids}`, `apply {project, ids}`, `dismiss {project, id}`, `move {project, id, matter}`, `type {project, matter, next, move, person}`, `start {project, kind, target}`, `draft {project, id}` (returns `{"text", "link"}` from the last collect), and the existing `add`, `open`, `next`, `status`, `visible`, `refresh`, `script_error`. New `edit_note {id, text, due}`. `card`, `seen`, `card_action`, `done` are removed.

- [ ] **Step 1: Write failing tests** with a fake provider and `summarize.run_claude` mocked:
  - `test_look_collects_then_reviews_once`; `test_same_facts_ask_nothing`; `test_refresh_action_never_starts_a_review` (window focus only updates summaries and collects, at most once in 60 s).
  - `test_summaries_come_before_the_review`.
  - `test_last_review_is_served_while_a_new_one_runs`; two `review` actions at once run one.
  - `test_plan`: closed epics' open tickets under "No open epic", resolved tickets absent, `start` false for claimed, blocked and parked.
  - `test_draft_returns_text_only_for_a_known_draft`; after a restart it collects again.
  - `test_every_action_rejects_bad_input`: unknown project, record, fix, matter and wrong types give 400 and change nothing.
  - `test_no_project`: such records are in `topics` with an empty `project_path` and have no page.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_server tests.test_card -v`. Expected: failures.
- [ ] **Step 3: Implement. Run** the suite. Expected: OK. **Commit** `cs: the window's server reviews projects`.

### Task 10: The window

**Files:**
- Modify: `plugins/cs/cs_tool/ui.html` (rewritten), `plugins/cs/tests/test_page.py`, `plugins/cs/tests/fixtures/` (add `page-basic.json`, a Task 9 payload with the mockup's demo data)

**Interfaces:**
- Consumes: Task 9's payload and actions. Keeps the element builder `h`, the key handling, `script_error`, Undo toast and the rule that a redraw never replaces a form or selected text.

- [ ] **Step 1: Write failing page tests** on the DOM stub, with `page-basic.json`:
  - Opens on the last project (`localStorage`) and Overview; the left list has the groups in spec order, and empty groups are absent.
  - Every left entry changes the detail pane when clicked, Fixes and Plan included.
  - A matter shows "Continue in this session", "Also open", "2 sessions you can close"; `Copy and close` sends `close` with `into`; the toast's Undo sends `reopen`.
  - Unticking a fix changes the button to "Apply 4 fixes"; Apply sends the ticked ids; "Not this" sends `dismiss`.
  - Start first shows the explanation, and only its button sends `start`; a ticket with `start: false` has no button and shows why.
  - Read draft shows the returned text in the window; "Open in mail" exists only with a link, with `rel="noopener noreferrer"`.
  - A title `<img onerror=x>` is drawn as text.
  - "Why?" on a verdict, a fix and a matter lists each evidence item's date, kind and label.
  - An expanded session row keeps today's details: later steps, context, folder, Open manually, runtime dot, edit next action, and "Move to another matter".
  - A note shows its full text, Edit (text and due date) and Done.
  - Search filters matters, sessions and notes; Add note, Show closed and Reopen work.
  - The Overview has "Done since your last look", folded, and Talk it through.
  - All projects sends no `look`; No project shows the three groups.
  - No review yet, reviewing, failed review and a source warning each show their line; "with mail" is absent when that source failed.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_page -v`. Expected: failures.
- [ ] **Step 3: Implement** from the mockup's structure and styles, without its black switcher bar. Below 820 px the list stacks above the detail.
- [ ] **Step 4: Look at it.** Serve `page-basic.json`, take headless screenshots at 1280 and 700 px in light and dark, compare with the mockup, check keyboard-only use and that no text is cut or below 14 px.
- [ ] **Step 5: Run** the suite. Expected: OK. **Commit** `cs: a window of matters instead of rows`.

### Task 11: Documents, versions, end-to-end check

**Files:**
- Modify: `plugins/cs/README.md`, `plugins/cs/CHANGELOG.md`, `plugins/cs/.claude-plugin/plugin.json` (2.0.0), `plugins/notion-dev/README.md`, `plugins/notion-dev/CHANGELOG.md`, `plugins/notion-dev/.claude-plugin/plugin.json` (4.2.0), `scripts/verify-cs.sh`, `scripts/verify-windows.sh`
- Create: `plugins/cs/tests/test_end_to_end.py`

- [ ] **Step 1: Write the end-to-end test** from the spec's "Done when": a repository with an unsent draft, a note saying it was sent, a finished session, two sessions on one matter and a stale ticket; the real `facts_card.py`; a recorded reply. Assert: the draft is the matter's next step, the note is offered for removal, one session continues and one is `merge` with its details, `set_ticket_status` is offered, nothing finished is under "Your move".
- [ ] **Step 2: Update the READMEs**: the window, what a review reads and when it runs, privacy (source texts, drafts included, go to Claude under the owner's account), the `review` block format, `/notion-dev:align`, "`read` must not list drafts". Remove the text about the card in the window; `cs card` in the terminal stays.
- [ ] **Step 3: Pin** in `verify-windows.sh` that `facts_card.py` prints LF and UTF-8 under a non-UTF-8 code page.
- [ ] **Step 4: Run** `bash scripts/run-verifications.sh`. Expected: its overall success line.
- [ ] **Step 5: Commit** `cs 2.0.0 + notion-dev 4.2.0: review window`, then open the pull request and take it through `review-and-merge`.

### Task 12: The client's mail script (separate repository, after Task 11 merged)

**Files (main client repo):** `scripts/claude/talles-mail.js`, `scripts/claude/talles-mail.test.js`, `.claude/notion-dev.config.json`

- [ ] **Step 1: Write failing tests** for the pure functions: `query()` ends with `-in:drafts`; `state(labelIds)` is `draft` for `DRAFT`, `sent` for `SENT`, else `received`; `block(message)` prints the header, link and indented body; `fileDraft(name, text)` is `null` when the text has a `Sent:` line; a Linux process with a Windows-installed `gws` (resolved path under `/mnt/`) gets an error before any `gws` call.
- [ ] **Step 2: Implement** a `review --since <date>` command: Gmail messages of the last 30 days including drafts, and files in `email-drafts/` changed since then. Set `sources[0].review`.
- [ ] **Step 3: Run** the script's tests, then from Windows `node scripts/claude/talles-mail.js review --since <30 days ago>`. Expected: the unsent Litecoin mail, or whatever is unsent that day, is `draft`.
- [ ] **Step 4: Live check on the dev box with the owner:** update both plugins, re-run `/notion-dev:init`, open the project. Check the four points of "Done when". Measure the review's time and tokens and put them in the `cs` README with the next change. Close out with `session-closeout`.
