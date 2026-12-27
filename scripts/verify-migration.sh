#!/usr/bin/env bash
# The 3.x -> 4.0.0 migration (design 2026-12-27-project-card §5, §9): `migrate.py` against
# synthetic fixtures, the places that refuse a 3.x config, and `/notion-dev:init`'s new steps.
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
for name in status new-info knowledge create-task; do
  file=$ND/commands/$name.md
  assert_present "$name.md: a 3.x config stops at \`migrate.py\` \`check\`" "$file" 1 "$(total_lines "$file")" \
    'scripts/migrate[.]py" check --root .* fails → stop with its line'
done

echo "== /notion-dev:init: the new steps =="
IN=$ND/commands/init.md; LI=$(total_lines "$IN"); ST=$ND/commands/status.md
assert_order "init.md order: write, sources, ticket list, provider, cs, commit" "$IN" 1 "$LI" \
  "write files" '^### 9[.] Write files$' \
  "sources" '^### 9a[.] Sources' \
  "ticket list" '^### 9b[.] Ticket list$' \
  "provider" '^### 9c[.] Card provider$' \
  "cs" '^### 9d[.] The `cs` window$' \
  "commit" '^### 10[.] Commit'
assert_present "init.md: sources offer none, email or Slack" "$IN" 1 "$LI" '\*\*None\*\* \(default\) / \*\*Email\*\* / \*\*Slack\*\*'
assert_present "init.md: Slack names become ids through slack_source.py \`resolve\`" "$IN" 1 "$LI" \
  'scripts/slack_source[.]py" resolve --team <team> '
assert_present "init.md: the Slack read line keeps \`{python}\` and \`{plugin}\`" "$IN" 1 "$LI" \
  '^  [{]python[}] "[{]plugin[}]/slack_source[.]py" read --since [{]since[}] --team <team> --channel <id> --dm <user id>$'
assert_present "init.md: a missing token names the \`set-token\` command and the token stays out of chat" "$IN" 1 "$LI" \
  '`set-token` command[.] Print it.*never goes into chat'
assert_present "init.md: the app's \`users:read\` scope is listed with the \`channels:history\` one" "$IN" 1 "$LI" \
  '`channels:history`, .*`users:read`'
assert_present "init.md: a new source is smoke-tested with \`{since}\` = today" "$IN" 1 "$LI" \
  'smoke-test it: run its `read` from `<main>`, with `[{]since[}]` = today'
assert_present "init.md: \`sources\` and \`priorityOrder\` survive the rewrite" "$IN" 1 "$LI" \
  '^\*\*Preserve `sources` and `priorityOrder`\*\*'
QUERY=$(grep -c '^SELECT url, ' "$ST")
if [ "$QUERY" = 1 ] && [ "$(grep -cxF -- "$(grep '^SELECT url, ' "$ST")" "$IN")" = 1 ]; then
  ok "init.md seeds with status.md's ticket query, byte for byte"
else
  bad "init.md seeds with status.md's ticket query, byte for byte"
fi
assert_present "init.md: the seeded list is confirmed with tickets.py \`show\`" "$IN" 1 "$LI" 'scripts/tickets[.]py" show --root <main>'
assert_present "init.md: the provider is written by card.py \`publish\`" "$IN" 1 "$LI" \
  '^python3 "[$][{]CLAUDE_PLUGIN_ROOT[}]/scripts/card[.]py" publish --root <main>$'
assert_present "init.md: the cs check reads \`cs@pure-dev\` from \`CLAUDE_CONFIG_DIR\` settings" "$IN" 1 "$LI" \
  '^grep -qE .*"cs@pure-dev".*CLAUDE_CONFIG_DIR:-[$]HOME/[.]claude[}]/settings[.]json"$'
assert_present "init.md: cs is printed, \`/plugin install cs@pure-dev\` then \`/cs:setup\`" "$IN" 1 "$LI" \
  'print these two for the owner to run: `/plugin install cs@pure-dev`, then `/cs:setup`'

