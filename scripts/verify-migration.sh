#!/usr/bin/env bash
# The 3.x -> 4.0.0 migration (design 2026-12-27-project-card §5, §9): `migrate.py` against
# synthetic fixtures, the places that refuse a 3.x config, and the steps `/notion-dev:setup` follows.
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
PYBIN=${KNOWLEDGE_PY:-python3}
$PYBIN --version >/dev/null 2>&1 || { echo "FAIL: $PYBIN not runnable"; exit 1; }

echo "== migrate.py against the fixtures =="
# By module name, not a discover pattern: a pattern that matches no file runs nothing and passes.
if PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest test_migrate; then
  ok "migrate.py: config, state items, CLI and the load points that refuse a 3.x config"
else
  bad "migrate.py: config, state items, CLI and the load points that refuse a 3.x config"
fi

echo "== commands that load the config themselves =="
for name in status new-info knowledge; do
  file=$ND/commands/$name.md
  assert_present "$name.md: a project that is not ready stops at \`setup_project.py\` \`check\`" "$file" 1 "$(total_lines "$file")" \
    'scripts/setup_project[.]py" check --root .* fails → stop with its line'
done
file=$ND/commands/align.md
assert_present "align.md: a project that is not ready stops at \`setup_project.py\` \`check\`" "$file" 1 "$(total_lines "$file")" \
  'scripts/setup_project[.]py" check --root <main>$'

echo "== the migration =="
IN=$ND/references/setup-3x.md; S=1; E=$(total_lines "$IN")
SU=$ND/commands/setup.md
assert_present "setup.md: \`3.x\` goes to \`setup-3x.md\`" "$SU" 1 "$(total_lines "$SU")" '^[|] `3[.]x` [|].*references/setup-3x[.]md`'
assert_present "setup-3x.md: migrate.py \`plan\` is the input of every step" "$IN" "$S" "$E" \
  'scripts/migrate[.]py" plan --root <main>` is the input of every step'
assert_order "setup-3x.md migration order: config, items, sources, state, exclude, card, report" "$IN" "$S" "$E" \
  "config" 'scripts/migrate[.]py" apply-config --root <main>$' \
  "items" '^2[.] \*\*Open items[.]\*\*' \
  "duplicate sources" 'scripts/migrate[.]py" drop-sources --root <main> --name' \
  "worktree" '^   git -C <main> worktree remove [.]claude/agent-memory/carlos$' \
  "diff" '^   git -C <main>/[.]claude/agent-memory/carlos diff HEAD$' \
  "commit" '^   git -C <main>/[.]claude/agent-memory/carlos add -A && git -C <main>/[.]claude/agent-memory/carlos commit -m ' \
  "local branch" '^   git -C <main> branch -D carlos-state$' \
  "remote branch" '^   git -C <main> push origin --delete carlos-state$' \
  "exclude" 'scripts/migrate[.]py" unexclude --root <main>$' \
  "card" 'scripts/card[.]py" publish --root <main>$' \
  "report" '^7[.] \*\*Report:\*\*'
assert_present "setup-3x.md: each step is shown, then applied on the owner's yes" "$IN" "$S" "$E" \
  'Show each step before applying it and apply it on the owner.s yes'
assert_present "setup-3x.md: a note runs its \`cs\` command when \`command -v cs\` finds it" "$IN" "$S" "$E" \
  '\*\*note\*\* \(run its `note` command from `<main>` when `command -v cs` succeeds'
assert_present "setup-3x.md: a ticket prints its \`ticket\` line" "$IN" "$S" "$E" '\*\*ticket\*\* \(print its `ticket` line, for when the tickets are on GitHub\)'
assert_present "setup-3x.md: a non-empty \`dirty\` is shown and committed onto \`carlos-state\` on its own yes, then removed again" "$IN" "$S" "$E" \
  'Refused with a non-empty `dirty` .*on its own yes commit them onto `carlos-state`, then run the removal again'
assert_present "setup-3x.md: \`unpushed\` is read again, from a new \`plan\`, before the branch goes" "$IN" "$S" "$E" \
  'run `plan` again \(its `unpushed` now counts that commit\)'
assert_absent "setup-3x.md: the worktree removal is never given \`--force\`" "$IN" "$S" "$E" 'worktree remove .*(--force| -f( |$))'
assert_present "setup-3x.md: each branch deletion takes its own yes" "$IN" "$S" "$E" 'on a separate yes, delete the local branch'
assert_present "setup-3x.md: \`unpushed\` null with no \`remote_branch\` is said to be the only copy before \`branch -D\`" "$IN" "$S" "$E" \
  '`unpushed` null and `remote_branch` false → the local `carlos-state` is the only copy; say so before `branch -D`'
assert_present "setup-3x.md: a printed note command is run from \`<main>\`" "$IN" "$S" "$E" 'print it, to be run from `<main>`'
assert_present "setup-3x.md: the remote branch takes another yes, on \`remote_branch\`" "$IN" "$S" "$E" 'on another yes, when `remote_branch`'
assert_present "setup-3x.md: a refused removal is never forced with \`--force\`" "$IN" "$S" "$E" 'never `--force`'
assert_present "setup-3x.md: only the config, \`.claude/notion-dev.config.json\`, is to be committed" "$IN" "$S" "$E" \
  'what to commit — `[.]claude/notion-dev[.]config[.]json` only'

echo
if [ "$fails" -eq 0 ]; then echo "verify-migration: all checks passed"; else echo "verify-migration: $fails check(s) failed"; fi
[ "$fails" -eq 0 ]
