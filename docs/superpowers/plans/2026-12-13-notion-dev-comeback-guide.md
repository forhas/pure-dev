# notion-dev 3.5.0 comeback guide — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make coming back to a notion-dev repo (or starting one) a one-step affair: an offline
`carlos.py inflight` helper, a one-line session-start reminder, a Carlos who guides (why / run / who),
and a README that is a guide plus reference instead of a release log.

**Architecture:** `inflight` reads local run markers and `git worktree list`; the existing SessionStart
`due` hook reuses it for the reminder and stays silent in plugin-launched sessions (marked by a settings
`env` value that `coordinator.launch/resume` pass). Carlos's instructions and the README are rewritten;
a new standing harness keeps the command map in both in step with `commands/`.

**Tech Stack:** Python 3.8 standard library, Bash harnesses on `scripts/lib/assert.sh`, Markdown.

**Spec:** `docs/superpowers/specs/2026-12-13-notion-dev-comeback-guide-design.md`

## Global Constraints

- Work on branch `notion-dev-3.5-comeback-guide`; one PR; plugin version `3.5.0`; `CHANGELOG.md` entry.
- WSL 2 Ubuntu and Windows Git Bash, unchanged: no GNU-only flags (`date -d`, `readlink -f`, `stat -c`,
  `grep -P`, `sed -i`, `sort -V`, `base64 -w`); Python 3.8 standard library; LF output; child output
  decoded `encoding="utf-8"`.
- Every assertion from `scripts/lib/assert.sh`; anchors match exactly one line (`assert_count` when a
  repeat is deliberate); labels honoured by their regex; prove each new or re-pointed assertion fails
  against a broken file, **after committing** your work, then restore.
- Keep all 13 existing `agents/carlos.md` assertions in `scripts/verify-carlos.sh` passing; keep the
  README Python floor line that `verify-python-floor.sh` reads ("Python 3.8+").
- No existing README assertion is deleted to make room (spec §4 rule): current-behaviour claims stay
  in the README reference part; version-history claims move to `CHANGELOG.md` with their assertion.
- The reminder never touches the network; silent with no items, no notion-dev config,
  `NOTION_DEV_CARLOS_DUE=off`, a Carlos session, or `NOTION_DEV_LAUNCHED=1`.
- Carlos's authority table is unchanged in substance.
- Finish with `bash scripts/run-verifications.sh` green, then `review-and-merge` and `session-closeout`.

## Review Focus

1. **A marker file that is not JSON, or JSON that is not an object** (half-written by a killed run):
   `inflight` skips it and still reports the rest. → Task 1 test `test_unreadable_markers_are_skipped`.
2. **A repo with a config but whose `runs/` directory does not exist** (fresh repo after init): empty
   `items`, no exception, reminder silent. → Task 1 `test_no_runs_directory_is_empty`; Task 2
   `test_reminder_silent_when_nothing_in_flight`.
3. **The hook started from inside a ticket worktree** (a session opened in `<repo>-worktrees/...`):
   markers are read from the primary checkout, not the worktree. → Task 1
   `test_reads_the_primary_from_a_worktree`.
4. **A Windows path or a branch with characters outside `[A-Za-z0-9._/-]`** in `git worktree list`
   output: labels stay one line, no crash; paths printed with forward slashes. → Task 1
   `test_worktree_paths_are_forward_slashed`.
5. **More than 3 in-flight items**: the reminder names 3 and says `+N more`, still one line. → Task 2
   `test_reminder_is_one_line_and_names_at_most_three`.

---

### Task 1: `carlos.py inflight`

**Files:**
- Modify: `plugins/notion-dev/scripts/carlos.py` (new functions near `due_report`; parser entry in `main`)
- Test: `scripts/tests/test_carlos.py` (new `class InflightTests`)

**Interfaces:**
- Produces: `inflight(root: Path, now: datetime | None = None) -> dict` returning
  `{"items": [item, ...]}`, each item a dict with keys
  `kind` (`"ticket-run" | "epic-run" | "worktree" | "leftover-worktree"`), `label` (short, e.g. `"STO-42 stopped"`),
  `resume` (`str` or `None`), `note` (`str` or `None`), plus `ticket` / `epic` / `branch` / `path` /
  `state` / `phase` / `age_days` where they apply. Sorted: epic-run, ticket-run, worktree, leftover-worktree;
  inside a kind by key.
