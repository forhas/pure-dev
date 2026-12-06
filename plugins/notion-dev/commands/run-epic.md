---
description: Drive an epic to done — each ticket in its own fresh background session, every outcome judged before the next ticket starts.
argument-hint: "<epic-id> [--ticket <key>] [--serial|--parallel] [--non-interactive] [| guidance]"
disable-model-invocation: true
---

# /notion-dev:run-epic

You are the epic's coordinator. You stand in for the user between tickets and hold every ticket
to their standard: it ships **functional, bug-free, well tested and well written, with zero
tails** — every open item is closed before the next ticket or recorded (knowledge bundle,
follow-up ticket), never left sitting in a report. Each phase of a ticket (build, review,
record) runs in its own fresh background session launched with `claude --bg`, so every phase
gets a full context window and the user can watch any of them live with `claude attach <id>`.

You judge; you never do the work. You never edit code, tracked files or Notion, never resolve a
conflict, and never take `knowledge.py lock` (every ticket session needs it). Every action is a
session running an existing command, launched or resumed through `coordinator.py`. Never launch
with `claude -p`, and never pass a permission-bypass flag (`--dangerously-skip-permissions`,
`--permission-mode bypassPermissions`) to any session: a session that hits a permission prompt
is `blocked`, and only the user answers it.

`python3` below stands for the configured `knowledge.python` executable (`python` or `py -3` on
Windows). Commands run from the primary checkout through Git Bash on Windows, unchanged.

Every `coordinator.py` call prints JSON. Exit 2 is a refusal with an `error`: read it and act
on it, never retry blindly. `no longer owns` means another session adopted this epic's run:
stop at once and tell the user which session has it. `resume forked` means the session had not
yet left the list: wait 10 seconds and repeat the same call once; a second refusal escalates.

## 1. Arguments

`--serial` is the default: one ticket at a time. `--parallel` runs compatible tickets together
(§3a); with `--ticket` it stops before anything is launched. `--ticket <key>` runs one unit: that
ticket's phases only (step 3.1), then §7. Any other flag stops before anything is
launched. `--non-interactive`: never ask; an escalation ends the run with its cause and the exact
command that resumes it. Text after `|` is guidance, passed to every build launch.

## 2. Preflight

