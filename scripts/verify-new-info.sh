#!/usr/bin/env bash
# /notion-dev:new-info — route one fact to every epic brief it affects.
#
# Spec: docs/superpowers/specs/2026-09-14-new-info-design.md
#
# A fact learned between ticket resolutions ("the customer deployed v1.4.2")
# used to reach the epic briefs only by hand. Now one command judges every
# brief against the fact, applies the change through epic-doc's new `note`
# operation (propose, gate, apply), commits it to the epic branch under the
# same preconditions `record --bootstrap` uses, appends a dated entry to the
# Notion epic's `## Notes`, and comments on the tickets a cleared thread freed.
# It never edits a ticket body and never runs the post-merge hooks.
#
# All of that is prose, and prose reverts by accident. Like verify-epic-doc.sh
# this asserts a standing invariant: no baseline, no version floor beyond the
# one release this change shipped in.
#
# Run from anywhere: ./scripts/verify-new-info.sh
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh
. ./scripts/lib/instruction-view.sh

ND=plugins/notion-dev
NI=$ND/commands/new-info.md
ED=$(instruction_view epic-doc)
TSSTY=$ND/skills/ticket-system/references/styling.md
SIG=$ND/skills/issue-log/references/signatures.md
README=$ND/README.md
MANIFEST=$ND/.claude-plugin/plugin.json

