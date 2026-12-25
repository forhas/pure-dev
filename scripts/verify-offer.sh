#!/usr/bin/env bash
# new-info from any session (spec §2, §3, §5, §7, §8): the model offers facts on one card and
# records them only through a guarded `--apply`. A standing invariant, not a change-scoped check:
# the mechanism half (cards, confirmation, staleness, the guard, the prompt record) is
# unit-tested; the instruction half (references/offer.md, new-info's opening, the hook wiring)
# is pinned here by mechanism.
#
# Spec: docs/superpowers/specs/2026-12-24-new-info-in-session-design.md
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
OF=$ND/references/offer.md; NI=$ND/commands/new-info.md; HK=$ND/hooks/hooks.json
REC=$ND/references/record.md

echo "== offer.py and its unit tests =="
PYBIN=${KNOWLEDGE_PY:-python3}
# By module name, not a discover pattern: a pattern that matches no file runs nothing and passes.
if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_offer; then
  ok "offer.py: cards, plain yes, confirmation, staleness, verdicts, guard, prompt record"
else
  bad "offer.py: cards, plain yes, confirmation, staleness, verdicts, guard, prompt record"
fi
# Named, so deleting a test cannot pass: a confirmed card waiting for a commit survives discard
# and a new card; only the plain-yes verdict of a prompt is stored, never its text; a record
# without that verdict confirms nothing; `pending` lists the waiting cards; an `unverifiable`
# fact reaches the card marked so.
for t in test_discard_keeps_confirmed test_new_card_keeps_confirmed test_stored_prompt_is_only_the_verdict \
         test_record_without_yes_does_not_confirm test_pending_lists_confirmed_cards \
         test_unverifiable_fact_is_recorded_and_marked; do
  if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest "test_offer.OfferTests.$t" 2>/dev/null; then
    ok "offer.py: $t"
  else
    bad "offer.py: $t"
  fi
done

echo "== references/offer.md =="
if [ -f "$OF" ]; then
  LO=$(total_lines "$OF")
  W0=$(find_line "$OF" 1 "$LO" '^## When to offer$')
  O0=$(find_line "$OF" 1 "$LO" '^## `--offer`$')
  A0=$(find_line "$OF" 1 "$LO" '^## `--apply <card>`$')
  R0=$(find_line "$OF" 1 "$LO" '^## Replies$')
  if [ -n "$W0" ] && [ -n "$O0" ] && [ -n "$A0" ] && [ -n "$R0" ] \
     && [ "$W0" -lt "$O0" ] && [ "$O0" -lt "$A0" ] && [ "$A0" -lt "$R0" ]; then
    assert_present "any other question to the owner first runs \`offer.py discard\`" "$OF" "$W0" "$O0" \
      'offer\.py" discard'
    assert_order "every stopping point runs \`offer.py pending\` and retries \`--apply <card>\` for each listed card" "$OF" "$W0" "$O0" \
      "\`offer.py pending\`" 'offer\.py" pending`: it lists the cards' \
      "retry \`--apply <card>\` for each" 'retry `--apply <card>` for each'
    assert_present "the offer's fact-check is a session-scoped run (\`--ticket offer\`)" "$OF" "$O0" "$A0" \
      'init --run <check id> --ticket offer'
    assert_present "an \`unverifiable\` fact continues to the card, marked so" "$OF" "$O0" "$A0" \
      '`unverifiable` fact \(evidence the checker cannot reach\) continues to the card marked so'
    assert_order "--offer: check, verdicts, brief blobs, the card, then the turn ends" "$OF" "$O0" "$A0" \
      "\`prepare --role fact-check\`" 'prepare --role fact-check' \
      "\`offer.py verdicts\`" 'offer\.py" verdicts --state' \
      "\`rev-parse origin/<epicBranch>:\`" 'rev-parse origin/<epicBranch>:<brief path>' \
      "\`offer.py card --input\`" 'offer\.py" card --input' \
      "end the turn" 'and end the turn'
    assert_order "--apply: begin, wait on dirt, record the ref, fetch and check staleness, the stale stop, restore under a lock, applied, re-offer" "$OF" "$A0" "$R0" \
      "\`offer.py apply-begin\`" 'offer\.py" apply-begin --card' \
      "\`--outcome waiting\`" '--outcome waiting' \
      "\`branch --show-current\`" 'branch --show-current' \
      "\`fetch -q origin <epicBranch>\`" 'fetch -q origin <epicBranch>' \
      "\`offer.py stale\`" 'offer\.py" stale --card' \
      "\`--outcome stale\`" '--outcome stale' \
      "a \`--lock-only\` apply take" 'primary_sync\.py" take --project "\$REPO_ROOT" --session <run id> --section apply --lock-only --wait 600' \
      "\`checkout <branch>\`" 'git -C "\$REPO_ROOT" checkout <branch>' \
      "\`checkout --detach <sha>\`" 'checkout --detach <sha>' \
      "\`primary_sync.py release\`" 'primary_sync\.py" release --project' \
      "\`--outcome applied\`" '--outcome applied' \
      "a stale stop re-runs \`--offer\`" '^8\. After a stale stop only.*run `--offer` again'
    assert_present "a touched epic's bootstrap or path mismatch is not stale" "$OF" "$A0" "$R0" \
      'on a touched epic, where this run.s own bootstrap or apply explains the mismatch'
    assert_present "a touched epic applies the re-derived diff that makes the card's change" "$OF" "$A0" "$R0" \
      'record --bootstrap`, and on a touched epic, apply the$'
    assert_present "the restore step checks a detached start out by sha (\`--detach\`)" "$OF" "$A0" "$R0" \
      'checkout --detach <sha>'
    assert_present "a reply other than a plain yes (\`sure\`, \`yep\`) re-shows the same card" "$OF" "$R0" "$LO" \
      '^- any other yes \(`sure`, `yep`, …\) → show the same card text again'
    # A decline or correction cancels the card most recently shown even when it is confirmed
    # and waiting for a commit, else the withdrawn fact lands at the next stopping point.
    assert_order "a \`no\` or a correction cancels the card: a confirmed one by \`--outcome discarded\`, else \`offer.py discard\`" "$OF" "$R0" "$LO" \
      "a \`no\` or a correction" '^- `no`, or a correction' \
      "\`offer.py pending\` lists it" 'If `offer\.py pending` lists it \(confirmed, waiting for a commit\):$' \
      "\`--outcome discarded\`" 'offer\.py" apply-end --card <card> --outcome discarded`\.$' \
      "\`offer.py discard\`" '^  Otherwise `python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/offer\.py" discard`'
    assert_present "a denied or blocked \`--apply\` call ends a card the guard confirmed (\`--outcome discarded\`)" "$OF" "$R0" "$LO" \
      'if `offer\.py pending` lists it, run `apply-end --card <card> --outcome discarded`; tell the owner'
    assert_count "Replies cites \`--outcome discarded\` twice on purpose (a decline or correction; a blocked apply)" "$OF" "$R0" "$LO" \
      '--outcome discarded' 2
  else
    bad "offer.md: sections When to offer, \`--offer\`, \`--apply <card>\`, Replies present and in order"
  fi
