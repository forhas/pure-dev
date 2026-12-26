# new-info from any session: one card, one yes

Date: 2026-12-24. Plugin: `plugins/notion-dev` (3.5.2 → 3.6.0, new capability).

## Intent

In ordinary working sessions in client repos (doc reviews, skill installs, design talk, a remark
such as "Tomer is now also the PM") a fact comes up that belongs in the epic briefs and the
knowledge bundle. Claude cannot record it: `commands/new-info.md` carries
`disable-model-invocation: true`, so the Skill tool refuses it in every session. The owner works
around it by asking for the `/notion-dev:new-info …` line and pasting it back. The owner is
already present in those sessions; the paste is the confirmation the flag exists to demand,
delivered the slowest way. Client transcripts show the pattern (smart-contracts-foundry,
2026-12-07 and 2026-12-10).

Goal: when Claude picks up a fact, the most the owner ever types is `yes`, or `no` plus the
correction. The owner trusts what Claude and Carlos write and usually does not read the details,
so quality must not depend on the owner reading: the independent check does that work. The two
protections that motivated the flag stay:

- **reach** — a fact writes every affected epic's brief, its Notion page, its tickets and the bundle;
- **provenance** — later runs read the bundle as true until superseded.

## Goals

- Claude may start `/notion-dev:new-info` itself in an interactive session.
- It offers facts unprompted at natural stopping points (a task finished, before the session
  would end), and on request ("record that") at any time; never mid-task.
- One card per offer, covering every fact picked up since the last offer, answered with one yes.
- Every fact Claude worked out (from a document, commit, email, command output) passes the
  existing independent read-only `fact-checker` before it reaches the owner. Facts the owner
  stated in the session skip the check: the owner is the source and the confirmer.
- Carlos gets the same check before it proposes a fact; its launch path is otherwise unchanged.
- The confirmation is enforced in code, outside the model's discretion.
- Facts an interactive ticket run hands off are offered on a card once the run has ended, instead
  of leaving `run:` lines to paste.

## Non-goals

- Ticket runs themselves: unchanged. They keep `references/fact-routing.md` and `--route`; during
  the run, `record.md`'s "never invoke `/notion-dev:new-info` through the Skill tool" stays true.
- `run-epic`: unchanged.
- Carlos's recording path: unchanged — on the owner's yes it launches a background `new-info`
  (decision of 2026-12-09, re-confirmed 2026-12-24). Carlos never uses `--offer`; its write guard
  stays absolute.
- The typed command: unchanged, including its per-epic Apply / Skip / Revise gate.
- `next-task`, `knowledge`, `run-epic` keep `disable-model-invocation: true`.
- An exact preview of the bundle change: the card names the fact and that it reaches the bundle;
  `capture --fact` keeps deciding filter and dedupe at write time.

## Anti-goals (failure even if it works)

- A fact lands in any brief, Notion page or the bundle without the owner's yes in this session,
  given after the card that showed it (or, for Carlos, after the fact was shown).
- A fact Claude or Carlos found in a source reaches the owner unchecked.
- A non-interactive or launched session (`--non-interactive`, `NOTION_DEV_LAUNCHED`, `claude --bg`)
  records a fact through `--offer`.
- The owner is asked more than once per offer, or asked mid-task.
- The owner's work is touched: their uncommitted changes stashed, reset or committed, or their
  branch left switched after a recording.
- Prompt noise: proactive offers on trivia (a fact must change a brief or the bundle).

## Constraints

- Both platforms, unchanged commands: WSL 2 Ubuntu and Windows-native Claude Code (Git Bash).
  Hooks probe for a real Python 3 the way `hooks/carlos-hook.sh` does; no GNU-only flags.
- Session state (cards, the last prompt) lives outside the working tree — the git common dir or
  the OS temp dir, builder's call.
- Context: the proactive trigger must cost almost nothing per session. The command's
  `description`, which now enters the skill listing, is the trigger; no SessionStart text.
- Tests per `CLAUDE.md`: harnesses from `scripts/lib/assert.sh` only, every new check proven to
  fail, platform-sensitive behaviour pinned in `scripts/verify-windows.sh`.

## Measured (WSL, 2026-12-24)