# ---------------------------------------------------------------------------
echo "== new-info.md: command contract =="
# ---------------------------------------------------------------------------
if [ -f "$NI" ]; then
  L=$(total_lines "$NI")
  S0=$(find_line "$NI" 1 "$L" '^## Scope$')
  P0=$(find_line "$NI" 1 "$L" '^## Per epic$')
  PR=$(find_line "$NI" 1 "$L" '^## `--pr`$')
  RP=$(find_line "$NI" 1 "$L" '^## Report$')

  assert_absent "new-info.md opens to the model (no \`disable-model-invocation\`)" "$NI" 1 5 '^disable-model-invocation'
  # Why it runs by four named paths only, and where a ticket run's candidate fact goes instead.
  assert_present "new-info: four paths only, for its reach and for provenance, with the hand-off in \`references/record.md\`" \
    "$NI" 1 "$L" 'four paths only.*reach.*provenance.*`references/record\.md`, "Cross-epic facts"'
  assert_has "new-info: \`--epic <id>\` restricts the scope"        "$NI" '`--epic <id>` (repeatable'
  assert_has "new-info: \`--non-interactive\` never pauses"         "$NI" '`--non-interactive`: never pause'
  assert_has "new-info: \`--pr\` lands through one pull request"    "$NI" '`--pr`: land through one pull request'
  assert_has "new-info: the fact is truncated to \`<short fact>\`"  "$NI" 'Derive `<short fact>`'

  if [ -n "$S0" ] && [ -n "$P0" ] && [ -n "$PR" ] && [ -n "$RP" ]; then
    # preconditions
    # 2.0.0: review-and-merge needs no external skill, so --pr no longer probes one, and a
    # `dependencies` block in the config is ignored rather than gating anything.
    assert_has "new-info ignores a \`dependencies\` block and requires no build-flow plugin" \
      "$NI" 'and a `dependencies` block in the config is ignored'
    assert_lacks "new-info no longer requires \`superpowers:receiving-code-review\`" \
      "$NI" 'superpowers:receiving-code-review'
    assert_present "apply: fast-forwards the epic branch after the lock, not in preconditions (\`primary_sync.py\` \`take\`)" \
      "$NI" "$P0" "$PR" 'primary_sync\.py" take --project "\$REPO_ROOT" --session <run id> --section apply'
    assert_present "preconditions: a non-epic id stops the run (\`is not an epic container\`)" \
      "$NI" 1 "$S0" 'is not an epic container'
    assert_present "new-info: a ticket run routes only through \`references/fact-routing.md\`" \
      "$NI" 1 "$S0" 'routes a candidate fact only through `references/fact-routing\.md`'
    assert_present "new-info: \`--route <file>\` must be the only argument" \
      "$NI" 1 "$S0" '^- `--route <file>`: .*It must be the only argument'
    # several facts per invocation: Claude Code expands only the prompt's opening command,
    # so a second pasted /notion-dev:new-info line reaches this command as argument text.
    assert_present "several facts: each line opening with \`/notion-dev:new-info\` (or \`/new-info\`) starts a new segment" \
      "$NI" 1 "$S0" 'every line whose first token is `/notion-dev:new-info` \(or `/new-info`\) starts a new segment'
    assert_present "several facts: a segment's \`--epic\` ids scope that fact alone (\`EPICS\` is per fact)" \
      "$NI" 1 "$S0" 'its `--epic` ids scope that fact alone, so `EPICS` is per fact'
    assert_present "several facts: \`--non-interactive\` and \`--pr\` in any segment apply to the whole run" \
      "$NI" 1 "$S0" '`--non-interactive` and `--pr` in any segment apply to the whole run'
    assert_present "several facts: \`## Scope\` and \`## Per epic\` run once per fact in \`FACTS\`, in order" \
      "$NI" 1 "$S0" '`## Scope` and `## Per epic` run once for each fact in `FACTS`, in order'
    assert_present "several facts: a segment with an empty \`<information>\` fails the whole run before anything is touched" \
      "$NI" 1 "$S0" 'A segment whose `<information>` is empty fails the whole run with usage before anything is touched'
    assert_present "several facts: one \`<run id>\` (one lock holder), one \`<noteBranch>\` and PR under \`--pr\`, one report and closeout" \
      "$NI" 1 "$S0" 'one `<run id>` and therefore one lock holder, under `--pr` one `<noteBranch>` and one pull request, and one report and closeout'
    assert_present "several facts: each fact has its own \`<short fact>\`; under \`--pr\` the \`<noteBranch>\` slug and PR title take the first fact's" \
      "$NI" 1 "$S0" 'Derive `<short fact>`.*Each fact has its own; under `--pr` the run.s single `<noteBranch>` slug and PR title take the first fact.s'
    assert_present "several facts: the epic guard checks every fact's \`EPICS\` before anything is touched" \
      "$NI" 1 "$S0" "^\\*\\*Epic guard\\.\\*\\* Every id in every fact's \`EPICS\`"
    assert_present "several facts: \"First epic\" in \`### Apply\` is the run's first Apply, across facts" \
      "$NI" 1 "$S0" '"First epic" in `### Apply` means the run.s first Apply'
    assert_present "several facts: a stop that ends the epic loop ends the remaining facts too (\`skipped — <the same reason>\`)" \
      "$NI" 1 "$S0" 'ends the run.s remaining facts too.*`skipped — <the same reason>`'
    assert_present "several facts: the \`--non-interactive\` run does not end its turn between facts" \
      "$NI" 1 "$S0" '`--non-interactive`: never pause.*between facts'
    # scope
    assert_present "scope: briefs are listed from \`origin/<epicBranch>\`" \
      "$NI" "$S0" "$P0" 'ls-tree -r --name-only origin/<epicBranch> -- <knowledge\.dir>/epic/'
    assert_present "scope: briefs are filtered by \`<KEY>-<n>-*.md\`" \
      "$NI" "$S0" "$P0" 'filtered to `<KEY>-<n>-\*\.md`'
    assert_present "scope: brief-less open epics come from \`findEpics()\`" \
      "$NI" "$S0" "$P0" 'findEpics\(\)'
    assert_present "scope: a closed epic is skipped as \`epic closed\`" \
      "$NI" "$P0" "$PR" 'reason `epic closed`'
    # per epic
    assert_present "per epic: reads through \`notion-dev:knowledge\` \`retrieve(<epic-id>)\`" \
      "$NI" "$P0" "$PR" 'notion-dev:knowledge. skill, operation .retrieve\(<epic-id>\)'
    assert_present "scope: under \`--pr\`, a later fact lists \`<noteBranch>\` too, for a brief an earlier fact bootstrapped" \
      "$NI" "$S0" "$P0" 'Under `--pr`, once `<noteBranch>` exists.*list `<noteBranch>` as well and take the union'
    assert_present "read: a later fact under \`--pr\` takes \`EPIC_CONTEXT\` from \`<noteBranch>:<brief path>\`, never \`HEAD\`" \
      "$NI" "$P0" "$PR" '^\*\*A later fact under `--pr` reads the note branch\.\*\*.*take `EPIC_CONTEXT` from `git -C \$REPO_ROOT show <noteBranch>:<brief path>` and set `BOOTSTRAP` false. Name the branch ref, never `HEAD`'
    assert_present "read: the note-branch read applies only when \`origin/<epicBranch>..<noteBranch>\` touched the brief" \
      "$NI" "$P0" "$PR" 'git -C \$REPO_ROOT log --format=%H origin/<epicBranch>\.\.<noteBranch> -- <brief path>` is non-empty'
    assert_present "per epic: proposes through \`note(<fact>, <epic-id>)\`" \
      "$NI" "$P0" "$PR" 'operation `note\(<fact>, <epic-id>\)`, passing'
    assert_present "per epic: applies through \`note --apply <epic-id>\`" \
      "$NI" "$P0" "$PR" 'operation `note --apply <epic-id>`, passing'
    assert_present "per epic: bootstraps an affected brief-less epic with \`record --bootstrap <epic-id>\`" \
      "$NI" "$P0" "$PR" 'operation `record --bootstrap <epic-id>`, passing'
    assert_present "gate: \`Apply\` / \`Skip\` / \`Revise\`" \
      "$NI" "$P0" "$PR" '\*\*Apply\*\* \(default\), \*\*Skip\*\*, \*\*Revise\*\*'
    assert_present "gate: AC impact offers \`Comment\` / \`Nothing\`, never an edit" \
      "$NI" "$P0" "$PR" '\*\*Comment\*\* \(default\) / \*\*Nothing\*\*'
    assert_present "apply: a byte-identical brief skips the Notion note and the comments" \
      "$NI" "$P0" "$PR" 'a re-run must not append a second Notion note'
    assert_count "apply: a rejected push stops the loop (\`earlier push rejected\`) (cited twice on purpose: a rejected note-apply push, and a rejected capture push obeying the same rule)" \
      "$NI" "$P0" "$PR" 'skipped — earlier push rejected' 2
    assert_present "notion: appends to the epic's \`Notes\` via \`appendToSection\`" \
      "$NI" "$P0" "$PR" 'appendToSection\(EPIC_ID, "Notes", <entry>\)'
    assert_present "notion: the Resolution Log is never written here" \
      "$NI" "$P0" "$PR" '`## Resolution Log` is never written here'
    assert_present "tickets: comments via \`postComment\`" \
      "$NI" "$P0" "$PR" 'postComment\(<id>, <text>\)'
    assert_has   "tickets: the plugin never edits a ticket body" "$NI" 'never edits a ticket body'
    assert_lacks "new-info never calls \`upsertSection\`"        "$NI" 'upsertSection'
    # --pr
    assert_present "pull-request path: cuts \`<noteBranch>\` from \`origin/<epicBranch>\`" \
      "$NI" "$PR" "$RP" 'checkout -b <noteBranch> origin/<epicBranch>'
    assert_present "pull-request path: every apply carries \`--branch <noteBranch>\`" \
      "$NI" "$PR" "$RP" 'carries `--branch <noteBranch>`'
    assert_present "pull-request path: ancestry replaces remote equality (\`merge-base --is-ancestor\`)" \
      "$NI" "$PR" "$RP" 'merge-base --is-ancestor origin/<epicBranch> HEAD'
    assert_present "pull-request path: pushes the note branch once (\`git push -u origin <noteBranch>\`)" \
      "$NI" "$PR" "$RP" 'git push -u origin <noteBranch>'
    assert_present "pull-request path: opens the pull request with \`--body-file -\`" \
      "$NI" "$PR" "$RP" 'gh pr create --base <epicBranch> --body-file -'
    assert_present "pull-request path: drives the pull request through \`notion-dev:review-and-merge\`" \
      "$NI" "$PR" "$RP" '`notion-dev:review-and-merge <pr>'
    assert_present "pull-request path: \`**Several facts on one epic.**\` gets one Notion entry and one comment per ticket" \
      "$NI" "$PR" "$RP" '\*\*Several facts on one epic\.\*\*.*gets \*\*one\*\* Notion entry, not one per fact.*one comment'
    assert_present "pull-request path: the PR body lists every fact, each with the epics it changed and their \`REASON\`" \
      "$NI" "$PR" "$RP" 'the body listing every fact and, under each, every epic it changed with its `REASON`'
    assert_present "pull-request path: with several facts the PR title carries \`(+<n> more)\`" \
      "$NI" "$PR" "$RP" 'docs\(epic\): new info — <short fact>`.*` \(\+<n> more\)`'
    assert_present "pull-request path: returns to the epic branch with \`pull --ff-only\`" \
      "$NI" "$PR" "$RP" 'pull --ff-only origin <epicBranch>'
    # --route
    RT=$(find_line "$NI" "$PR" "$L" '^## `--route`$')
    if [ -n "$RT" ]; then
      assert_present "--route: loads the facts only through \`route-view\`, stopping on a non-zero exit" \
        "$NI" "$RT" "$RP" 'workflow\.py" route-view --route <file>`.*A non-zero exit stops the run before anything is touched'
      assert_present "--route: \`gate: false\` takes the non-interactive branch, \`gate: true\` (human or \`unverifiable\`) the interactive one with its \`Source: <source>, <verdict> — <citation>\`" \
        "$NI" "$RT" "$RP" 'An entry with `gate: false`.*non-interactive branch.*An entry with `gate: true` — a human-sourced fact or one the check found `unverifiable`.*`Source: <source>, <verdict> — <citation>`'
      assert_present "--route: the Notion entry carries a \`**Source:**\` line" "$NI" "$RT" "$RP" 'The `### Notion epic` entry gains a line after `\*\*Fact:\*\*`: `\*\*Source:\*\* routed from the <ticket> run'
      assert_present "--route: no \`notion-dev:session-closeout\` of its own" "$NI" "$RT" "$RP" 'do not invoke `notion-dev:session-closeout`'
      assert_present "gate: under \`--route\`, step 2 decides each fact's branch" "$NI" "$P0" "$PR" '^Under `--route`, `## \\`--route\\`` step 2 decides'
    else
      bad "new-info.md: could not locate the \`## --route\` heading"
    fi
    # report
    assert_lacks "new-info.md never mentions \`postMergeHooks\` — capture is invoked directly per epic, not deferred to a hook" \
      "$NI" 'postMergeHooks'
    assert_present "report: per-epic line reports the knowledge capture outcome (\`knowledge: <captured\`)" \
      "$NI" "$RP" "$L" 'knowledge: <captured'
    assert_present "report: per-fact items under a \`Fact <i>/<n>: <short fact>\` heading" \
      "$NI" "$RP" "$L" 'once per fact, in order, under a `Fact <i>/<n>: <short fact>` heading'
    assert_present "report: ends with the closeout workspace pass" \
      "$NI" "$RP" "$L" 'invoke the \*\*workspace pass\*\* of the .notion-dev:session-closeout'
    assert_present "report: the \`CLOSEOUT:\` block closes the report" \
      "$NI" "$RP" "$L" '`CLOSEOUT:` block verbatim'
    assert_has "new-info cites \`partial:new-info\`" \
      "$NI" 'record `partial:new-info` per `notion-dev:issue-log`'
  else
    bad "new-info.md: could not locate the Scope / Per epic / --pr / Report headings"
  fi
