# new-info from any session (`--offer` / `--apply`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claude can record a fact from any interactive session on one card and one owner `yes`, enforced in code, with Carlos's facts checked before they are proposed.

**Architecture:** A new stdlib script `scripts/offer.py` owns the card lifecycle (proposed → confirmed → applied), the plain-yes rule, per-brief staleness, and the Skill-call guard. A new hook script feeds it the owner's latest prompt (`UserPromptSubmit`) and guards `notion-dev:new-info` Skill calls (`PreToolUse`). `commands/new-info.md` loses `disable-model-invocation`, and its `--offer` / `--apply` procedure lives in a new `references/offer.md`; the apply reuses new-info's existing Apply path from the primary checkout unchanged.

**Tech Stack:** Python 3.8+ stdlib, bash (Git Bash on Windows), Markdown instructions, `scripts/lib/assert.sh` harnesses, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-24-new-info-in-session-design.md`

## Global Constraints

- Every command works unchanged from WSL 2 Ubuntu and Windows-native Claude Code (Git Bash). No `date -d`, `readlink -f`, `stat -c`, `grep -P`, `sed -i`, `sort -V`, `base64 -w` in shipped code.
- `python3` in instructions stands for the `knowledge.python` config key; hooks probe `python3`, `python`, `py -3` by running them, exactly as `hooks/carlos-hook.sh` does.
- Script output is UTF-8 and LF (`stream.reconfigure(encoding="utf-8", newline="\n")`); child output decoded `encoding="utf-8"`.
- Session state lives under `<primary>/.claude/notion-dev/` (created by `workflow.local_dir`, self-ignored with `*`), never tracked.
- Harness assertions come only from `scripts/lib/assert.sh`; every new assertion is proven to fail once (break, see FAIL, restore) after the work is committed.
- `commands/next-task.md`, `commands/knowledge.md`, `commands/run-epic.md` keep `disable-model-invocation: true`.
- Plain-yes list, verbatim: `yes`, `y`, `ok`, `okay`, `confirm`, `approve`, `apply`, `go ahead`, `do it`, optional trailing ` please`, optional trailing `.`/`!`, case-insensitive, whole trimmed message.
- Version: `plugins/notion-dev/.claude-plugin/plugin.json` 3.5.2 → **3.6.0**, once.
- One pull request for the whole plan.

## Review Focus

1. The owner answers `yes` to a *different* question asked after a card was shown → that yes must not confirm the card. Rule: any later question to the owner discards pending cards first (`offer.py discard`); pinned in Task 1 (`test_discarded_card_cannot_confirm`) and Task 3 (offer.md assertion).
2. Two sessions in one repo → a prompt recorded in session B never confirms session A's card (Task 1 `test_other_session_prompt_does_not_confirm`).
3. Args the guard cannot parse (unbalanced quote, a fact containing `--apply`) → blocked with a reason, never a crash and never a pass (Task 2 `test_unparseable_args_block`, `test_fact_text_flag_does_not_count`).
4. The prompt hook never ran (no Python found, Windows Store alias) → `confirm` fails with `no prompt recorded`, the card stays, nothing is written (Task 1 `test_missing_prompt_record_fails`).
5. The primary is on a detached HEAD when an apply starts → the run restores that exact sha at the end (Task 3 offer.md assertion on the restore step naming both forms).

---

### Task 0: Branch and commit the design

- [ ] **Step 1:** `git checkout -b notion-dev-3.6-new-info-offer`
- [ ] **Step 2:** `git add docs/superpowers/specs/2026-12-24-new-info-in-session-design.md docs/superpowers/plans/2026-12-24-new-info-offer.md && git commit -m "docs: new-info from any session — design and plan"` (end the message with the session's `Claude-Session:` attribution line).

---

### Task 1: `scripts/offer.py` — the card lifecycle

**Files:**
- Create: `plugins/notion-dev/scripts/offer.py`
- Test: `scripts/tests/test_offer.py`

**Interfaces:**
- Consumes: `workflow.local_dir(root) -> Path`, `workflow.primary(project) -> Path`, `runtime.Runtime(path)`, `runtime.digest(path)`, `runtime.require`, `runtime.Invalid`, `facts.VERDICTS`.
- Produces (module functions; `root` is the primary checkout `Path`, `session` the Claude session id string, `at` an ISO-8601 UTC string from `now()`):
  - `now() -> str` — `datetime.now(timezone.utc).isoformat()`.
  - `offers_dir(root, session) -> Path` — `local_dir(root)/"offers"/<session with [^A-Za-z0-9._-] → _>`, created.
  - `record_prompt(root, session, prompt: str, at: str) -> None` — atomically writes `last-prompt.json` `{"prompt", "at"}` (last prompt only).
  - `is_plain_yes(text: str) -> bool` — the Global Constraints list.
  - `make_card(root, session, offer: dict, at: str) -> dict` — validates, writes `card-<id>.json`, returns `{"card": <id>, "path": str, "text": render(card)}`. `<id>` = `offer-<YYYYmmddTHHMMSSZ>-<4 hex>`.
  - `render(card: dict) -> str` — the card text (format below).
  - `confirm(root, session, card_id) -> (bool, str)` — the §3 rules; on pass sets `state: "confirmed"`.
  - `apply_begin(root, session, card_id) -> dict` — the card; requires `state == "confirmed"`.
  - `apply_end(root, session, card_id, outcome) -> dict` — `outcome` ∈ `applied` (state `applied`), `waiting` (stays `confirmed`), `stale` and `discarded` (state `discarded`).
  - `discard(root, session) -> int` — every `proposed`/`confirmed` card of the session → `discarded`; returns the count.
  - `stale_epics(root, card, branch) -> list[str]` — epics whose `git rev-parse origin/<branch>:<brief>` differs from the card's `blob` (a missing brief on origin counts as stale only when the card's blob is non-empty).
  - `verdicts(state_path, worker) -> list[dict]` — the accepted fact-check's `[{"id","verdict","source","narrowed","citation"}]`; refuses an unaccepted or terminated worker, as `workflow.fact_route` does.
  - CLI: `offer.py card --input <offer.json>`, `confirm --card <id>`, `apply-begin --card <id>`, `apply-end --card <id> --outcome <o>`, `discard`, `stale --card <id> [--branch <b>]`, `verdicts --state <s> --worker <w>`, `record-prompt` (hook payload on stdin), `guard` (Task 2). Session from `--session` or `NOTION_DEV_SESSION_ID`; root from `workflow.primary(os.getcwd())`. JSON on stdout; `Invalid` → `{"error": …}` on stderr, exit 2 (carlos.py's `__main__` pattern).

`offer.json` (input to `card`):

```json
{"dirty": false,
 "facts": [{"id": "F1", "fact": "<as it will be written>", "source": "you",
            "check": null,
            "epics": [{"epic": "STO-306", "brief": "knowledge/epic/STO-306-x.md", "blob": "<git blob id>",
                       "change": "<one line>", "diff": "<the accepted proposal, verbatim>"}],
            "bundle": "yes"}]}