else
  bad "offer.md exists (missing file: $OF)"
fi

echo "== new-info.md opens to the model =="
LN=$(total_lines "$NI")
assert_absent "new-info.md carries no \`disable-model-invocation\`" "$NI" 1 5 'disable-model-invocation'
assert_present "next-task.md stays user-invoked (\`disable-model-invocation: true\`)" "$ND/commands/next-task.md" 1 5 \
  '^disable-model-invocation: true$'
assert_present "the description says a model-started run passes \`--offer\` and resumes with \`--apply <card>\`" "$NI" 1 5 \
  '^description: .*`--offer`.*`--apply <card>`'
assert_present "the argument hint names \`--offer\` and \`--apply <card>\`" "$NI" 1 5 '^argument-hint: .*--offer.*--apply <card>'
assert_present "the description limits offers to a notion-dev project (\`.claude/notion-dev.config.json\`)" "$NI" 1 5 \
  '^description: .*only in a notion-dev project \(a repo with `\.claude/notion-dev\.config\.json`\)'
FP=$(find_line "$NI" 1 "$LN" '^Flag parsing:$')
SR=$(find_line "$NI" 1 "$LN" '^\*\*Standing rule')
if [ -n "$FP" ] && [ -n "$SR" ]; then
  assert_present "Flag parsing reads \`references/offer.md\` only for \`--offer\` / \`--apply <card>\`" "$NI" "$FP" "$SR" \
    '^- `--offer` / `--apply <card>`: .*references/offer\.md` only for these'
else
  bad "new-info.md: a Flag parsing list ending before the Standing rule"
fi

echo "== the hand-off from an interactive ticket run =="
assert_present "record.md offers handed-off facts through \`/notion-dev:new-info --offer\`" "$REC" 1 "$(total_lines "$REC")" \
  'through `/notion-dev:new-info --offer`'

echo "== the live probe =="
PR=scripts/analysis/probe-new-info-hooks.sh; LP=$(total_lines "$PR")
assert_absent "the live probe passes no permission-bypass flag" "$PR" 1 "$LP" 'bypassPermissions|dangerously'
assert_present "the live probe pre-approves only the Skill tool (\`--allowedTools Skill\`)" "$PR" 1 "$LP" \
  '^flags=\(-p --allowedTools Skill --plugin-dir'

echo "== hook wiring =="
LH=$(total_lines "$HK")
assert_present "hooks.json registers \`UserPromptSubmit\`" "$HK" 1 "$LH" '"UserPromptSubmit"'
assert_present "hooks.json guards the \`\"Skill\"\` tool" "$HK" 1 "$LH" '"matcher": "Skill"'

echo
if [ "$fails" -eq 0 ]; then echo "All checks passed."; else echo "$fails CHECK(S) FAILED"; fi
exit $(( fails > 0 ? 1 : 0 ))
