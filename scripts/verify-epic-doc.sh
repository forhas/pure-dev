#!/usr/bin/env bash
# Epic docs — the per-epic markdown brief and /notion-dev:next-task.
#
# Spec: docs/superpowers/specs/2026-09-13-epic-doc-design.md
#
# A ticket under an epic used to read the Notion epic page for context. Now it
# reads one markdown brief from origin/<base> (skills/epic-doc, `read`), and every
# resolution rewrites that brief and commits it straight to base (`record`) —
# after the draft report is composed, before the closeout workspace pass, under
# the three assertions the post-merge hooks already use. /notion-dev:next-task
# reads the same brief and delegates the recommended ticket to /notion-dev:ticket.
#
# Every one of those is prose, and prose reverts by accident. Like
# verify-post-merge-ordering.sh this asserts a standing invariant: no baseline,
# no version floor beyond the one release this change shipped in.
#
# Run from anywhere: ./scripts/verify-epic-doc.sh
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh
. ./scripts/lib/instruction-view.sh

ND=plugins/notion-dev
ED=$(instruction_view epic-doc)
TS=$(instruction_view ticket-system)
TSREAD=$(instruction_view ticket-reads)
SIG=$ND/skills/issue-log/references/signatures.md
SCHEMA=$ND/schema/notion-dev.config.schema.json
README=$ND/README.md
MANIFEST=$ND/.claude-plugin/plugin.json

# ---------------------------------------------------------------------------
echo "== epic-doc: format owner =="
# ---------------------------------------------------------------------------
if [ -f "$ED" ]; then
  L=$(total_lines "$ED")
  for h in '## Why' '## Where we stand' '## Open threads' '## Decisions & constraints' '## Release obligations'; do
    assert_present "epic-doc template carries the \`$h\` heading" "$ED" 1 "$L" "^${h}\$"
  done
  # GitHub holds the plan (docs/superpowers/plans/2026-12-31-ticket-board.md): `brief-plan-out` takes these out of a brief.
  assert_absent "epic-doc template has no \`## Goal\`, \`Done when:\`, \`## Next\` and no status line" "$ED" 1 "$L" '^(## Goal|Done when:|## Next|Epic: .* Status: .*)$'
  assert_present "epic-doc says that a thread stops no ticket: \`tickets hold <KEY>-<n> --reason\` does" "$ED" 1 "$L" 'tickets hold <KEY>-<n> --reason'
  assert_present "epic-doc reads the goal with \`knowledge.py epic-goal --epic <KEY>-<n>\`" "$ED" 1 "$L" '`knowledge[.]py epic-goal --epic <KEY>-<n>`'
  assert_present "epic-doc names the soft budget" "$ED" 1 "$L" '^- [*][*]Budget:[*][*] both `convergence[.]briefBudget` lines'
  assert_has "epic-doc read path resolves the file by key, never slug" "$ED" '<KEY>-<n>-*.md'
  assert_has "epic-doc supports \`--bootstrap\`" "$ED" '--bootstrap'
  assert_has "epic-doc removes the seed with \`git rm\`" "$ED" 'git rm'
  R0=$(find_line "$ED" 1 "$L" '^## `read\(')
  R1=$(find_line "$ED" 1 "$L" '^## `record\(')
  # `read`'s own body ends where `## Bootstrap` begins; Bootstrap legitimately
  # runs `git ls-tree`/`git show` for the seed search, so the "read never
  # touches git directly" checks below must not spill into it.
  RB=$(find_line "$ED" 1 "$L" '^## Bootstrap')
  [ -n "$RB" ] || RB=$R1
  # `## The write path` sits between `## Bootstrap` and `## \`record(` and legitimately runs
  # `git commit`/`git push`, so the "read never commits/pushes" checks end there, not at R1.
  WP=$(find_line "$ED" 1 "$L" '^## The write path — every commit from the primary checkout$')
  [ -n "$WP" ] || WP=$R1
  # The record region ends where `note` begins (verify-new-info.sh owns that
  # section); without a note heading it runs to end of file as before.
  R2=$(find_line "$ED" 1 "$L" '^## `note\(')
  [ -n "$R2" ] || R2=$L
  if [ -n "$R0" ] && [ -n "$R1" ]; then
    assert_present "read: delegates the fetch to the \`notion-dev:knowledge\` skill, operation \`retrieve(<epic-id>, <ticket-title>?, <current-ticket-id>)\` — the id in the THIRD argument, where the signature puts it" \
      "$ED" "$R0" "$RB" 'notion-dev:knowledge. skill, operation .retrieve\(<epic-id>, <ticket-title>\?, <current-ticket-id>\)'
    assert_present "read: skips the fetch entirely — no fetch of any kind — when the caller supplies \`KNOWLEDGE_CONTEXT\`" \
      "$ED" "$R0" "$RB" 'KNOWLEDGE_CONTEXT. supplied by the caller.*no fetch of any kind'
    assert_absent "read: never runs \`git ls-tree\` itself — that fetch moved to \`retrieve\`" \
      "$ED" "$R0" "$RB" 'git ls-tree'
    assert_absent "read: never runs \`git show\` itself — that fetch moved to \`retrieve\`" \
      "$ED" "$R0" "$RB" 'git show'
    assert_present "the brief's branch is defined once as \`<epicBranch>\`" \
      "$ED" 1 "$R0" '^\*\*Branch\.\*\* The brief lives on .* called `<epicBranch>` below'
    assert_absent "epic-doc never reads \`origin/<git.baseBranch>\` directly" \
      "$ED" 1 "$L" 'origin/<git\.baseBranch>'
    assert_absent "read: never commits" "$ED" "$R0" "$WP" 'git commit'
    assert_absent "read: never pushes"  "$ED" "$R0" "$WP" 'git push'
    assert_present "record: asserts the primary is on the base branch" \
      "$ED" "$R1" "$R2" 'rev-parse --abbrev-ref HEAD'
    assert_present "record: asserts the merge commit is an ancestor" \
      "$ED" "$R1" "$R2" 'merge-base --is-ancestor'
    assert_present "record: asserts the primary equals the remote base" \
      "$ED" "$R1" "$R2" 'rev-parse origin/<baseRefName>'
    assert_present "record: output block states its four values" \
      "$ED" "$R1" "$R2" '^EPIC-DOC: created \| updated \| none \| failed$'
    assert_present "record: output block carries \`PATH:\`" \
      "$ED" "$R1" "$R2" '^PATH: '
    assert_present "record: output block carries \`SEED:\`" \
      "$ED" "$R1" "$R2" '^SEED: '
    assert_present "record: output block carries \`THREADS:\`" \
      "$ED" "$R1" "$R2" '^THREADS: '
    assert_absent "record: output block carries no \`NEXT:\`, \`IN-PROGRESS:\` or \`DRIFT:\`: GitHub says which ticket is next" \
      "$ED" "$R1" "$R2" '^(NEXT|IN-PROGRESS|DRIFT): '
    assert_present "record: output block carries \`CAUSE:\`" \
      "$ED" "$R1" "$R2" '^CAUSE: '
    assert_present "record: a rejected push is never forced" \
      "$ED" "$R1" "$R2" 'do not force'
  else
    bad "epic-doc: could not locate the read/record operation headings"
  fi