else
  bad "missing: $NI"
fi

# ---------------------------------------------------------------------------
echo "== epic-doc: the note operation =="
# ---------------------------------------------------------------------------
if [ -f "$ED" ]; then
  L=$(total_lines "$ED")
  N0=$(find_line "$ED" 1 "$L" '^## `note\(')
  assert_present "epic-doc description names \`/notion-dev:new-info\`" "$ND/skills/epic-doc/SKILL.md" 1 4 'notion-dev:new-info'
  assert_present "epic-doc has the \`note(\` operation heading" "$ED" 1 "$L" '^## `note\('
  if [ -n "$N0" ]; then
    assert_present "note: propose \`Writes nothing\`" "$ED" "$N0" "$L" '^\*\*Writes nothing\.\*\*'
    assert_present "note: the four relevance tests start with \`Clears a thread\`" \
      "$ED" "$N0" "$L" '^1\. \*\*Clears a thread\.\*\*'
    assert_present "note: test 4 is \`Changes what can be started\`" \
      "$ED" "$N0" "$L" '^4\. \*\*Changes what can be started\.\*\*'
    assert_present "note: proposal block states \`NOTE: affected | unaffected\`" \
      "$ED" "$N0" "$L" '^NOTE: affected \| unaffected'
    assert_present "note: proposal block carries \`REPLACED:\`" "$ED" "$N0" "$L" '^REPLACED: '
    assert_present "note: proposal block carries \`AC-IMPACT:\`" "$ED" "$N0" "$L" '^AC-IMPACT: '
    assert_present "note: proposal block carries \`DIFF:\`"      "$ED" "$N0" "$L" '^DIFF:'
    assert_present "note: apply returns \`UNBLOCKED:\`"          "$ED" "$N0" "$L" '^UNBLOCKED: '
    assert_present "note: the apply phase has its own heading (\`note --apply <epic-id>\`)" \
      "$ED" "$N0" "$L" '^### Apply — `note --apply <epic-id>`$'
    assert_present "note: preconditions are \`record --bootstrap\`'s, by reference" \
      "$ED" "$N0" "$L" 'exactly `record --bootstrap`.s precondition block'
    assert_absent "note: never restates record's assertion commands (\`rev-parse --abbrev-ref HEAD\`)" \
      "$ED" "$N0" "$L" 'rev-parse --abbrev-ref HEAD'
    assert_present "note: on the note branch, ancestry replaces remote equality (\`merge-base --is-ancestor\`)" \
      "$ED" "$N0" "$L" 'merge-base --is-ancestor origin/<epicBranch> HEAD'
    assert_count "note region cites \`--branch <noteBranch>\` twice: the context line and the swapped-assertion clause" \
      "$ED" "$N0" "$L" '--branch <noteBranch>' 2
    assert_present "note: a byte-identical brief commits nothing (\`git diff --cached --quiet\`)" \
      "$ED" "$N0" "$L" 'git diff --cached --quiet -- <brief path>'
    assert_present "note: commits \`docs(epic): note\` through the write path's pathspec" \
      "$ED" "$N0" "$L" 'through `## The write path`.*docs\(epic\): note <KEY>-<n> — <short fact>.*the same pathspec'
    assert_present "note: a rejected push is never forced" "$ED" "$N0" "$L" 'do not force'
  else
    bad "epic-doc: could not locate the note heading"
  fi