- Produces: `inflight_count(result: dict) -> int` — items whose kind is not `leftover-worktree`.
- CLI: `carlos.py inflight` prints the JSON (via `emit`), exit 0; resolves the root with `main_root(os.getcwd())`.

Routing rules (spec §1, exact):
- ticket marker `runs/<KEY>-<n>.json` (regex `[A-Za-z0-9_-]+-[0-9]+`, not `preflight-*`/`coordinator-*`)
  with `state` in `{running, stopped}`:
  - `state == "running"` and heartbeat age < 120 minutes → `resume: None`, `note: "running in another session"`;
  - ticket listed in the `launches` of an unfinished coordinator state (marker `coordinator-<epic>.json`
    with `state == "running"` or a `state_path` whose `status != "complete"`) → not emitted on its own;
    that epic's item gets it in a `tickets` list;
  - `phase` in `{"review", "record"}` → `resume: "/notion-dev:finalize <pr>"` when a result file under
    `.claude/notion-dev/results/` for that ticket carries an integer `pr` (newest by mtime), else
    `resume: "/notion-dev:finalize"` and `note: "PR for branch <branch>: look it up with gh pr list --head"`;
  - otherwise → `resume: "/notion-dev:ticket <KEY>-<n>"`.
- coordinator marker unfinished → `kind: epic-run`, `resume: "/notion-dev:run-epic <epic>"`; if its
  heartbeat is < 120 minutes and `state == "running"`, `resume: None`, `note: "running in session <id>; claude attach"`.
- `git worktree list --porcelain` entries under `<root.parent>/<root.name>-worktrees/` with branch
  `refs/heads/ticket/<KEY>-<n>-…`: no marker → `kind: worktree`, `resume: "/notion-dev:ticket <KEY>-<n>"`;
  marker `state == "complete"` → `kind: leftover-worktree`, `resume: None`, `note: "merged; worktree left behind"`;
  marker `running|stopped` → already covered, not emitted twice.
- Heartbeat parsing tolerates both `…Z` and `+00:00`; an unparsable heartbeat counts as stale.

- [ ] **Step 0: Branch.** `git checkout -b notion-dev-3.5-comeback-guide` (from clean `main`).
- [ ] **Step 1: Write failing tests** in `InflightTests` (fixture repos via the existing `make_repo`,
  markers written as JSON with `newline="\n"`; worktrees created with real `git worktree add`):
  - `test_stopped_ticket_resumes_with_ticket` → item `{"kind": "ticket-run", "resume": "/notion-dev:ticket STO-42"}`
  - `test_live_running_ticket_has_no_command` (heartbeat now) → `resume is None`, `"another session" in note`
  - `test_stale_running_ticket_resumes` (heartbeat 3 h old) → `/notion-dev:ticket STO-42`
  - `test_review_phase_resumes_with_finalize_and_pr` (result file `{"ticket": "STO-42", "pr": 17, ...}`) → `/notion-dev:finalize 17`
  - `test_review_phase_without_result_points_at_branch` → `/notion-dev:finalize`, `"gh pr list --head" in note`
  - `test_ticket_launched_by_epic_run_folds_under_it` → one `epic-run` item `/notion-dev:run-epic STO-67`, `tickets == ["STO-42"]`, no `ticket-run` item
  - `test_complete_marker_worktree_is_leftover` → `leftover-worktree`, `resume is None`; `inflight_count == 0`
  - `test_markerless_ticket_worktree_resumes` → `worktree`, `/notion-dev:ticket STO-50`
  - `test_preflight_and_complete_markers_are_ignored`
  - Review Focus: `test_unreadable_markers_are_skipped`, `test_no_runs_directory_is_empty`,
    `test_reads_the_primary_from_a_worktree`, `test_worktree_paths_are_forward_slashed`
