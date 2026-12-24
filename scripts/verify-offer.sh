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
# Named, so deleting the test cannot pass: a confirmed card waiting for a commit survives discard.
if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_offer.OfferTests.test_discard_keeps_confirmed 2>/dev/null; then
  ok "discard acts on proposed cards only (test_discard_keeps_confirmed)"
else
  bad "discard acts on proposed cards only (test_discard_keeps_confirmed)"
fi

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
    assert_present "the offer's fact-check is a session-scoped run (\`--ticket offer\`)" "$OF" "$O0" "$A0" \
      'init --run <check id> --ticket offer'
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
    assert_present "a plain \`no\` runs \`offer.py discard\`" "$OF" "$R0" "$LO" '^- `no` alone → `.*offer\.py" discard'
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

echo "== hook wiring =="
LH=$(total_lines "$HK")
assert_present "hooks.json registers \`UserPromptSubmit\`" "$HK" 1 "$LH" '"UserPromptSubmit"'
assert_present "hooks.json guards the \`\"Skill\"\` tool" "$HK" 1 "$LH" '"matcher": "Skill"'

echo
if [ "$fails" -eq 0 ]; then echo "All checks passed."; else echo "$fails CHECK(S) FAILED"; fi
exit $(( fails > 0 ? 1 : 0 ))