A `PreToolUse` hook with matcher `Skill` fires when the model invokes a slash command through the
Skill tool, and receives `tool_name: "Skill"`, `tool_input: {"skill": "<name>", "args": "<args>"}`,
`session_id`, `prompt_id`, `transcript_path`, `cwd`; exit 2 blocks the call and the model sees the
stderr text. For a plugin command `skill` is the scoped name (`probe:echo` for the scratch plugin's `echo`
command, so `notion-dev:new-info` here), and `args` is the argument string verbatim
(`hello --offer`). A `UserPromptSubmit` input carries the owner's text in `prompt` (the whole
prompt, verbatim). Run with `--agent probe:probe-agent`, both payloads carry
`agent_type: "probe:probe-agent"` (absent without `--agent`), so `carlos.is_carlos` sees the
session's agent. All from `scripts/analysis/probe-new-info-hooks.sh` (`claude` 2.1.357, `-p`,
`--plugin-dir`). Windows-native (Git Bash, 2026-12-25): the same — `UserPromptSubmit` `prompt`
verbatim, `agent_type` under `--agent`, and `PreToolUse:Skill` with `skill='probe:echo'`,
`args='hello --offer'`. A first Windows run logged no Skill call because the session skipped the
call, not the hook; the probe now prints the session's output when that happens.

## Approaches

1. **Remove the flag; an offered mode inside `new-info`; the hook confirms the yes at re-entry**
   (chosen). Claude starts `new-info --offer`, which does the read-only work (check, scope, judge
   every epic), stores one card and ends its turn. The yes turn re-enters through the Skill tool as
   `new-info --apply <card>`; the `PreToolUse` hook runs the confirmation script itself and blocks
   the call unless the owner's latest prompt is a plain yes given after the card. The card can show
   per-epic changes because they are computed before it.
2. **Remove the flag; the hook demands a prior card and a yes on the first Skill call.** The card
   would have to exist before `new-info` starts, so it could not show per-epic changes without
   duplicating `new-info`'s judging outside it.
3. **Keep the flag; Claude launches a background `new-info` after a yes in chat** (Carlos's path,
   generalised). The result arrives in another session and each fact costs a whole session.
   Rejected for ordinary sessions; kept for Carlos, whose session should stay free and lean.

## Design

### 1. The command opens to the model

- `commands/new-info.md`: delete `disable-model-invocation: true`. Rewrite `description` so it is
  the trigger: use it when the owner or this session established a fact that changes an epic brief
  or the knowledge bundle (a deployment, decision, reply, role change); offer at a stopping point,
  never mid-task; a model-started run always passes `--offer`, and resumes with `--apply <card>`.
- `argument-hint` and Args gain `--offer` and `--apply <card>`.

### 2. `--offer`: check, judge, show one card, stop

`--offer` takes the same fact segments as today (`"<fact>" [--epic <id>]…`, several facts per run),
plus a source per fact: `--source you` (the owner said it in this session) or
`--source "<pointer>"` (file:line, commit, PR, URL, command). Rejected with it: `--non-interactive`,
`--route`, `--spec-drift`, `--apply`. The offer lands by direct commit, as the typed command does
by default.

1. Preconditions as today (config, `gh`, `jq`, `iwe`, epic guard) **except the clean-tree rule**:
   `--offer` only reads, so it runs on any branch with any dirt. When the tree is not clean by
   new-info's rule, the card's footer says the recording waits for a commit (§3).
2. Refuse when the session is non-interactive or launched (the run markers `stop-guard.sh` keys on,
   `NOTION_DEV_LAUNCHED`), when a **non-interactive** ticket or run-epic run of this session is
   live (a `running` marker touched within `stop-guard.sh`'s two-hour staleness window), or in a
   Carlos session. An interactive run does not block — the owner is present and the card still
   needs their yes — and neither does a stale marker (3.6.1: a ticket run whose PR merged without
   `finalize` blocked the card path for days). The refusal text names the path to use.
3. **Check every derived fact.** Every fact whose source is not `you` goes through the
   `fact-checker` exactly as `fact-routing.md` step 2 runs it (`runtime.py prepare --role
   fact-check`, dispatch, accept). `runtime.py init` today requires `--ticket`; add a
   session-scoped run that needs none. `unsupported` facts do not reach the epics; the card lists
   them as "not recorded: <citation>". `narrowed` facts carry the narrowed wording; `unverifiable`
   ones (evidence the checker cannot reach, item 8 below) reach the card marked so. A check that
   cannot finish drops the derived facts from the card with the cause; owner-stated facts proceed.
4. **Judge.** For each fact, in order: Scope and the per-epic Read/judge as today, read-only,
   against `origin/<epicBranch>` (fetched), producing each epic's proposal (`affected` with the
   brief change, `unaffected`, or bundle-only). A later fact is judged against the briefs as the
   earlier facts' proposals would leave them, preserving today's ordering rule.