- [ ] **Step 2:** `PYTHONPATH=scripts/tests python3 -m unittest test_carlos.InflightTests -v` → FAIL (`inflight` not defined).
- [ ] **Step 3:** Implement `inflight`, `inflight_count`, the CLI entry. Reuse `main_root`, `git`, and
  `workflow.local_dir` (import inside the function, as `coordinator.paths` does).
- [ ] **Step 4:** Same command → PASS; then `bash scripts/verify-carlos.sh` → all PASS.
- [ ] **Step 5: Commit** `feat(notion-dev): carlos.py inflight lists in-flight work with its resume command`.

### Task 2: Session-start reminder and launched-session silence

**Files:**
- Modify: `plugins/notion-dev/scripts/carlos.py` (`due`, `due_report`, new `render_inflight`)
- Modify: `plugins/notion-dev/scripts/coordinator.py:176-181` (`isolation_args` → settings for every launch/resume)
- Modify: `scripts/analysis/probe-background-sessions.sh` (new check, mode `env`)
- Modify: `scripts/tests/test_carlos.py`, `scripts/tests/test_coordinator.py:701-734`
- Modify: `scripts/verify-carlos.sh` (assert the reminder mentions `claude --agent notion-dev:carlos` in `carlos.py`)

**Interfaces:**
- Consumes: `inflight(root, now)`, `inflight_count(result)` from Task 1.
- Produces: `render_inflight(result: dict) -> str | None` — exactly
  `notion-dev: <n> item(s) in flight (<label>, <label>, <label>[, +<k> more]) — claude --agent notion-dev:carlos to catch up`
  (`item` when n == 1), `None` when `inflight_count == 0`.
- Produces: `coordinator.launch_settings(kind, phase) -> list[str]` replacing `isolation_args`: always
  `["--settings", json.dumps(obj)]` where `obj = {"env": {"NOTION_DEV_LAUNCHED": "1"}}`, plus
  `"worktree": {"bgIsolation": "none"}` under the existing unlock rule. Same call sites (`launch`, `resume`).

`due` behaviour, in order: `NOTION_DEV_CARLOS_DUE=off` or `NOTION_DEV_LAUNCHED=1` (read from `env`)
→ `None`; Carlos session → today's behaviour (tool line + due follow-ups), no reminder line; root
without `.claude/notion-dev.config.json` → `None`; otherwise combine the follow-ups text (only if opted
in, as today) and `render_inflight` into one `systemMessage` and one `additionalContext` with the
existing "Mention these to the user when relevant; do not act on them unasked." rider.

- [ ] **Step 1: Failing tests** in `DueTests`:
  - `test_reminder_names_items_and_how_to_start_carlos` (config without `carlos` block, one stopped marker) → `systemMessage` contains `1 item in flight` and `claude --agent notion-dev:carlos`
  - `test_reminder_silent_when_nothing_in_flight` (config, no runs) → `None`
  - `test_reminder_silent_without_notion_dev_config`
  - `test_reminder_silent_when_launched_or_switched_off` (`env={"NOTION_DEV_LAUNCHED": "1"}` and `{"NOTION_DEV_CARLOS_DUE": "off"}`) → `None`, also with follow-ups due
  - `test_carlos_session_gets_no_reminder_line`
  - `test_reminder_and_followups_share_one_message` (opted in, set up, follow-up due, one marker)
  - Review Focus: `test_reminder_is_one_line_and_names_at_most_three` (5 markers → `+2 more`, no `\n` in the reminder line)
  - In `test_coordinator.py`, update the three isolation tests: every launch/resume carries settings
    with `env == {"NOTION_DEV_LAUNCHED": "1"}`; only record/new-info/followup also carry `worktree.bgIsolation == "none"`.