else
  bad "epic-doc skill missing: $ED"
fi

# ---------------------------------------------------------------------------
echo "== epic-doc: the write path (spec 2026-09-15 §3) =="
# ---------------------------------------------------------------------------
if [ -f "$ED" ]; then
  L=$(total_lines "$ED")
  R0=$(find_line "$ED" 1 "$L" '^## `read\(')
  R1=$(find_line "$ED" 1 "$L" '^## `record\(')
  RB=$(find_line "$ED" 1 "$L" '^## Bootstrap')
  [ -n "$RB" ] || RB=$R1
  R2=$(find_line "$ED" 1 "$L" '^## `note\(')
  [ -n "$R2" ] || R2=$L
  WP=$(find_line "$ED" 1 "$L" '^## The write path — every commit from the primary checkout$')
  OB=$(find_line "$ED" 1 "$L" '^## Output block$')
  [ -n "$WP" ] && ok "epic-doc defines \`## The write path\`" || bad "epic-doc lacks the write path heading (L2)"
  if [ -n "$WP" ] && [ -n "$R0" ] && [ -n "$R1" ]; then
    # Lock, fetch, checkout and ff-pull are one call; their order and the release-on-failure are
    # primary_sync.py's, proven by test_primary_sync.py through verify-prose-scripts.sh.
    assert_present "write path step 1: one \`primary_sync.py\` \`take\`, \`--held\` under \`LOCK_HELD\`" "$ED" "$WP" "$R1" 'python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/primary_sync.py" take --project "\$REPO_ROOT" --session <run id> --section <name> --wait <seconds>`, with `--held` when the caller passed `LOCK_HELD`'
    assert_present "write path step 1: operations that may not check out pass \`--checkout never\`" "$ED" "$WP" "$R1" 'pass `--checkout never`'
    assert_present "write path step 1: the note branch passes \`--note-branch <noteBranch>\`" "$ED" "$WP" "$R1" 'pass `--note-branch <noteBranch>`'
    assert_present "write path step 4: \`git push origin <epicBranch>\`" "$ED" "$WP" "$R1" 'git push origin <epicBranch>'
    assert_present "write path step 4: \`git rev-list origin/<epicBranch>..HEAD\` names **exactly one** commit" "$ED" "$WP" "$R1" 'git rev-list origin/<epicBranch>\.\.HEAD. names \*\*exactly one\*\* commit'
    assert_present "write path step 4: \`git -C \$REPO_ROOT reset --hard origin/<epicBranch>\` only after the rev-list proof" "$ED" "$WP" "$R1" 'git -C \$REPO_ROOT reset --hard origin/<epicBranch>'
    # Both halves of the converge reset. Hard, so every path outside the pathspec becomes the
    # fetched tree rather than a staged reversion of it; across a stash, so the exempt setup
    # files the preconditions permit to be dirty are not discarded with this attempt's commit.
    assert_present "write path step 4: the exempt setup files are stashed across the reset, untracked ones included" "$ED" "$WP" "$R1" 'git -C \$REPO_ROOT stash push --include-untracked --quiet --'
    assert_present "write path step 4: the stash is popped with --index, so staged edits keep their index state" "$ED" "$WP" "$R1" 'git -C \$REPO_ROOT stash pop --index --quiet'
    assert_present "write path step 4: \`Three attempts.\`" "$ED" "$WP" "$R1" 'Three attempts\.'
    assert_present "write path step 5: \`primary_sync.py\` \`release\` unless \`LOCK_HELD\`" "$ED" "$WP" "$R1" 'python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/primary_sync.py" release --project "\$REPO_ROOT" --session <run id>`.*LOCK_HELD'
    assert_order "write path: take, commit, push, converge, release in that order" "$ED" "$WP" "$R1" \
      take 'primary_sync.py" take --project' commit 'git commit --only' push 'git push origin <epicBranch>' revlist 'git rev-list origin/<epicBranch>\.\.HEAD' stash 'stash push --include-untracked --quiet --' reset 'reset --hard origin/<epicBranch>' release 'primary_sync.py" release --project'
    if [ -n "$OB" ]; then
      assert_present "output block carries \`ATTEMPTS:\`" "$ED" "$OB" "$L" '^ATTEMPTS: '
    else
      bad "epic-doc lacks the ## Output block heading"
    fi
    assert_absent "read never takes the lock" "$ED" "$R0" "$RB" 'lock take'
    assert_count "record commits through the write path (cited twice on purpose: the resolution path's step 4, and the bootstrap path's)" \
      "$ED" "$R1" "$R2" 'through `## The write path`' 2
    assert_count "commit subjects: after, bootstrap, note (lines citing \`docs(epic):\`)" \
      "$ED" 1 "$L" 'docs\(epic\):' 4
  else
    bad "epic-doc: could not locate the write-path/read/record operation headings"
  fi