5. **The card.** A new script subcommand (e.g. `facts.py card`) stores the card outside the tree,
   keyed by `session_id`: facts, sources, verdicts, every proposal, the git blob id of each brief
   file each proposal was judged from, a digest, and its creation time. Given the accepted
   fact-check (`--state`, `--worker`), it refuses a card whose source, verdict, citation or
   wording (the wording checked, or the narrowed one) differs from the check's for that fact id,
   or that leaves a checked fact off, so the card cannot misstate a check. It prints the card,
   which Claude shows verbatim:

   ```
   Record 2 facts?
   1. Tomer is now also the project manager (was UI/UX developer).
      source: you, this session
      STO-306 brief: Stakeholders — Tomer: UI/UX → UI/UX + project manager
      bundle: yes
   2. The withdraw path now emits WithdrawRequested before transfer.
      source: src/Vault.sol:212 @ 4f1c2e0 — checked: supported
      STO-394 brief: clears thread "event order unconfirmed"; Next recomputed
      bundle: yes
   Reply yes to record both, or no and what to change.
   ```

   Then the turn ends. No lock is held across the wait.

### 3. The yes, and the apply

- A `UserPromptSubmit` hook records whether the session's latest prompt is a plain yes, and its
  time, outside the tree (last prompt only; never the text, item 9 below). Fails open: no record
  means "not confirmed".
- On a yes, Claude calls the Skill tool with `notion-dev:new-info --apply <card>`. The
  `PreToolUse` guard (§4) runs `facts.py confirm --card <card> --session <id>` itself, and blocks
  the call unless all hold:
  - the recorded latest prompt is newer than the card;
  - it is a plain affirmative: the whole trimmed message matches a short fixed list (`yes`, `y`,
    `ok`, `okay`, `confirm`, `approve`, `apply`, `go ahead`, `do it`, optional `please` and
    trailing punctuation, case-insensitive);
  - the card is unconsumed and its digest matches.

  A card already `confirmed` by an earlier pass skips the first two (the yes was given; the
  apply waited for a commit). On pass, the guard marks the card `confirmed`; a successful apply
  marks it `applied`, after which it is refused. `--apply` refuses a card not marked confirmed, so an
  apply the model starts any other way finds nothing to apply.
- **Where it writes: the primary checkout, through today's write path unchanged** (the `apply`
  lock per epic, `note --apply`, push, Notion `Notes` entry, ticket comments, `capture --fact`),
  with the per-epic gate counted as answered. `--apply` keeps new-info's clean-tree precondition:
  the shared write path recovers a rejected push with `reset --hard`, so it must never run over
  the owner's uncommitted work.
- **Uncommitted work:** when the tree is not clean, `--apply` writes nothing and leaves the card
  `confirmed`. Claude retries `--apply` at each later stopping point; a confirmed card passes the
  guard without a fresh yes, so the owner is not asked again. It lands once the owner has
  committed (which they usually do before a stopping point anyway). A confirmed card lives as long
  as the session.
- **Another branch:** before the first take, record the primary's branch (or detached sha). The
  take switches a clean primary to `<epicBranch>` as today; at the end of the run, on every path,
  check the recorded ref out again. The owner ends on the branch they started on.
- **Staleness, per brief file:** before applying an epic, compare its brief's current blob on
  `origin/<epicBranch>` with the card's. The run's own commits change only the briefs it applied,
  so they never trip a later epic. A changed brief means the card's diff for it is no longer what
  the owner approved: stop, report the epics already applied, and re-run `--offer` for the rest —
  a fresh card for the remainder, never a diff the owner did not see.
- **Not a plain yes:** nothing is written; Claude treats the reply as a correction, re-runs
  `--offer` with the corrected facts and shows a new card. A correction costs one more `yes` —
  the corrected wording is Claude's reading of the owner's words. `no` alone discards the card.
- `source: you` is asserted by Claude and shown on the card; the owner's yes on that line is the
  safeguard. No prompt history is kept to verify it.

### 4. The guard on the Skill call

A `PreToolUse` hook (matcher `Skill`, acting only when `tool_input.skill` is `notion-dev:new-info`)
blocks, with the remedy in its message, when:

- `args` carry neither `--offer` nor `--apply`, or a flag those reject;
- the session is non-interactive or launched, or a Carlos session (`agent_type`);
- `--apply`'s confirmation (§3) fails.

It never sees the typed command (typed commands do not go through the Skill tool) or `--route`
(executed inline from `fact-routing.md`).

### 5. Facts handed off by an interactive ticket run

`record.md`'s `NEW-INFO:` block and `run:` lines stay: background and non-interactive runs, and
the coordinator, need them. In an interactive session, once the ticket run has ended (its
completion written), Claude offers the handed-off facts on one card through `--offer`, each with
its evidence pointer as source — so they are checked like any derived fact. `record.md` gains one
line saying so after the closeout; the ban during the run is unchanged.

### 6. Carlos: check before proposing