else
  bad "epic-doc skill missing: $ED"
fi

# ---------------------------------------------------------------------------
echo "== ticket-system, issue-log =="
# ---------------------------------------------------------------------------
assert_has "ticket-system palette has the \`Notes\` row written by \`/notion-dev:new-info\`" \
  "$TSSTY" '| `Notes` | `/notion-dev:new-info` |'
assert_has "signature registry has the \`partial:new-info\` row" "$SIG" '| `partial:new-info` |'

# ---------------------------------------------------------------------------
echo "== ticket runs hand cross-epic facts to the user =="
# ---------------------------------------------------------------------------
REC=$ND/references/record.md; LR=$(total_lines "$REC")
CF=$(find_line "$REC" 1 "$LR" '^\*\*Cross-epic facts\.\*\*'); CE=""
[ -n "$CF" ] && CE=$(find_line "$REC" "$CF" "$LR" '^Release the lock\.')
if [ -n "$CF" ] && [ -n "$CE" ]; then
  assert_present "record.md: never invoke \`/notion-dev:new-info\` through the Skill tool" "$REC" "$CF" "$CE" '^never invoke `/notion-dev:new-info` through the Skill tool\.'
  assert_present "record.md: the record routine never writes another epic's brief or Notion page" "$REC" "$CF" "$CE" '^write another epic.s brief or Notion page here, and$'
  assert_present "record.md: a \`NEW-INFO:\` block, \`NEW-INFO: none\` when empty" "$REC" "$CF" "$CE" 'one `NEW-INFO:` block, `NEW-INFO: none` when empty'
  assert_order "record.md: each hand-off carries fact, evidence, epics and a \`run:\` line for \`/notion-dev:new-info\`" "$REC" "$CF" "$CE" \
    fact '^- fact: ' evidence '^  evidence: ' epics '^  epics: ' route '^  route: routed — <outcome> \| handed off — <reason>$' run '^  run: /notion-dev:new-info "<fact>"'
  assert_present "record.md: \`run:\` appears only on a handed-off fact" "$REC" "$CF" "$CE" '^`run:` appears only on a handed-off fact'
  assert_present "record.md: each handed-off fact is a closeout \`blocked:\` item" "$REC" "$CF" "$CE" '^handed-off fact is a closeout `blocked:` item'
  assert_present "record.md: after the lock is released, the routing step reads \`references/fact-routing.md\` once" "$REC" "$CE" "$LR" \
    '^`\$\{CLAUDE_PLUGIN_ROOT\}/references/fact-routing\.md` once and run it before the closeout'
  assert_order "record.md: the lock is released before \`**Route the facts.**\`" "$REC" "$CF" "$LR" \
    release '^Release the lock\.$' route '^\*\*Route the facts\.\*\* With the lock released'
  assert_present "record.md: several \`run:\` lines pasted into one prompt run as one \`/notion-dev:new-info\` invocation" "$REC" "$CF" "$CE" '^one prompt run as one `/notion-dev:new-info` invocation'
