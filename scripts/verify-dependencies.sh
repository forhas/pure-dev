#!/usr/bin/env bash
# Standing invariant: no notion-dev command needs a build-flow plugin, and none gates on the
# cached `dependencies.*` booleans in the config.
#
# History: 0.34.0 made `dependencies` optional setup-time hints and wired commands to a live
# probe (`references/dependencies.md`, `scripts/dependencies.py`), because a gate on the cached
# boolean was wrong in both directions — new-info --pr once hard-required
# `dependencies.superpowers == true`. 2.0.0 retired the legacy ticket/next-task/finalize flows,
# the last consumers of `superpowers`/`feature-dev`, and new-info --pr's
# `superpowers:receiving-code-review` requirement was stale (review-and-merge never used it), so
# the probe went with them. What must not come back is a gate on a plugin nothing needs.
#
# Every check pins a MECHANISM -- a file's absence, a command string, the schema's required set.
set -uo pipefail
cd "$(dirname "$0")/.."

ND=plugins/notion-dev
fails=0

ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

. ./scripts/lib/assert.sh

echo "== the build-flow probe is retired =="
for path in "$ND/references/dependencies.md" "$ND/scripts/dependencies.py"; do
  if [ -e "$path" ]; then bad "retired probe is gone: $path"; else ok "retired probe is gone: $path"; fi
done

echo "== no command requires or installs a build-flow plugin =="
for C in init new-info ticket next-task finalize create-task knowledge run-epic; do
  F="$ND/commands/$C.md"
  assert_lacks "commands/$C.md does not require \`superpowers:receiving-code-review\`" \
    "$F" 'superpowers:receiving-code-review'
  assert_lacks "commands/$C.md does not install \`superpowers@claude-plugins-official\`" \
    "$F" 'superpowers@claude-plugins-official'
  assert_lacks "commands/$C.md does not require dependencies.superpowers to be true" \
    "$F" '`dependencies.superpowers` must be `true`'
  assert_lacks "commands/$C.md does not require dependencies.featureDev to be true" \
    "$F" '`dependencies.featureDev` must be `true`'
done
assert_has "init writes no \`dependencies\` block" \
  "$ND/commands/init.md" 'so write no `dependencies` block'

echo "== the schema agrees that the block is optional =="
# assert_lacks is grep -F: a FIXED string. Regex-escaping the brackets here put
# literal backslashes in the pattern, so the check passed against a schema that
# did require the block -- the silent-pass trap, not a failure.
assert_lacks "the schema does not require the dependencies block" \
  "$ND/schema/notion-dev.config.schema.json" '"required": ["project", "ticketSystem", "git", "verify", "dependencies"]'
assert_has "the schema calls the block optional and ignored" \
  "$ND/schema/notion-dev.config.schema.json" 'Optional and ignored since 2.0.0'

echo
if [ "$fails" -eq 0 ]; then
  echo "All checks passed."
else
  echo "$fails CHECK(S) FAILED"
fi
exit $((fails > 0))