- [ ] **Step 2:** `PYTHONPATH=scripts/tests python3 -m unittest test_carlos test_coordinator -v` → the new/updated tests FAIL.
- [ ] **Step 3:** Implement `render_inflight`, the new `due` order, `launch_settings`.
- [ ] **Step 4:** Same command → PASS; `bash scripts/verify-carlos.sh && bash scripts/verify-coordinator.sh` → all PASS.
- [ ] **Step 5: Probe.** Add check 13 to `probe-background-sessions.sh` (run with `env`): the probe
  plugin gains a `SessionStart` hook that writes `${NOTION_DEV_LAUNCHED:-unset}` to
  `notion-dev-probe-<tok>-env.txt`; launch `--bg` with `--settings '{"env": {"NOTION_DEV_LAUNCHED": "1"}}'`;
  PASS when the file reads `1`. Also a control launch without settings → `unset`. Run it on WSL:
  `bash scripts/analysis/probe-background-sessions.sh <trusted primary checkout> env`.
  **If check 13 fails, stop and report** (spec: no fallback guessing). Record the WSL result and the
  Claude Code version in the probe's header comment; the Windows Git Bash run is the owner's — leave
  the PR description stating it as pending with the exact command.
- [ ] **Step 6: Commit** `feat(notion-dev): session-start reminder for in-flight work, silent in launched sessions`.

### Task 3: Carlos guides

**Files:**
- Modify: `plugins/notion-dev/agents/carlos.md` (frontmatter `description` + body)
- Modify: `scripts/verify-carlos.sh` (new assertions)

**Interfaces:**
- Consumes: `<tool> inflight` (Task 1) — same `<tool>` convention as the existing state commands.
- Produces: a `## Command map` section: a table with one row per `/notion-dev:<name>` for every file in
  `plugins/notion-dev/commands/` plus a row for `claude --agent notion-dev:carlos`; each row "use when" in
  one line. Task 4's invariant parses rows matching `^\| \`/notion-dev:[a-z-]+`.

Content changes (spec §3, exact):
- §1 start of run: after `state pull`, run `<tool> inflight`.
- Without a `carlos` block: still read git, GitHub, the Notion ticket database, epic briefs and
  `inflight`; name what the block would add (extra sources, priority order, drafts) instead of stopping.
- New-repo mode: no `.claude/notion-dev.config.json` → setup steps in order: prerequisites,
  `/notion-dev:init`, optionally the `carlos` block and `<tool> state setup`, first `/notion-dev:create-task`;
  point at the plugin README.
- Report: add `IN FLIGHT` (each item with its resume command or note; leftover worktrees as "you: clean up")
  and `BLOCKED ON YOU`; empty sections omitted. Full report triggers: asked; last full report > 7 days;
  any report > 7 days; no state. Full ≈ 30 lines, incremental ≈ 20. Cursor names unchanged.
- NEXT line format, literally: `1. <action> — why: <reason> — run: <command> — who: me | you | me, on your yes [rec]`;
  "me" only for the authority table's Freely column.
- "How do I…?": answer from the command map, exact command plus one line of why.
- At most one proactive capability hint per report beyond NEXT (examples: interrupted run with open PR →
  `finalize`; fact in a source → `new-info`; several ready tickets in one epic → `run-epic --parallel`).
- Frontmatter `description`: add "catch me up after a break", "how do I … with notion-dev", "set up a new repo".

- [ ] **Step 1: Failing assertions** in `verify-carlos.sh` (all `assert_present` over `$AG` unless noted):
  - "a run starts with \`inflight\`" → `` `<tool> inflight` ``
  - "every NEXT line carries why, run and who" → `— why: .* — run: .* — who: `
  - "the report has an IN FLIGHT section" → `^IN FLIGHT$`
  - "the report has a BLOCKED ON YOU section" → `^BLOCKED ON YOU$`
  - "a new repo is pointed at \`/notion-dev:init\`" → the one new-repo-mode line naming `/notion-dev:init`
  - "a break of 7 days triggers a full report" → shortest distinctive fragment of that rule
  - "the command map is a section" → `^## Command map$`
- [ ] **Step 2:** `bash scripts/verify-carlos.sh` → the new assertions FAIL, the 13 old ones PASS.
- [ ] **Step 3:** Rewrite `carlos.md` per the content list, keeping each of the 13 pinned lines' matched fragment.
- [ ] **Step 4:** `bash scripts/verify-carlos.sh` → all PASS.
- [ ] **Step 5: Commit**, then mutation-test each new assertion (break the line, `FAIL`, `git checkout -- plugins/notion-dev/agents/carlos.md`).