else
  bad "record.md: could not locate the \`**Cross-epic facts.**\` section that new-info.md cites"
fi

# ---------------------------------------------------------------------------
echo "== fact-routing.md: a routed fact is checked, decided by script, and bounded =="
# ---------------------------------------------------------------------------
FR=$ND/references/fact-routing.md
if [ -f "$FR" ]; then
  LF=$(total_lines "$FR")
  F2=$(find_line "$FR" 1 "$LF" '^## 2\. Check them independently$')
  F3=$(find_line "$FR" 1 "$LF" '^## 3\. Decide$')
  F4=$(find_line "$FR" 1 "$LF" '^## 4\. Route$')
  F5=$(find_line "$FR" 1 "$LF" '^## 5\. Report$')
  if [ -n "$F2" ] && [ -n "$F3" ] && [ -n "$F4" ] && [ -n "$F5" ]; then
    assert_present "fact-routing: never invoke \`/notion-dev:new-info\` through the Skill tool from a ticket run" \
      "$FR" 1 "$F2" '^Never invoke `/notion-dev:new-info` through the Skill tool from a ticket run'
    assert_present "fact-routing: the check is a \`prepare --role fact-check --file facts=<facts.json>\` worker" \
      "$FR" "$F2" "$F3" 'runtime\.py" --state "\$RUNTIME_STATE" prepare --role fact-check --file facts=<facts\.json>$'
    assert_present "fact-routing: the checker is \`**read-only**\`" "$FR" "$F2" "$F3" '^\*\*read-only\*\*: `git` and `gh` reads'
    assert_present "fact-routing: the checker gets nothing from the run (not context.md, not the plan, not this conversation)" \
      "$FR" "$F2" "$F3" 'It gets nothing else from this run: not context\.md, not the plan, not this$'
    assert_present "fact-routing: the result is \`accept\`ed before routing" "$FR" "$F2" "$F3" 'then read the result and `runtime\.py accept` it'
    assert_present "fact-routing: an unfinished check hands off every fact as \`check unavailable — <cause>\`" \
      "$FR" "$F2" "$F3" '`check unavailable — <cause>`, and record `partial:fact-routing`'
    assert_present "fact-routing: the parent never checks the facts itself" "$FR" "$F2" "$F3" '^Never check the facts yourself instead'
    assert_present "fact-routing: \`fact-route\` decides, with \`--own-epic\` and \`--non-interactive\`" \
      "$FR" "$F3" "$F4" 'workflow\.py" fact-route --state "\$RUNTIME_STATE" --worker <id> --own-epic <.*> \[--non-interactive\]'
    assert_present "fact-routing: at most \`**3**\` routed facts per run" "$FR" "$F3" "$F4" 'anything beyond \*\*3\*\* routed facts'
    assert_present "fact-routing: a \`human\` or \`unverifiable\` fact routes only through the gate of an interactive run" \
      "$FR" "$F3" "$F4" '^- \*\*Routed through the gate\*\*: a `human` or `unverifiable` fact in an interactive run'
    assert_present "fact-routing: a \`human\` or \`unverifiable\` fact is handed off in a non-interactive run" \
      "$FR" "$F3" "$F4" '^  `human` or `unverifiable` fact in a non-interactive run'
    assert_present "fact-routing: \`route-view\` refuses an edited \`route.json\`" "$FR" "$F3" "$F4" '^Never edit `route\.json`: `route-view` refuses'
    assert_present "fact-routing: new-info runs inline with \`--route\` and nothing else" \
      "$FR" "$F4" "$F5" 'arguments `--route <runtime dir>/route\.json` and nothing else'
    assert_present "fact-routing: a handed-off fact keeps its \`run:\` line" "$FR" "$F5" "$LF" '^- `route: handed off — <reason>` — keeps its `run:` line'
  else
    bad "fact-routing.md: could not locate its numbered step headings"
  fi
