# Offering facts from any session

Read by `commands/new-info.md` only, for `--offer` and `--apply <card>`: the two forms a model
starts itself, through the Skill tool. The `PreToolUse` guard on that tool enforces who may start
them and when (never a launched session, a live non-interactive run of this session, or a
Carlos session; an interactive run, and a marker stale for two hours, do not block), and its
refusal names the path to use instead.

`python3` below stands for `knowledge.python`, as everywhere in the plugin. Every `offer.py` call
runs from inside the repo and takes the session from `NOTION_DEV_SESSION_ID`; it prints JSON, and
exit 2 with `{"error": …}` on stderr is a refusal to report, never one to work around.

## When to offer

Gather facts silently while you work; never interrupt a task to offer one. Offer at a stopping
point (a task finished, or before the session would end) or when the owner asks, with every
pending fact on one card. At every stopping point first run
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" pending`: it lists the cards the owner already
confirmed that wait for a commit; retry `--apply <card>` for each, with no new yes. A denied or
blocked retry follows the plain-yes rule in `## Replies`. A fact qualifies only when it changes
an epic brief or the knowledge bundle: a deployment, a decision, a reply, a role change. Never
infer a human decision: a human-sourced fact you did not hear from the owner in this session
needs a pointer to its evidence, and so the check below. Never offer again a fact the owner
declined in this session.

To offer, call the Skill tool with `notion-dev:new-info` and the `--offer` arguments below.

Before asking the owner any other question, run
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" discard`: a yes meant for that question must
never confirm a card. It discards proposed cards only; a confirmed card waiting for a commit
stays, so the owner is never asked twice.

## `--offer`

Each fact is one segment, `"<fact>" --source <you|pointer> [--epic <id>]…`, several split into
lines exactly as new-info's **Several facts** splits them; `--offer` in any segment applies to
the run. Remove each segment's `--source <value>` before new-info's flag rules take what remains
as the fact; a segment without one fails with usage. `--source you`: the owner said it in this
session. Any other value is a pointer to the evidence: file:line, commit, PR, URL or command.

Preconditions are new-info's `## Preconditions` and epic guard, minus the clean-tree rule:
`--offer` only reads, so it runs on any branch over any dirt. It writes no brief, no Notion page,
no ticket and no bundle, and takes no lock. Generate
`<check id>` = `check-$(date -u +%Y%m%dT%H%M%SZ)-<4 hex>` (the hex as new-info's `<run id>` draws
it), then `OFFER_DIR="$REPO_ROOT/.claude/notion-dev/runtime/<check id>"` and
`mkdir -p "$OFFER_DIR"`.

1. **Check the pointer-sourced facts.** Skip when every source is `you`. Otherwise:
   ```bash
   RUNTIME_STATE="$OFFER_DIR/state.json"
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/runtime.py" --state "$RUNTIME_STATE" init --run <check id> --ticket offer
   ```
   Write `$OFFER_DIR/facts.json` in `references/fact-routing.md` step 1's format, one entry per
   pointer-sourced fact, its `id` reused in `offer.json`: the pointer as `evidence`, the epic
   guard's logical keys as `epics` (`["unknown"]` without `--epic`). Then
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/runtime.py" --state "$RUNTIME_STATE" prepare --role fact-check --file facts=$OFFER_DIR/facts.json`,
   and read `${CLAUDE_PLUGIN_ROOT}/references/fact-routing.md` step 2 for the rest of the check:
   its dispatch of `notion-dev:fact-checker` and permissions, `attach`, `workflow.py
   await-worker`, `runtime.py accept`, and when a check cannot finish. Then
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" verdicts --state "$RUNTIME_STATE" --worker <id>`
   gives each fact's checked `fact` and `evidence`, its `verdict`, `narrowed` and `citation`. An
   `unsupported` fact is not judged; it reaches the card as not recorded. A `narrowed` fact
   continues in its narrowed wording. An
   `unverifiable` fact (evidence the checker cannot reach) continues to the card marked so;
   the owner's yes decides it. A check that cannot finish drops every pointer-sourced fact, the
   cause told to the owner; owner-stated facts continue. Never check the facts yourself.
2. **Judge each fact, in order.** `git -C "$REPO_ROOT" fetch -q origin <epicBranch>`, then per
   fact new-info's `## Scope`, `### Read` and `### Propose`, read-only: no `### Gate`, no
   `### Apply`. A later fact is judged against the briefs as the earlier facts' proposals would
   leave them. For each `affected` epic keep its brief path, the proposal block verbatim as
   `diff`, one line saying what changes as `change`, and the brief's blob,
   `git -C "$REPO_ROOT" rev-parse origin/<epicBranch>:<brief path>` (`BOOTSTRAP: true`: no
   brief there yet, so the path is `<knowledge.dir>/epic/<KEY>-<n>-<slug>.md` and the blob
   empty). A fact that changes an epic is `bundle: yes`, because new-info captures it with each
   Apply; one no epic takes is `bundle: bundle-only`.
3. **The card.** When no fact is recordable, write no card: tell the owner what was not
   recorded and why. Otherwise write `$OFFER_DIR/offer.json`:
   ```json
   {"dirty": false,
    "facts": [{"id": "F1", "fact": "<as it will be written>", "source": "you",
               "check": null,
               "epics": [{"epic": "STO-306", "brief": "<brief path>", "blob": "<blob id>",
                          "change": "<one line>", "diff": "<the proposal block, verbatim>"}],
               "bundle": "yes"}]}
   ```
   `source` is `you` or the pointer, its checked `evidence` verbatim; a pointer-sourced fact keeps
   its `facts.json` `id`; `check` is `null` for `you`, else `{"verdict": …, "citation": …}` from
   the verdicts; an `unsupported` fact has `epics: []` and `bundle: "no"`. `dirty` is true when
   the tree fails new-info's clean-tree rule.
   Then, with `--state` and `--worker` whenever step 1's check was accepted (a check that could
   not finish has no accepted worker: run without them),
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" card --input "$OFFER_DIR/offer.json" --state "$RUNTIME_STATE" --worker <id>`:
   it refuses a source, verdict, citation or wording the accepted check did not give (a fact keeps
   the wording checked, or its narrowed wording), and a checked fact left off. Show its `text`
   verbatim and end the turn. Keep its `card` id for `--apply`.