```

Validation (`require`): ids unique; `fact` one non-empty line; `source == "you"` ⇔ `check is None`; a pointer source needs `check.verdict` ∈ `facts.VERDICTS` and a non-empty `check.citation`; `unsupported` ⇒ `epics == []` and `bundle == "no"`; `bundle` ∈ `yes`/`bundle-only`/`no`; each epic matches `facts.EPIC_KEY` and carries non-empty `brief`, `change`, `diff`. The card file adds `id`, `session`, `created`, `state: "proposed"`, `digest` (sha256 of `json.dumps(facts, sort_keys=True)`).

Card text (`render`), exact shape:

```
Record <n> fact(s)?
1. <fact>
   source: you, this session | <pointer> — checked: <verdict>
   <EPIC> brief: <change>
   bundle: yes | bundle-only
2. not recorded: <fact> — <citation>
Reply yes to record <them|it>, or no and what to change.
```

plus, when `dirty`, a last line: `Your checkout has uncommitted changes: I'll record this after you commit.` The count `<n>` and the reply line count only recordable facts.

- [ ] **Step 1: Write the failing tests** in `scripts/tests/test_offer.py` (temp git repo with an `origin` bare remote, as `test_carlos.make_repo` builds one; call the module directly):
  - `test_plain_yes_accepts` — each of `yes`, `Y`, `ok.`, `Okay!`, `go ahead`, `do it please`, `  yes  ` → `True`.
  - `test_plain_yes_rejects` — `yes but drop STO-12`, `yes, and`, `no`, `hmm`, `yess`, `` → `False`.
  - `test_card_renders_owner_and_checked_facts` — an offer with one `you` fact and one `supported` pointer fact renders the lines above, `Record 2 facts?`.
  - `test_unsupported_fact_listed_not_counted` — one `unsupported` fact → `not recorded: … — <citation>` line and `Record 1 fact?`.
  - `test_pointer_source_requires_check` and `test_you_source_rejects_check` → `Invalid`.
  - `test_prompt_before_card_fails` — prompt recorded at t0, card at t1 → `confirm` is `(False, …"no answer after the card"…)`.
  - `test_yes_after_card_confirms` — card t0, `record_prompt("yes", t1)` → `(True, …)`, state `confirmed`.
  - `test_not_plain_yes_fails` — `yes but drop STO-12` after the card → `False`, state stays `proposed`.
  - `test_missing_prompt_record_fails` — no `last-prompt.json` → `(False, …"no prompt recorded"…)`.
  - `test_digest_mismatch_fails` — edit the card file's `facts` → `False`.
  - `test_confirmed_card_skips_prompt_rules` — confirm once, then record `"later"` → `confirm` still `True` (the waiting case).
  - `test_applied_card_refused` — `apply_end(…, "applied")` → `confirm` and `apply_begin` refuse.
  - `test_apply_begin_requires_confirmed` — a `proposed` card → `Invalid`.
  - `test_discarded_card_cannot_confirm` — `discard` then `yes` → `False`.
  - `test_other_session_prompt_does_not_confirm` — card in session A, `yes` recorded in session B → A's `confirm` `False`.
  - `test_stale_epics_per_brief` — push a commit changing brief X only → `stale_epics` names X's epic and not Y's.
  - `test_verdicts_from_accepted_check` — build a runtime state with `Runtime.init(run="offer-x", ticket="offer")`, prepare/accept a `fact-check` worker the way `test_fact_routing` does → `verdicts` returns its rows; an unaccepted worker → `Invalid`. (This also proves a session-scoped run needs no ticket key.)