`agents/carlos.md` §8 adds one step before "show the owner": every fact Carlos found in a source
goes through the `fact-checker` (the session-scoped run of §2 step 3). `unsupported` facts are not
proposed; Carlos keeps them in `## Open items` with the citation. `narrowed` facts are proposed in
the narrowed wording; `unverifiable` ones are proposed with that verdict (item 8 below). The FACT/SOURCE/EPICS block gains `CHECK: <verdict> — <citation>`. The rest
of §8 — the owner's yes, `new-info-prompt`, `launch`, reading the launched result — is unchanged.
Its line "which stays owner-invoked" becomes "which Carlos never runs itself".

### 7. Proactive offering

The description (§1) is the whole trigger. The command body adds the rules: gather facts silently
while working; offer once at a stopping point with every pending fact on one card; a fact must
change a brief or the bundle; never infer a human decision — a human-sourced fact Claude did not
hear from the owner needs a pointer and the check; never re-offer a fact the owner declined in this
session.

### 8. Text that becomes false

- `references/fact-routing.md` lines 5–8 ("the Skill tool refuses it in every session") and
  `new-info.md`'s opening paragraph ("user-invoked only"): rewrite to name the paths — typed,
  `--offer` + confirmed `--apply` in an interactive session, `--route` from a ticket record, a
  Carlos or run-epic background launch.
- `agents/carlos.md` §8 (above) and its permissions row if it cites the flag.
- `references/record.md` (§5 above).
- README command map and the Carlos command table stay in step (`verify-guide.sh`).
- CHANGELOG entry; version 3.6.0.

### 9. Verification

- `scripts/verify-new-info.sh`: replace the two `disable-model-invocation` assertions with their
  inverse (absent from `new-info.md`; `next-task`, `knowledge`, `run-epic` keep theirs in their own
  harnesses), and pin `--offer` / `--apply`'s mechanism lines: check before judge before card, the
  card step ending the turn, the rejected-flag lists, the refusal conditions, the clean-tree wait and branch restore,
  the per-brief staleness stop.
- Python tests for `facts.py card` / `confirm`: ordering (prompt before card fails), affirmative
  list both ways (`yes` passes; `yes but drop STO-12`, `no`, `hmm` fail), digest mismatch fails,
  single use, missing prompt record fails, `--apply` on an unconfirmed card refuses.
- Hook tests: the guard blocks without `--offer`/`--apply`, with `--route`, in a launched session,
  in a Carlos session, and on a failed confirmation; passes `--offer` in an interactive session;
  the `UserPromptSubmit` hook writes outside the tree and fails open.
- Carlos: `verify-carlos`-style assertions that §8 runs the check before showing the fact and
  carries the `CHECK:` line.
- `scripts/verify-windows.sh`: both hooks run under Git Bash with the Python probe; LF output.
- Measurements before merge, both platforms: the Skill `PreToolUse` input for a plugin command,
  the `UserPromptSubmit` `prompt` field, `agent_type` in a Carlos main session. One live
  interactive run in a client repo: an owner-stated fact and a derived fact on one card, one
  `yes`, both land; then on a feature branch with uncommitted work: the card waits, the commit
  releases it with no second yes, and the session ends on the feature branch.

## Calls made without the owner (check these)

1. Confirmation re-enters through a Skill call (`--apply <card>`) so the hook, not the model, runs
   the check.
2. A reply that is not a plain yes is a correction and gets a fresh card (one more `yes`).
3. Staleness is per brief file; a moved brief mid-apply stops and re-cards the remainder.
4. The card says `bundle: yes` / `bundle-only`, not an exact preview of the bundle edit.
5. (Revised with the owner during planning.) The apply writes from the primary through the
   unchanged shared write path: with uncommitted work it waits, confirmed, until the owner
   commits; on another branch it switches and switches back. A temporary worktree was rejected:
   the shared write path every command uses assumes the primary.
6. `source: you` is protected by the card line and the owner's yes, not by code.
7. An interactive ticket run's handed-off facts are offered on a card after the run ends.
8. (The owner's decision, 2026-12-25.) Evidence the read-only checker cannot reach (an email,
   chat or meeting, or Notion state without a captured snapshot) gets verdict `unverifiable`, not
   `unsupported`: the fact is shown with its source and the owner's yes decides it (an offer card,
   Carlos's `CHECK:` line, or new-info's gate in an interactive ticket run; a non-interactive run
   hands it off). Evidence the checker can reach must still pass; `unsupported` is not recorded.
   A contradiction in any reachable evidence is `unsupported` even when other evidence is out of
   reach; `unverifiable` only when nothing reachable bears on the fact.
9. The prompt hook stores only whether the latest prompt was a plain yes, and when; never its
   text.

## Left to the builder

- Exact card storage path and format; the session-scoped runtime run for the fact-check.
- Whether `facts.py` or a new script owns `card` / `confirm`.
- How the hooks find the run markers, `NOTION_DEV_LAUNCHED` and `agent_type`.
- Wording of the description, the card footer and refusal messages.
