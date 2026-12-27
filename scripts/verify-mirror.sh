#!/usr/bin/env bash
# Guard for the skills this repo drives its own work with.
#
# `.claude/skills/` holds repo-local maintainer skills only. Since notion-dev 2.0.0
# retired the quick-dev plugin there is no plugin mirror set: every directory here
# is declared by name in `.claude/skills/REPO-LOCAL`, and a directory in neither
# place fails. That failure is what keeps the un-ignored `.claude/skills/` root
# safe to `git add -A` into (see .gitignore).
#
# What remains of the old parity check, and what does not:
#   - declared, on disk, every file tracked by git      -> kept
#   - undeclared directory or loose file fails          -> kept
#   - "no plugin counterpart" guard                     -> retired. It stopped a
#     drifted mirror relabelling itself repo-local to dodge parity; with no
#     mirror set there is no parity to dodge. notion-dev ships its own adapted
#     review-and-merge and session-closeout, so a same-name counterpart is now
#     legitimate rather than a smell.
#   - marketplace lists exactly two plugins, notion-dev and cs;
#     plugins/quick-dev is absent                       -> added
#
# A repo-local skill named like a plugin skill (review-and-merge, session-closeout) is
# legitimate and may shadow it in this repo.
#
# No `quick-dev:` skill reference may survive anywhere under .claude/skills/ or
# plugins/: the plugin is gone, so such a reference names a skill that cannot load.
#
# A standing invariant, so it has no baseline to go stale against.
#
# Run from anywhere: ./scripts/verify-mirror.sh
set -uo pipefail
cd "$(dirname "$0")/.."

MIRROR_ROOT=.claude/skills
MARKETPLACE=.claude-plugin/marketplace.json
fails=0

ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

. ./scripts/lib/assert.sh

# Tracked-ness is only a meaningful question inside a git work tree.
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  IN_GIT=yes
else
  IN_GIT=no
fi

LOCAL_MANIFEST=$MIRROR_ROOT/REPO-LOCAL

declared_names() {
  sed -e 's/#.*//' -e 's/[[:space:]]*$//' "$LOCAL_MANIFEST" 2>/dev/null | grep -v '^$'
}

is_repo_local() {
  [ -f "$LOCAL_MANIFEST" ] || return 1
  declared_names | grep -qxF -- "$1"
}

echo "== plugin set =="

if [ -e plugins/quick-dev ]; then
  bad "plugins/quick-dev is retired and must be absent"
else
  ok "plugins/quick-dev is absent"
fi
assert_count "marketplace lists exactly two plugin sources" "$MARKETPLACE" 1 99999 '"source":' 2
assert_present "marketplace lists the notion-dev plugin" "$MARKETPLACE" 1 99999 '"source": "\./plugins/notion-dev"'
assert_present "marketplace lists the cs plugin" "$MARKETPLACE" 1 99999 '"source": "\./plugins/cs"'
assert_lacks "marketplace no longer lists quick-dev" "$MARKETPLACE" 'quick-dev'

echo "== repo-local skill manifest =="

if [ -f "$LOCAL_MANIFEST" ]; then
  ok "REPO-LOCAL manifest present"
else
  bad "REPO-LOCAL manifest missing at $LOCAL_MANIFEST"
fi

if [ "$IN_GIT" = yes ]; then
  if git ls-files --error-unmatch "$LOCAL_MANIFEST" >/dev/null 2>&1; then
    ok "REPO-LOCAL manifest is tracked by git"
  else
    bad "REPO-LOCAL manifest is NOT tracked by git (check .gitignore)"
  fi
fi

echo "== no reference to the retired quick-dev skills =="
stale=$(grep -rIlF 'quick-dev:' .claude/skills plugins 2>/dev/null | sort)
if [ -z "$stale" ]; then
  ok "no file under .claude/skills or plugins contains a quick-dev: skill reference"
else
  while IFS= read -r f; do bad "$f contains a quick-dev: reference to a retired plugin skill"; done <<EOF
$stale
EOF
fi

for required in review-and-merge session-closeout feedback-harvest local-code-review receiving-code-review; do
  if is_repo_local "$required"; then
    ok "$required is declared in REPO-LOCAL"
  else
    bad "$required is not declared in REPO-LOCAL"
  fi
done

while IFS= read -r name; do
  if [ -d "$MIRROR_ROOT/$name" ]; then
    ok "repo-local '$name' exists on disk"
  else
    bad "repo-local '$name' is declared in REPO-LOCAL but absent from $MIRROR_ROOT"
  fi
done < <(declared_names)

# ---------------------------------------------------------------------------
# Loose files at the mirror root — REPO-LOCAL is the one documented exception
# ---------------------------------------------------------------------------
#
# The directory loop below only ever walks "$MIRROR_ROOT"/*/, so a second loose
# FILE dropped next to REPO-LOCAL is invisible to every check above and below
# it, while CLAUDE.md already asserts the un-ignored mirror root is safe. This
# closes that gap by name, not by directory-ness (final review, Minor 7).
echo "== loose files under the mirror root =="

loose_seen=0
# `"$MIRROR_ROOT"/*` is a bare glob, and a bare glob does not match dotfiles —
# `find -maxdepth 1` does, closing exactly the gap a project-local scratch
# file dropped as `.something` would otherwise pass through silently
# (re-review, dotfile gap).
while IFS= read -r f; do
  loose_seen=$((loose_seen + 1))
  if [ "$f" = "$LOCAL_MANIFEST" ]; then
    ok "$(basename "$f") is the documented loose file at the mirror root"
  else
    bad "$(basename "$f") is an undeclared loose file directly under $MIRROR_ROOT"
  fi
done < <(find "$MIRROR_ROOT" -maxdepth 1 ! -type d | sort)
[ "$loose_seen" -gt 0 ] || ok "no loose files under $MIRROR_ROOT to check"

declared=0
# find, not a bare glob: a glob skips dot-prefixed directories, so a hidden
# scratch skill would be invisible here.
while IFS= read -r dir; do
  skill=$(basename "$dir")
  echo "== $skill =="
  if ! is_repo_local "$skill"; then
    bad "$skill is under $MIRROR_ROOT and not declared in REPO-LOCAL (undeclared local skill)"
    continue
  fi
  declared=$((declared + 1))
  ok "$skill is a declared repo-local skill"
  # Present on disk is not the invariant -- versioned is. A file .gitignore
  # excludes passes locally and vanishes on a fresh checkout.
  if [ "$IN_GIT" = yes ]; then
    while IFS= read -r f; do
      if git ls-files --error-unmatch "$f" >/dev/null 2>&1; then
        ok "$skill: ${f#"$MIRROR_ROOT"/} is tracked by git"
      else
        bad "$skill: ${f#"$MIRROR_ROOT"/} is NOT tracked by git (check .gitignore)"
      fi
    done < <(find "$dir" ! -type d | sort)
  fi
done < <(find "$MIRROR_ROOT" -mindepth 1 -maxdepth 1 -type d | sort)

echo "== skill set =="

if [ "$declared" -gt 0 ]; then
  ok "$declared repo-local skill(s) under $MIRROR_ROOT"
else
  bad "no repo-local skills under $MIRROR_ROOT"
fi

if [ "$IN_GIT" = yes ]; then
  ok "run inside a git work tree -- tracked-ness of every skill file was checked"
else
  echo "  SKIP  not a git work tree -- tracked-ness not checked"
fi

if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "$fails CHECK(S) FAILED"
fi
exit $(( fails > 0 ? 1 : 0 ))