- [ ] **Step 2:** Run `PYTHONPATH=scripts/tests python3 -m unittest test_offer` — expected: errors, `No module named 'offer'`.
- [ ] **Step 3:** Implement `plugins/notion-dev/scripts/offer.py` per the Interfaces. Write files with `runtime`'s atomic write helper if it exports one, else temp file + `os.replace`; compare timestamps by `datetime.fromisoformat`.
- [ ] **Step 4:** Run the same command — expected: all pass.
- [ ] **Step 5:** Commit: `git add plugins/notion-dev/scripts/offer.py scripts/tests/test_offer.py && git commit -m "notion-dev: offer.py — card, plain yes, confirm, staleness"`.

---

### Task 2: The guard and the hooks

**Files:**
- Modify: `plugins/notion-dev/scripts/offer.py` (add `guard`)
- Create: `plugins/notion-dev/hooks/new-info-hook.sh`
- Modify: `plugins/notion-dev/hooks/hooks.json`
- Modify: `scripts/verify-windows.sh`
- Create: `scripts/analysis/probe-new-info-hooks.sh`
- Test: `scripts/tests/test_offer.py`

**Interfaces:**
- Consumes: Task 1's `confirm`; `carlos.is_carlos(agent_type) -> bool`.
- Produces: `guard(payload: dict, env: Mapping) -> (bool block, str reason)`; CLI `offer.py guard` (stdin payload; block → reason on stderr, exit 2) and `offer.py record-prompt` (stdin payload; always exit 0, **prints nothing** — `UserPromptSubmit` stdout enters the model's context).

`guard` rules, in order:
1. Allow unless `tool_name == "Skill"` and `tool_input.skill` ∈ {`notion-dev:new-info`, `new-info`}.
2. Block for a Carlos session (`is_carlos(payload["agent_type"])`): "Carlos records a fact by launching new-info (agents/carlos.md §8), never through --offer."
3. Block when `env["NOTION_DEV_LAUNCHED"] == "1"`, or a `<root>/.claude/notion-dev/runs/*.json` marker has `state == "running"` and `claude_session == payload["session_id"]`: name the path to use instead (the ticket run's fact routing, or the typed command).
4. Tokenize `tool_input.args` with `shlex.split` (`ValueError` → block "could not read the arguments"). A flag is a whole token, so a flag word inside a quoted fact never counts.
5. `--offer` present → block if any of `--non-interactive`, `--route`, `--spec-drift`, `--apply`, `--pr` is also present; else allow.
6. `--apply` present → tokens must be exactly `["--apply", <card>]`; allow only when `confirm(root, session, card)` passes; otherwise block with its reason plus "show the card and wait for a plain yes".
7. Otherwise block: "A model-started new-info passes --offer (references/offer.md)."
Any unexpected exception after rule 1 → block with the exception text (fail closed for new-info Skill calls only).

`new-info-hook.sh <prompt|guard>`: carlos-hook.sh's interpreter probe, then `exec "$candidate" "${args[@]}" "$script" "$mode"` with `script=…/scripts/offer.py` and mode `record-prompt` for `prompt`. No interpreter → exit 0.

`hooks.json` additions: under `PreToolUse` a second entry `{"matcher": "Skill", "hooks": [{"type": "command", "command": "bash \"${CLAUDE_PLUGIN_ROOT}/hooks/new-info-hook.sh\" guard", "timeout": 10}]}`; a new `UserPromptSubmit` entry with the same shape running `new-info-hook.sh prompt`. Update the top-level `description` to mention both.

- [ ] **Step 1: Write the failing tests** (`GuardTests` in `test_offer.py`; payloads as dicts, `env` as dicts):
  - `test_other_tools_and_skills_allowed` — `Write`, and `Skill` with `superpowers:brainstorming` → not blocked.
  - `test_offer_allowed_interactive` — `{"skill": "notion-dev:new-info", "args": "\"Tomer is PM\" --source you --offer"}` → allowed.
  - `test_bare_call_blocks` — args `"Tomer is PM"` → blocked, reason names `--offer`.
  - `test_offer_with_rejected_flag_blocks` — each of `--route x`, `--non-interactive`, `--pr`, `--spec-drift`, `--apply c` with `--offer` → blocked.
  - `test_fact_text_flag_does_not_count` — args `"\"the flag --apply was removed\" --source you --offer"` → allowed.
  - `test_unparseable_args_block` — args `"\"unbalanced --offer"` → blocked, reason contains `could not read`.
  - `test_launched_session_blocks` — env `NOTION_DEV_LAUNCHED=1` → blocked.
  - `test_live_run_marker_blocks` — a `runs/X-1.json` with `state: running` and this `claude_session` → blocked; with `state: complete` → allowed.
  - `test_carlos_blocks` — `agent_type: "notion-dev:carlos"` → blocked.
  - `test_apply_requires_confirmation` — `--apply <card>` with no yes → blocked; after `record_prompt("yes")` → allowed and the card is `confirmed`.
  - `test_record_prompt_cli_silent` — run `offer.py record-prompt` with a payload on stdin → exit 0, empty stdout, `last-prompt.json` written; with malformed stdin → exit 0, nothing written.
  - `test_hook_script_runs_guard` — run `bash plugins/notion-dev/hooks/new-info-hook.sh guard` with a bare-call payload → exit 2 and the reason on stderr.
- [ ] **Step 2:** Run `PYTHONPATH=scripts/tests python3 -m unittest test_offer` — expected: the new tests fail (`guard` undefined / missing hook file).
- [ ] **Step 3:** Implement `guard`, the two CLI modes, `new-info-hook.sh`, and the `hooks.json` entries.
- [ ] **Step 4:** Run the tests — expected: all pass. Run `bash scripts/verify-stop-guard.sh && bash scripts/verify-carlos.sh` — expected: pass (their `hooks.json` assertions still hold).
- [ ] **Step 5: Windows pins** in `scripts/verify-windows.sh`, beside the existing `carlos-hook.sh` checks: `assert_has` that `new-info-hook.sh` probes `python3 python py` by running each, that it `exit 0`s with no interpreter, and that both `hooks.json` entries invoke it through `bash `; `assert_has` that `offer.py` reconfigures stdio to `newline="\n"`. Run `bash scripts/verify-windows.sh` — expected: pass.
- [ ] **Step 6: Probe script** `scripts/analysis/probe-new-info-hooks.sh`: installs a scratch plugin with one command and logging `PreToolUse:Skill` and `UserPromptSubmit` hooks into a temp dir, runs `claude -p` to invoke the command through the Skill tool, and prints `tool_input.skill`, `tool_input.args`, the `prompt` field, and `agent_type` when run with `--agent`. Run it on WSL; record the three values in the design doc's **Measured** section.
- [ ] **Step 7:** Commit: `git add -A plugins/notion-dev/scripts/offer.py plugins/notion-dev/hooks scripts/tests/test_offer.py scripts/verify-windows.sh scripts/analysis/probe-new-info-hooks.sh docs/superpowers/specs && git commit -m "notion-dev: guard new-info Skill calls; record the owner's latest prompt"`.

---

### Task 3: The instructions — new-info opens, `references/offer.md`

**Files:**
- Modify: `plugins/notion-dev/commands/new-info.md` (frontmatter, opening paragraph, Args, one pointer)
- Create: `plugins/notion-dev/references/offer.md`
- Modify: `plugins/notion-dev/references/fact-routing.md:3-8`
- Modify: `plugins/notion-dev/references/record.md` (Cross-epic facts paragraph, ~line 203)
- Modify: `scripts/verify-new-info.sh:48-49,275-276`
- Create: `scripts/verify-offer.sh`

**Interfaces:**
- Consumes: Task 1–2 CLI (`offer.py card|confirm|apply-begin|apply-end|discard|stale|verdicts`), `runtime.py init --run <offer id> --ticket offer`, `runtime.py prepare --role fact-check`, `notion-dev:fact-checker`, new-info's `## Scope`, `### Read`, `### Propose`, `### Apply`, `### Notion epic`, `### Tickets`, `## Bundle only`, `## Report`.
- Produces: the `--offer` / `--apply <card>` contract other tasks cite.

`new-info.md` changes:
- Delete `disable-model-invocation: true`.
- `description`: one sentence that (a) says when to use it — the owner or this session established a fact that changes an epic brief or the knowledge bundle (a deployment, decision, reply, role change); (b) offer it at a stopping point, never mid-task, all pending facts on one card; (c) a model-started run passes `--offer`, resumes with `--apply <card>`.
- `argument-hint` / Args: add `"<information>" --source <you|pointer> [--epic <id>]… … --offer` and `--apply <card>`.
- Opening paragraph: replace "user-invoked only …" with the four paths (typed; `--offer` then a guarded `--apply` in an interactive session; `--route` from a ticket record; a Carlos or run-epic background launch), keeping the reach/provenance reasons.
- One line in Flag parsing: `--offer` / `--apply <card>`: read `${CLAUDE_PLUGIN_ROOT}/references/offer.md` only for these and follow it. (A conditional sentence, so the record phase's load chain does not count it.)

`references/offer.md` sections, in this order (each a short paragraph or numbered list):
1. **When to offer** — gather facts silently; offer at a stopping point (a task finished, before the session would end) or when asked; one card for every pending fact; a fact must change a brief or the bundle; never infer a human decision (a human-sourced fact not heard from the owner needs a pointer); never re-offer a fact declined this session; **before asking the owner any other question, run `offer.py discard`**.
2. **`--offer`** — preconditions are new-info's minus the clean-tree rule; refusals the guard already enforces are not repeated. Steps: (a) pointer-sourced facts → `facts.json` in fact-routing's format → `runtime.py --state "$RUNTIME_STATE" init --run <offer id> --ticket offer` with `RUNTIME_STATE=$REPO_ROOT/.claude/notion-dev/runtime/<offer id>/state.json` → `prepare --role fact-check` → dispatch `notion-dev:fact-checker` under fact-routing step 2's contract → `attach`, `workflow.py await-worker`, `runtime.py accept` → `offer.py verdicts`; a check that cannot finish drops the pointer facts with the cause; (b) per fact in order, new-info's Scope, Read and Propose — read-only, no Gate, no Apply — a later fact judged against the earlier proposals; record each brief's blob with `git -C "$REPO_ROOT" rev-parse origin/<epicBranch>:<brief path>`; (c) write `offer.json` (Task 1 schema; `dirty` from new-info's clean-tree rule) → `offer.py card --input offer.json` → show its `text` verbatim and end the turn.
3. **`--apply <card>`** — numbered, in this order: `offer.py apply-begin --card <card>`; new-info's clean-tree rule → when dirty: `offer.py apply-end --card <card> --outcome waiting`, one line to the owner ("I'll record it after you commit"), stop — retry `--apply` at the next stopping point, no new card; record the primary's ref (`git -C "$REPO_ROOT" branch --show-current`, else `git -C "$REPO_ROOT" rev-parse HEAD` for a detached HEAD); per fact, per epic: `offer.py stale --card <card>` → a stale epic stops the loop: `apply-end --outcome stale`, report what landed, re-run `--offer` for the rest; else new-info's `### Apply` with the card's `diff` as the accepted proposal and the Gate counted answered, then `### Notion epic`, `### Tickets`, and `capture --fact` / `## Bundle only` as new-info does; after the last release, on every path, `git -C "$REPO_ROOT" checkout <recorded ref>` when HEAD differs (`--detach <sha>` for the detached form); `offer.py apply-end --card <card> --outcome applied`; new-info's `## Report` and result write.
4. **Replies** — a plain yes → `--apply`; `no` → `offer.py discard`; anything else → a correction: `--offer` again with the corrected facts, new card.

`fact-routing.md:5-8`: replace the "keeps `disable-model-invocation: true`, so the Skill tool refuses it in every session" sentence with: this is the only path by which a **ticket run** routes a fact; never invoke `/notion-dev:new-info` through the Skill tool from a ticket run (the guard refuses it while the run's marker is live); never read `commands/new-info.md` to route a fact from anywhere but step 4.

`record.md` Cross-epic facts: one added sentence — when the run is interactive, once its marker is `complete`, offer the handed-off facts through `/notion-dev:new-info --offer`, each with its `evidence` as `--source` (`references/offer.md`).

- [ ] **Step 1: Write the failing harness** `scripts/verify-offer.sh` (verify-carlos.sh's skeleton): runs `PYTHONPATH=scripts/tests $PYBIN -m unittest test_offer` by module name; then on `references/offer.md`:
  - `assert_order` of the `--offer` steps: `prepare --role fact-check` < `offer.py verdicts` < `rev-parse origin/<epicBranch>:` < `offer.py card --input`;
  - `assert_order` of the `--apply` steps: `offer.py apply-begin` < `--outcome waiting` < `branch --show-current` < `offer.py stale` < `--outcome applied`;
  - `assert_present` for `offer.py discard` in **When to offer** (Review Focus 1), for `--detach` in the restore step (Review Focus 5), and for `--ticket offer`;
  - `assert_absent` of `disable-model-invocation` in `commands/new-info.md` lines 1–5;
  - `assert_present` of the `references/offer.md` pointer in new-info.md's Flag parsing;
  - `assert_present` that `hooks.json` registers `UserPromptSubmit` and the `"Skill"` matcher.
- [ ] **Step 2:** Run `bash scripts/verify-offer.sh` — expected: FAIL on the missing `offer.md` lines and the still-present flag.
- [ ] **Step 3:** Make the instruction edits above. In `scripts/verify-new-info.sh` replace line 48–49's assertion with `assert_absent "new-info.md opens to the model (no \`disable-model-invocation\`)" "$NI" 1 5 '^disable-model-invocation'`, and line 275–276's with an `assert_present` on the new fact-routing sentence's mechanism fragment (`never invoke`…`through the Skill tool from a ticket run` — the shortest single-line fragment).
- [ ] **Step 4:** Run `bash scripts/verify-offer.sh && bash scripts/verify-new-info.sh && bash scripts/verify-load-budget.sh && bash scripts/verify-coordinator.sh && bash scripts/verify-knowledge.sh` — expected: all pass (the last two prove the other three commands kept their flag; load budget proves the record chain did not grow past its cap — if it did, the added sentences are not conditional enough: fix the text, never the cap).
- [ ] **Step 5:** Commit: `git add -A plugins/notion-dev/commands/new-info.md plugins/notion-dev/references scripts/verify-offer.sh scripts/verify-new-info.sh && git commit -m "notion-dev: new-info opens to the model through --offer and a guarded --apply"`.

---

### Task 4: Carlos checks facts before proposing them

**Files:**
- Modify: `plugins/notion-dev/agents/carlos.md` §8 (lines ~169–186) and its permissions row (~154) if it cites the flag
- Modify: `scripts/verify-carlos.sh`

**Interfaces:**
- Consumes: Task 1's `offer.py verdicts`; the same `runtime.py init --run <carlos-run id> --ticket offer` / `prepare --role fact-check` sequence offer.md step 2(a) gives (cite it: "as `references/offer.md` step 2(a) runs it").

§8 changes: before "For each fact show the owner", every fact found in a source is checked; `unsupported` → not proposed, kept in `## Open items` with the citation; `narrowed` → proposed in the narrowed wording; the shown block gains a fourth line `CHECK: <verdict> — <citation>`; "which stays owner-invoked" → "which Carlos never runs itself". The yes / `new-info-prompt` / `launch` / read-the-result text is unchanged.

- [ ] **Step 1: Failing assertions** in `verify-carlos.sh`: `assert_order` in §8 of `prepare --role fact-check` (or the offer.md step citation) < `CHECK:` < `new-info-prompt`; `assert_present` for `^CHECK: <verdict>`; `assert_absent` of `stays owner-invoked`.
- [ ] **Step 2:** Run `bash scripts/verify-carlos.sh` — expected: FAIL on the three.
- [ ] **Step 3:** Edit `carlos.md` §8.
- [ ] **Step 4:** Run `bash scripts/verify-carlos.sh && bash scripts/verify-guide.sh` — expected: pass.
- [ ] **Step 5:** Commit: `git add plugins/notion-dev/agents/carlos.md scripts/verify-carlos.sh && git commit -m "notion-dev: Carlos checks a fact before proposing it"`.

---

### Task 5: Docs, version, full verification, live proof

**Files:**
- Modify: `plugins/notion-dev/.claude-plugin/plugin.json` (`"version": "3.6.0"`), and any other file pinning `3.5.2` as the current version (`grep -rn '3\.5\.2' --include=*.json .`)
- Modify: `plugins/notion-dev/CHANGELOG.md` (new `## 3.6.0` on top)
- Modify: `plugins/notion-dev/README.md` (new-info row of the command map; the "Something changed" paragraph; the "New information" bullet) and, in step, Carlos's `## Command map` row if `verify-guide.sh` pairs them

- [ ] **Step 1:** README: say Claude now offers facts itself at a stopping point and the owner answers `yes`; the typed command still works. CHANGELOG `## 3.6.0`: the four paths, the card, the guard and prompt hook, the clean-tree wait and branch restore, Carlos's check. Bump the version.
- [ ] **Step 2:** Run `bash scripts/run-verifications.sh` — expected: the overall success line. Fix any failure at its cause.
- [ ] **Step 3:** Commit: `git commit -am "notion-dev 3.6.0: new-info from any session — one card, one yes"`.
- [ ] **Step 4: Prove every new check can fail** (work is committed, so restores are safe; use a scratch copy per `mutation-sweep-isolation`, not a shared tree): for each new assertion in `verify-offer.sh`, `verify-new-info.sh`, `verify-carlos.sh`, `verify-windows.sh`, break the guarded line, run the harness, see `FAIL`, `git checkout -- <file>`. For the unit tests: flip `is_plain_yes` to accept `yes but`, drop the session check in `confirm`, drop the `--apply` confirm call in `guard` — each must turn a named test red. Record the list in the PR body.
- [ ] **Step 5: Windows measurement** — ask the owner to run `bash scripts/analysis/probe-new-info-hooks.sh` in a Windows-native Claude Code session (Git Bash) and paste the output; record the values in the design's **Measured** section; commit.
- [ ] **Step 6: Live proof** — with the branch's plugin loaded in a client repo (smart-contracts-foundry), in an interactive session: (a) state a fact, let Claude offer an owner-stated fact plus a derived fact on one card, answer `yes`, confirm both landed (brief commit, Notion `Notes`, bundle); (b) on a feature branch with an uncommitted file, get a card, answer `yes`, see "after you commit", commit, reach a stopping point, see it land with no second question, and see the session end on the feature branch. Note the outcomes in the PR body.
- [ ] **Step 7:** Push, open the PR (body: scope, measured facts, mutation list, live-proof outcomes, ending with the session attribution URL), then invoke `review-and-merge`, then `session-closeout`.