else
  bad "missing: $FR"
fi
assert_has "signature registry has the \`partial:fact-routing\` row" "$SIG" '| `partial:fact-routing` |'

# ---------------------------------------------------------------------------
echo "== bundle-only fallback =="
# ---------------------------------------------------------------------------
BO=$ND/references/bundle-only.md
assert_has "new-info: a fact no epic takes goes to \`references/bundle-only.md\`" "$NI" '`${CLAUDE_PLUGIN_ROOT}/references/bundle-only.md`'
assert_has "new-info: a \`failed\` bundle-only save is not a resolved run" "$NI" 'no bundle-only save reads `failed`'
if [ -f "$BO" ]; then
  assert_has "bundle-only: triggers on \`unaffected\`" "$BO" '`unaffected`, `epic closed` or `not an epic`'
  assert_has "bundle-only: a user Skip suppresses it" "$BO" 'the user chose **Skip**'
  assert_has "bundle-only: interactive asks **Save** / **Skip**" "$BO" '`AskUserQuestion` — **Save** (default) / **Skip**'
  assert_has "bundle-only: \`--non-interactive\` and \`gate: false\` save unasked" "$BO" '`--non-interactive`, and `--route` with `gate: false`'
  # The same line new-info's `--route` gate prints: an `unverifiable` fact is not human-sourced.
  assert_present "bundle-only: \`--route\` with \`gate: true\` prints \`Source: <source>, <verdict> — <citation>\`" \
    "$BO" 1 "$(total_lines "$BO")" '`--route` with `gate: true`, print `Source: <source>, <verdict> — <citation>` above it'
  assert_absent "bundle-only: no gate line hard-codes \`Source: human\`" "$BO" 1 "$(total_lines "$BO")" 'Source: human'
  assert_has "bundle-only: captures with \`capture --fact <fact>\` and no epic" "$BO" '`capture --fact <fact>` with **no epic id**'
  assert_has "bundle-only: \`--lock-only\` under \`--pr\`" "$BO" 'with `--lock-only` under `--pr`'
  assert_has "bundle-only: cuts the branch only when \`rev-parse --verify\` fails" "$BO" 'rev-parse --verify --quiet refs/heads/<noteBranch>'
  assert_has "new-info: Apply cuts the branch only when \`rev-parse --verify\` fails" "$NI" 'rev-parse --verify --quiet refs/heads/<noteBranch>'
  assert_has "bundle-only: takes the lock with \`--section apply\`" "$BO" '--section apply --wait 600'
  assert_has "bundle-only: releases the lock with \`release\`" "$BO" 'primary_sync.py" release'
  assert_has "bundle-only: commit subject \`docs(knowledge): note — <short fact>\`" "$BO" '`docs(knowledge): note — <short fact>`'
  assert_has "bundle-only: creates \`<noteBranch>\` when none exists" "$BO" 'checkout -b <noteBranch> origin/<epicBranch>'
  assert_has "bundle-only: a rejected push stops the run" "$BO" 'rejected push stops the run'
else
  bad "missing: $BO"
fi

# ---------------------------------------------------------------------------
echo "== README and release =="
# ---------------------------------------------------------------------------
assert_has "README documents \`/notion-dev:new-info\`"        "$README" '| `/notion-dev:new-info'
assert_has "README Epic docs has the \`New information\` bullet" "$README" '- **New information.**'
assert_version_above "notion-dev version bumped above the pre-change 0.22.0" "$MANIFEST" 0.22.0
assert_has "CHANGELOG records the bundle-only release" "$ND/CHANGELOG.md" '## 2.1.0'

echo
if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "$fails CHECK(S) FAILED"
  echo
  echo "This harness pins the new-info contract (spec: docs/superpowers/specs/2026-09-14-new-info-design.md)."
  echo "If a failure above is a deliberate change to that contract, change the"
  echo "assertion with it — in the same commit, with the reasoning."
fi
exit $(( fails > 0 ? 1 : 0 ))