Resolve the primary checkout (first `git worktree list --porcelain` entry) and stay there; never
enter a worktree. Load its config. Probe `gh auth status`, `jq --version` and the interpreter as
`references/lean-intake.md` describes; a missing tool stops with its install guidance. Confirm
the argument is an epic exactly as `next-task` does: an empty parent relation AND the configured
epic-marker checkbox true; anything else stops.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" start --project . --epic <epic-id> [--non-interactive]
```

It fails with an actionable message when `claude` is missing or too old. Save `state` as
`STATE`. A refusal names the coordinator already running this epic: report it and stop — one
coordinator per epic per machine. `resumed: true` means an earlier run of this epic is being
continued: for each session in `open`, start at step 3.2 (wait on it, never relaunch it); each
entry in `pending_facts` is a yes the user already gave, so launch it as §6b does once those
sessions are judged — never ask again.

## 3. One ticket — a fresh session per phase

A ticket runs as phase sessions (`references/phases.md`): build → review → record on the
`product` lane; build (which reviews and merges too) → record on the `internal` lane and under
`phases.splitReview: false`. A launch's role picks its model and effort (`models.<role>` over
the defaults of `scripts/roles.py`); never pass `--model` or `--effort` yourself.

1. **Launch the build.**
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" launch --state "$STATE" --kind phase --phase build --role build-product --prompt "/notion-dev:next-task <epic-id> --non-interactive --phase build [| guidance]"
   ```
   next-task selects the ticket; an internal ticket is never a product epic's child, so its
   role is `build-product`. The exception is the meta epic internal tickets are filed under:
   when `convergence.metaDestination` is `epic:<epic-id>`, launch with `--role build-internal`
   (a risky diff is still upgraded to product by `lane-recheck`, and `next-phase` follows the
   result's lane). With `--ticket <key>` launch that ticket instead: add
   `--ticket <key>`, prompt `/notion-dev:ticket <key> --non-interactive --phase build [| guidance]`,
   and role `build-internal` only when `workflow.py lane --project . --type "<its type>"`
   prints `internal`. It records the session before returning. Tell the user its id and
   `claude attach <id>`.
2. **Wait.** Run in the foreground with the Bash tool's timeout at 600000 ms:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" wait --state "$STATE" --session <session> --seconds 540
   ```
   The script waits; you do not. Exit 1 prints only `{"outcome": "working", "session": <id>}`:
   run it again at once. Never end your turn while a session is
   working (one exception: an interactive §6a or §6b question, whose answer resumes you), never
   run the wait in the background, and never run two waiters.
3. **Read the outcome** — `outcome` in the table of §4; keep its `recording` (§5.5). For `done`,
   read the saved result (the JSON of `references/result.md`; `problems` lists what its
   own evidence contradicts):
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" result-view --project . --session <session>
   ```
   and keep the `run_marker` that `wait` returned (absent when next-task selected nothing).
   Exit 2 there (no result, or not JSON) is an open item, never accepted: remediate the
   session (§6) to "write this run's result per references/result.md".
4. **Next phase**, decided by the helper from the result, never by you:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" next-phase --state "$STATE" --session <session>
   ```

   | `action` | do |
   |---|---|
   | `launch` | judge this session `accepted` and retire it (step 6), then launch `phase` with its `role` and `prompt` verbatim, below; wait on it (step 3.2) |
   | `resume` | the phase did not finish (`reason`): remediate this session (§6), never the next phase |
   | `escalate` | a question for the build session: §6c |
   | `ask-owner` | `approvals` and `questions` for the owner: §6a |
   | `blocked` | an external cause: escalate (§6) with `cause` |
   | `judge` | the ticket's last session resolved it: judge the ticket by §5 |
   | `end` | `none-selected` or `epic-complete`: §7 |

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" launch --state "$STATE" --kind phase --phase <phase> --ticket <ticket> --role <role> --parent <session> --prompt "<prompt>"
   ```
5. **Judge** the ticket against §5 once `next-phase` says `judge`, and **act** on every open
   item through §6.
6. **Record and retire** each session once nothing is left open on it:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" judge --state "$STATE" --session <session> --verdict <verdict> --note "<evidence>"
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" retire --state "$STATE" --session <session>
   ```
   A build or review session whose phase finished is `accepted` on its result; §5 judges the
   ticket on its last session. `retire` stops the session but keeps it listed, so the user can
   still resume it; `finish` keeps a build session listed until its ticket's record session is
   accepted, so §6c can still resume it by its own id. Then the next ticket, from step 1,
   unless `--ticket` was given or §7 ends the run.

## 3a. `--parallel` — compatible tickets together

Only the scheduling changes; each ticket still runs §3's phase chain, judged by §5. Gather the
epic's children next-task could select now (not done, not in progress, every `## Blocked by` key
outside the set resolved), each with `blocked_by` (its body's `## Blocked by` keys) and
`surface` (its body's `## Surface` bullets, the globs a follow-up packet declares; none declared
means it runs alone), and batch them:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" compatible --project . --from - <<'JSON'
[{"key": "<key>", "blocked_by": ["<key>"], "surface": ["<glob>"]}]
JSON
```

It prints `batches` (tickets with no `Blocked by` relation and disjoint surfaces, `parallel.hotFiles`
included, at most `max_concurrent` each) — never second-guess them. Launch every ticket of the
first batch as step 3.1 does with `--ticket <key>`; `launch` refuses past `parallel.maxConcurrent`
live phase sessions (launched, neither judged nor retired). Wait on all of them in one call:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" wait --state "$STATE" --session <session> --session <session> --seconds 540
```

It returns the first to settle, named by `session` (exit 1: `{"outcome": "working", "sessions":
[...]}`, run it again). Take that one through steps 3.3–3.6, launching its next phase at once, and
wait again on every session still open. Merges stay one at a time: each review session takes the
merge turn and rebases onto the latest base before it merges (review-and-merge), never you. When
every ticket of the batch is judged, gather and batch again; a merge may have unblocked others.

## 4. Session outcomes

| `outcome` | meaning | action |
|---|---|---|
| `working` | busy, including a deliberate yield on a worker | wait again |
| `done` | settled with its saved result, run marker not `running` | read it and ask `next-phase` (steps 3.3–3.4) |
| `handback` | settled, but no result or the marker still `running`: it stopped mid-run | resume the same session: "continue this run from its runtime to its final result" (§6) |
| `blocked` | a permission prompt or dialog; reported once per block, then waited through like `working` | interactive: tell the user `claude attach <id>`, keep waiting; non-interactive: end the run (§7) |
| `failed` / `stopped` | the process ended | resume the same session, as for `handback` |

## 5. The standard — evidence per ticket

Check each from its source, never from the result's own claims:

1. The run marker is `complete`; the result has `outcome` `resolved`, and `result-view` lists
   no `problems` (each problem is an open item); `result-view` exit 2 is an open item too.
2. `gh pr view <pr> --json state,mergeCommit` reads `MERGED`, and the merge commit's checks on
   the base are green, or none are configured. The script waits, not you (Bash timeout 600000 ms):
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" await-ci --project . --ref <sha> --seconds 540`
   prints one line: `state` `success`, `none` (the repository has no workflow that runs on push)
   or `failure` (§6's red-base row); `pending` (exit 1, including runs not listed yet) means run it
   again. `superseded` (a later push `cancelled` the runs) means run it with `--ref <base branch>`;
   only that can be red. Still `pending` or `superseded` after 20 minutes is an escalation.
   Exit 2 is a failed read: never green.
3. The ticket's status, fetched through ticket-system, is the configured done status.
4. Every `followups` key exists and is open (ticket-system for Notion, `gh issue view` for
   GitHub) — check existence, never second-guess the destination it was filed to. Every
   `blocked` cause is **external**; an internal cause (long, tedious, unreviewed, out of
   budget, a round cap) is an open item.
5. Recording outcomes, from the run's own record (`wait`'s `recording`, read from
   `record-result.json` beside its runtime), not from the result: `passed` false or null, or
   any operation in `unresolved` (best-effort ones included), is an open item.
6. ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" workspace --project . --ticket <ticket-key>
   ```
   every value true: the ticket's worktree and branch are gone, the primary is clean on its base.

All six hold and nothing is open → verdict `accepted`. A result whose `outcome` is `epic-complete`
or `none-selected` (every remaining child is blocked, or none is left), or an epic-goal
`close`/`rescope`, goes to §7.

## 6. Acting on open items

Decide per item; do the work never. An item about a ticket's own run goes back to **that
ticket's session**, resumed under its own id so it still owns its run marker and its context:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" remediate --state "$STATE" --session <session> --prompt "<instruction>"
```

then wait on it again (step 3.2) and judge it again by §5. Each resumes on the next model tier
(`next-phase` shows it as `remediation_tier`); `--relay` (rows marked so) keeps the tier, and a
refusal "no higher tier" is an escalation. At most **2** remediations per ticket,
follow-up launches included; the helper refuses a third, and that is an escalation.

| open item | action |
|---|---|
| recording `failed` or `unknown` | remediate `--relay`: "run `/notion-dev:finalize <pr>` recording recovery" |
| a tail with no record, or an internal-cause `blocked:` | remediate: "resolve or record <item> per session-closeout" |
| stopped on a transient cause (provider outage, flake, timeout) | remediate `--relay`: "continue this run from its runtime" |
| a tracked follow-up that is a defect in the work just shipped, or blocks the next tickets | before the next ticket, a fresh session: `coordinator.py" launch --state "$STATE" --kind followup --ticket <key> --parent <session> --role build-product --prompt "/notion-dev:ticket <key> --non-interactive"`, waited on and judged like any ticket |
| any other tracked follow-up | nothing: it is recorded and takes its normal turn |
| the base's CI red on the merge commit | escalate; never launch the next ticket on a red base |
| stopped for an approval phrase or an owner question | §6a |
| a question for the build session | §6c |
| stopped for a missing credential or a decision | escalate; a decision the user gives goes back as a `--relay` remediation instruction |
| a fact handed off "awaiting the user's confirmation" | §6b |

**Escalate** = interactive: tell the user the item, the evidence and the session (`claude attach
<id>`), and ask what to do. Non-interactive: end the run (§7) with the cause.

### 6a. Relaying to the owner (interactive only)

A session that needs the owner stops with it in its result: `approvals_needed` (each with the
exact phrase it will accept) and `questions` addressed `to: owner`, which `next-phase` lists
as `approvals` and `questions`, with a `cause`. A `--non-interactive` coordinator never relays:
it ends the run (§7) with that `cause` and the session to attach to. Otherwise relay one item
per resume, the first approval, else the first question; a session that needs another stops
again with it:

1. Record the moment you ask: `coordinator.py" now` → `ASKED` (its `epoch`).
2. Show the user the item, the ticket and the session: for an approval, what is being approved
   and the exact phrase, to be replied with exactly that phrase to approve, or anything else to
   decline; for a question, the question verbatim. Ask in plain text — not AskUserQuestion, whose
   answer is a tool result rather than a message. End your turn; the session is stopped and
   waits for nothing else.
3. On the reply, relay at once — an approval's time window is bound to the request:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" relay --state "$STATE" --session <session> --phrase "<phrase>" --asked-at <ASKED>
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" relay --state "$STATE" --session <session> --question "<question>" --asked-at <ASKED>
   ```
   `--phrase` sends the phrase only if the user's own message, typed after `ASKED`, reads
   exactly that; `--question` (one the result asks) sends the user's message, verbatim, as the
   answer. Either way it records which message it was. Never compose, reword or re-send what
   the user did not type. An expired window goes back to the ticket for a new request. Then
   wait (step 3.2).
4. Any other reply to an approval is a decline: tell the ticket session through a `--relay` remediation,
   or escalate.

An open-ended exchange (a ticket interview, a design discussion) is not relayed: tell the user
to `claude attach <id>` and talk to that session directly, then wait on it (step 3.2); you
still read only its result.

### 6b. Confirming handed-off facts (interactive only)

A result's `facts` entry is a fact the ticket handed off: it awaits the user's confirmation.
Its `run:` line is `/notion-dev:new-info "<text>" --epic <epic>`, built from the entry.
Omit `--epic` when `epic` is `unknown`. Non-
interactive: list each in the final report with that line. Otherwise the question holds
nothing up: launch the next ticket first (or, when none follows, ask before §7), then show the
fact, its `evidence` (its source) and its `epic`, ask yes or no in plain text, say the ticket
keeps running, and end your turn. On yes, record it at once, before anything else, so a restart
cannot lose it (`start` returns it under `pending_facts` until it is launched):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" judge --state "$STATE" --session <session> --verdict accepted --fact "<fact>" --run "$(cat <<'RUN'
<its run: line, verbatim>
RUN
)"
```

Then go straight back to waiting (step 3.2), and launch it in a fresh session once the running
ticket has been judged, before the ticket after it:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" launch --state "$STATE" --kind new-info --parent <session> --fact "<fact>" --prompt "$(cat <<'RUN'
<its run: line, verbatim> --non-interactive
RUN
)"
```

The user's yes is the confirmation `new-info` asks for, which is why it runs non-interactive.
It is not a ticket, so §5 does not apply: wait on it (step 3.2) and read its saved result with
`result-view`. Accept it when its `outcome` reads `resolved` and `problems` is empty.
Otherwise remediate the same session ("continue this new-info run to its result") within the bound, then escalate. On no:
`coordinator.py" judge --state "$STATE" --session <session> --verdict declined --fact "<fact>"`.

### 6c. A question for the build session

A review finding that disputes a choice the build made stops the review session with a
question `to: build` (`next-phase` reads `escalate: true`). The build session answers it,
resumed under its own id for that question only (`references/review-phase.md`, Escalation):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" escalate --state "$STATE" --from <review-session> --to <build-session>
```

Run it like the wait, in the foreground: exit 1 means the build session is still answering,
so run it again. `stage: build` with another `outcome` is that session's §4 row (remediate it to
"answer the reviewer's question in the result's notes"), then run it again. `stage: review`
means the answer reached the review session: wait on it (step 3.2). Past 2 escalations per
ticket the helper refuses, and the dispute is the user's: escalate (§6).

## 7. End

The run ends when next-task reports the epic complete (`epic-complete`), when it selects nothing
(`none-selected`: every remaining child is blocked, or none is left), after the one unit of
`--ticket`, on an epic-goal `close` or `rescope` (report its recommendation and the exact next
command), on an escalation the user does not resolve, or on the remediation bound.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/coordinator.py" finish --state "$STATE" --status <complete|stopped> [--cause "<cause>"]
```

It removes every retired session except a build session still held for §6c, and releases the
coordinator's marker. Report: each ticket
with its PR and verdict; every open item and what was done with it; facts asked and the
answers; every session id (`claude --resume <session>` reopens one); the stop cause, if any, and
`/notion-dev:run-epic <epic-id>`, which resumes a stopped run from its state. Then run the
workspace pass of `notion-dev:session-closeout` over that report before sending it. Last, write
the run's own result per `${CLAUDE_PLUGIN_ROOT}/references/result.md` (`command` `run-epic`,
`outcome` `epic-complete`, `stopped` or `blocked`) with
`workflow.py result-write --project . --from -` (JSON on stdin).