else
  bad "epic-doc skill missing: $ED"
fi

# ---------------------------------------------------------------------------
echo "== config: knowledge.dir =="
# ---------------------------------------------------------------------------
assert_lacks "schema no longer declares \`epicDocs\`" "$SCHEMA" '"epicDocs"'
assert_has "config schema: \`knowledge\` block's dir key defaults to \`knowledge\`" "$SCHEMA" '"default": "knowledge"'

# ---------------------------------------------------------------------------
echo "== ticket-system: getEpicContext kept as the bootstrap source =="
# ---------------------------------------------------------------------------
assert_has "ticket-system still defines \`## getEpicContext(\`" "$TSREAD" '## getEpicContext('
assert_has "ticket-system: getEpicContext superseded by \`notion-dev:knowledge\` \`retrieve\`; only \`notion-dev:epic-doc\`'\''s Notion-source bootstrap still calls it" \
  "$TSREAD" 'superseded by `notion-dev:knowledge` `retrieve` for every context read; only `notion-dev:epic-doc`'\''s Notion-source bootstrap still calls it.'

# ---------------------------------------------------------------------------
echo "== issue-log: partial:epic-doc =="
# ---------------------------------------------------------------------------
assert_has "signature registry has the \`partial:epic-doc\` row" "$SIG" '| `partial:epic-doc` |'

# ---------------------------------------------------------------------------
echo "== README and release =="
# ---------------------------------------------------------------------------
assert_has "README documents \`/notion-dev:next-task\`" "$README" '`/notion-dev:next-task'
assert_has "README has the Knowledge bundle section"      "$README" '### Knowledge bundle'
assert_has "README documents \`knowledge.dir\`"           "$README" '`knowledge.dir`'
assert_has "README tree lists epic-doc"                  "$README" 'epic-doc/'
assert_version_above "notion-dev version bumped above the pre-change 0.21.2" "$MANIFEST" 0.21.2

echo
if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "$fails CHECK(S) FAILED"
  echo
  echo "This harness pins the epic-doc contract (spec: docs/superpowers/specs/2026-09-13-epic-doc-design.md)."
  echo "If a failure above is a deliberate change to that contract, change the"
  echo "assertion with it — in the same commit, with the reasoning."
fi
exit $(( fails > 0 ? 1 : 0 ))