echo "== /notion-dev:init: the migration =="
S=$(find_line "$IN" 1 "$LI" '^## Migrating a 3[.]x project$'); E=$(find_line "$IN" 1 "$LI" '^## Re-configuration behavior$')
if [ -n "$S" ] && [ -n "$E" ] && [ "$S" -lt "$E" ]; then ok "init.md: the migration section is there, before re-configuration"
else bad "init.md: the migration section is there, before re-configuration"; S=1; E=1; fi
assert_present "init.md step 1 runs migrate.py \`plan\` and routes a \`needed\` one to the migration" "$IN" 1 "$S" \
  'scripts/migrate[.]py" plan --root <main>.*`needed` true → follow "Migrating a 3[.]x project"'
assert_order "init.md migration order: config, items, sources, state, exclude, card, report" "$IN" "$S" "$E" \
  "config" 'scripts/migrate[.]py" apply-config --root <main>$' \
  "items" '^2[.] \*\*Open items[.]\*\*' \
  "duplicate sources" 'scripts/migrate[.]py" drop-sources --root <main> --name' \
  "worktree" '^   git -C <main> worktree remove [.]claude/agent-memory/carlos$' \
  "diff" '^   git -C <main>/[.]claude/agent-memory/carlos diff HEAD$' \
  "commit" '^   git -C <main>/[.]claude/agent-memory/carlos add -A && git -C <main>/[.]claude/agent-memory/carlos commit -m ' \
  "local branch" '^   git -C <main> branch -D carlos-state$' \
  "remote branch" '^   git -C <main> push origin --delete carlos-state$' \
  "exclude" 'scripts/migrate[.]py" unexclude --root <main>$' \
  "card" '^6[.] \*\*Card[.]\*\* Run steps 9b .*, 9c .* and 9a ' \
  "report" '^7[.] \*\*Report:\*\*'
assert_present "init.md: never asking applies steps 1, 3, 5, 6 and no branch deletion or item choice" "$IN" "$S" "$E" \
  '`--non-interactive` never ask: apply steps 1, 3, 5 and 6, only the worktree removal of step 4 [(]with its commit[)], and none of step 2'
assert_present "init.md: each step is shown, then applied on the owner's yes" "$IN" "$S" "$E" \
  'Show each step before applying it and apply it on the owner.s yes'
assert_present "init.md: a note runs its \`cs\` command when \`command -v cs\` finds it" "$IN" "$S" "$E" \
  '\*\*note\*\* \(run its `note` command from `<main>` when `command -v cs` succeeds'
assert_present "init.md: a ticket prints its \`ticket\` line" "$IN" "$S" "$E" '\*\*ticket\*\* \(print its `ticket` line\)'
assert_present "init.md: a non-empty \`dirty\` is shown and committed onto \`carlos-state\` on its own yes, then removed again" "$IN" "$S" "$E" \
  'Refused with a non-empty `dirty` .*on its own yes commit them onto `carlos-state`, then run the removal again'
assert_present "init.md: under \`--non-interactive\` the commit needs no asking, then the removal is retried" "$IN" "$S" "$E" \
  '^   Under `--non-interactive` commit without asking .*retry, and report it'
assert_present "init.md: \`unpushed\` is read again, from a new \`plan\`, before the branch goes" "$IN" "$S" "$E" \
  'run `plan` again \(its `unpushed` now counts that commit\)'
assert_absent "init.md: the worktree removal is never given \`--force\`" "$IN" "$S" "$E" 'worktree remove .*(--force| -f( |$))'
assert_present "init.md: each branch deletion takes its own yes" "$IN" "$S" "$E" 'on a separate yes, delete the local branch'
assert_present "init.md: the remote branch takes another yes, on \`remote_branch\`" "$IN" "$S" "$E" 'on another yes, when `remote_branch`'
assert_present "init.md: a refused removal is never forced with \`--force\`" "$IN" "$S" "$E" 'never `--force`'
assert_present "init.md: only the config, \`.claude/notion-dev.config.json\`, is to be committed" "$IN" "$S" "$E" \
  'what to commit — `[.]claude/notion-dev[.]config[.]json` only'

echo
if [ "$fails" -eq 0 ]; then echo "verify-migration: all checks passed"; else echo "verify-migration: $fails check(s) failed"; fi
[ "$fails" -eq 0 ]