### Task 4: README as guide + reference, history to CHANGELOG, command-map invariant

**Files:**
- Modify: `plugins/notion-dev/README.md` (rewrite), `plugins/notion-dev/CHANGELOG.md` (receive history)
- Create: `scripts/verify-guide.sh`
- Modify: every harness with a README assertion that moves or is re-worded: `verify-continuous-execution.sh`,
  `verify-knowledge.sh`, `verify-spec-sources.sh`, `verify-new-info.sh`, `verify-epic-doc.sh`,
  `verify-coordinator.sh`, `verify-windows.sh`, `verify-completeness.sh`, `verify-convergence.sh`,
  `verify-retirement.sh`, `verify-parallel.sh`, `verify-python-floor.sh` (only those actually affected)

**Interfaces:**
- Consumes: Task 3's `## Command map` row shape.
- Produces: README heading `## Which command when` holding a table whose rows match `^\| .* \| \`/notion-dev:[a-z-]+`.

README order and budget (spec §4): guide sections 1–6 ≈ 150 lines — What it is; Coming back after a
break; Starting a repo (prerequisites table keeping "Python 3.8+", install, init, optional Carlos setup,
first ticket); Which command when; Carlos; Common scenarios (new repo, coming back, drive an epic,
something changed). Then `## Reference` (configuration keys, ticket database, epics and the brief,
knowledge bundle, `--non-interactive` and the stop guard, issue log, `specSources`, layout) and
`## More` (`CHANGELOG.md`, `references/`, the schema). Drop "Phase-2 seams"; move "Upgrading from 1.x"
and "Upgrading to 0.13.0" to `CHANGELOG.md` under their versions.

`verify-guide.sh` (standing invariant; source `scripts/lib/assert.sh` only):
- for each `plugins/notion-dev/commands/<name>.md`: `assert_count` of `` `/notion-dev:<name>` `` rows = 1
  inside the README `## Which command when` region and = 1 inside the carlos.md `## Command map` region;
- reverse: every `/notion-dev:<x>` row in either region has `commands/<x>.md` (fail naming the stray);
- fails on an empty command set (no `commands/*.md` found).

- [ ] **Step 1: Inventory.** `grep -n 'notion-dev/README\|\$README\|README' scripts/verify-*.sh` and list
  every README assertion with its fragment; classify each as current-behaviour (stays in README
  reference) or history (moves to CHANGELOG). Keep the list in the PR body.
- [ ] **Step 2:** Write `verify-guide.sh`; run it → FAIL (no `## Which command when` yet).
- [ ] **Step 3:** Rewrite the README and move history to `CHANGELOG.md`, keeping each current-behaviour
  fragment where the sentence survives.
- [ ] **Step 4:** `bash scripts/run-verifications.sh`; for each failing README assertion re-point it at
  the new shortest distinctive fragment (README or CHANGELOG, per Step 1), never deleting one. Repeat
  until green.
- [ ] **Step 5: Commit**, then mutation-test `verify-guide.sh` (remove a row from each table, add a
  stray row, rename a command file in a scratch copy) and every re-pointed assertion; restore each time.

### Task 5: Release wiring

**Files:**
- Modify: `README.md` (repo root: notion-dev row — drop "dual build flows (feature-dev / superpowers)",
  name epics/run-epic and Carlos)
- Modify: `plugins/notion-dev/.claude-plugin/plugin.json` (`version: "3.5.0"`; description mentions epics and Carlos)
- Modify: `plugins/notion-dev/CHANGELOG.md` (`## 3.5.0` entry: inflight, reminder + launched-session
  silence, Carlos guidance, README restructure)
- Add: the spec and this plan (already in `docs/superpowers/`)

- [ ] **Step 1:** Edits above.
- [ ] **Step 2:** `bash scripts/run-verifications.sh` → overall success line.
- [ ] **Step 3: Commit** `notion-dev 3.5.0: comeback guide — inflight, reminder, guiding Carlos, README restructure`.
- [ ] **Step 4:** Open the PR (body: scope, README-assertion inventory, probe results WSL / Windows pending
  with the exact command), then `review-and-merge`, then `session-closeout`.