Under `--offer` new-info's `## Report` and result write do not apply: the card is the output.

## `--apply <card>`

`<card>` is the id `offer.py card` printed. The guard let this call through only once
`offer.py confirm` passed, so the owner's yes is already checked: never ask again. In order:

1. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" apply-begin --card <card>` prints the card:
   its facts and each epic's `brief`, `blob` and `diff`. A refusal ends the run with its error.
2. new-info's `## Preconditions` and epic guard over the card's epics, with one `<run id>`.
   When only the clean-tree rule fails:
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" apply-end --card <card> --outcome waiting`,
   tell the owner in one line "I'll record it after you commit", and stop. The card stays
   confirmed, so `offer.py pending` lists it at the next stopping point (`## When to offer`). Any
   other failed precondition: `apply-end --card <card> --outcome discarded`, report it, stop.
3. Record the ref to return to: `git -C "$REPO_ROOT" branch --show-current`, or, when that
   prints nothing (a detached HEAD), `git -C "$REPO_ROOT" rev-parse HEAD` as `<sha>`.
4. Per fact in card order: a `bundle-only` fact runs new-info's `## Bundle only`, its gate
   counted Save; any other fact runs, per epic of it:
   1. `git -C "$REPO_ROOT" fetch -q origin <epicBranch>`, then
      `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" stale --card <card>`. When its `stale`
      list names this epic, the brief moved since the card, so the epic is stale, unless this run
      already bootstrapped or applied it for an earlier fact (a **touched** epic): then it is
      stale only when `git -C "$REPO_ROOT" rev-parse <this run's last COMMIT for it>:<brief path>`
      differs from the same `rev-parse` of `origin/<epicBranch>:<brief path>` (someone else
      changed it in between). That compare is a touched epic's whole external-change check.
   2. new-info's `### Read` for the epic. When its `BOOTSTRAP` or brief path disagrees with the
      card's entry (an empty `blob` was judged as `BOOTSTRAP: true`), the epic is stale, except
      on a touched epic, where this run's own bootstrap or apply explains the mismatch.
   3. new-info's `### Apply` with the card's `diff` as the accepted proposal and `### Gate`
      counted answered: Apply, and Comment on every `AC-IMPACT` ticket. Only an external change
      is stale here. After this run's own `record --bootstrap`, and on a touched epic, apply the
      re-derived diff when it makes the change the card's `change` line names, else the epic is
      stale; any other re-derived `DIFF` that differs from the card's is stale. A stale epic found
      inside Apply releases the `apply` section as Apply's end does first. Then
      `### Notion epic` and `### Tickets` as new-info runs them.

   **A stale epic** stops the loop:
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" apply-end --card <card> --outcome stale`, then
   steps 5 and 7, then step 8. **When new-info's own stop rules end the loop** (a held lock, a
   rejected push, a conflicting rebase): `apply-end --card <card> --outcome discarded`, then
   steps 5 and 7.
5. Return the primary to the recorded ref, on every path past step 3, under the lock:
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/primary_sync.py" take --project "$REPO_ROOT" --session <run id> --section apply --lock-only --wait 600`,
   then, when HEAD is not on the recorded branch, `git -C "$REPO_ROOT" checkout <branch>`, or for
   a detached start, when HEAD is not `<sha>`, `git -C "$REPO_ROOT" checkout --detach <sha>`; then
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/primary_sync.py" release --project "$REPO_ROOT" --session <run id>`.
   A take that exits 1 leaves the primary where it is; say so in the report.
6. Only when no stop above ended the card (every epic of every fact applied, or skipped by
   new-info's `### Read`):
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" apply-end --card <card> --outcome applied`.
7. new-info's `## Report` and result write.
8. After a stale stop only, once the report is out: run `--offer` again for the facts and epics
   that did not land, each scoped with `--epic`, for a new card; never a diff the owner has not
   seen.

## Replies

To a card, the one most recently shown:

- a plain yes (`yes`, `ok`, `go ahead`, …) → call the Skill tool with
  `notion-dev:new-info --apply <card>`. When the guard refuses it, follow its reason. When the
  call is denied or blocked by anything else, the guard may already have confirmed the card:
  if `offer.py pending` lists it, run `apply-end --card <card> --outcome discarded`; tell the owner.
- any other yes (`sure`, `yep`, …) → show the same card text again and ask for a plain `yes`;
  no new `--offer` and no new check.
- `no`, or a correction (anything else, a `no` that names a change included) → cancel the card
  first. If `offer.py pending` lists it (confirmed, waiting for a commit):
  `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" apply-end --card <card> --outcome discarded`.
  Otherwise `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/offer.py" discard`.
  After a `no`, only the facts it names are declined (a bare `no`: every fact on that card);
  a fact on a cancelled card that the reply did not name stays offerable. After a correction,
  `--offer` again with the corrected facts for a new card.
  When the reply names a fact on an older card that `offer.py pending` lists, cancel that card
  too, `apply-end --card <that card> --outcome discarded`, and `--offer` its other facts again.
