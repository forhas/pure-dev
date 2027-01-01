#!/usr/bin/env bash
# Standing-invariant checks for the session-convergence design:
#   1. the narrowed blast-radius `file` criteria (widening a PR beats splitting it)
#   2. `review-and-merge`'s final sweep, and its terminality
#   3. the `session-closeout` zero-tails gate, and that every flow invokes it
#
# This repo ships markdown instruction files, not code — the verify-*.sh
# harnesses are the test suite, discovered by glob in .github/workflows/verify.yml.
#
# Modelled on verify-mirror.sh, not on the change-scoped harnesses beside it:
# every assertion here is a standing invariant with no baseline to go stale, so
# there are no version floors to rot. It matches MECHANISM — command strings,
# heading anchors, the relative order of sections, the presence of each keyed
# line — never whole sentences, so a wording tweak cannot turn it red and train
# someone to edit the harness instead of thinking.
#
# Run from anywhere: ./scripts/verify-session-convergence.sh
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# Assertions come from the shared library: it is what makes every anchor here
# unique-or-declared and every label covered by its own regex. See scripts/lib/
# assert.sh for why, and scripts/verify-assertions.sh for the proof that its
# checks can fail.
# (cd to the repo root already happened above, so this path is stable.)
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
MIRROR=.claude/skills   # repo-local skills

# Every copy of the review-and-merge skill that drives this repo.
RAM_DOCS="$MIRROR/review-and-merge/SKILL.md"

# Every document carrying the blast-radius triage criteria.
CRITERIA_DOCS="$RAM_DOCS"

# Every copy of the closeout skill.
CLOSEOUT_DOCS="$ND/skills/session-closeout/SKILL.md
$MIRROR/session-closeout/SKILL.md"

echo "== blast-radius criteria: widening beats splitting =="

for f in $CRITERIA_DOCS; do
  if [ ! -f "$f" ]; then bad "$f is missing"; continue; fi
  n=$(total_lines "$f")

  # The mechanism: "reaches code ... not already changing" must not survive as a
  # NUMBERED criterion. It still appears in prose, negated, which is the point —
  # so anchor on the numbered-list form, not on the phrase.
  assert_absent "$f: 'reaches code the PR/ticket was not already changing' is no longer a numbered criterion" \
    "$f" 1 "$n" '^[[:space:]]*[0-9]+[.] It [*][*]reaches code'

  # ...and the replacement is stated, not merely absent.
  # NOT the bare fragment: the Contract check's "A missing verdict line is not a criterion
  # silently met" satisfies it, so re-instating file location as "criterion 4" left this
  # green — the harness stayed silent about the exact regression it exists to prevent.
  assert_present "$f: states that reaching a new file is not a criterion" \
    "$f" 1 "$n" 'was not already changing. is not a criterion'

  assert_order "$f: criteria are renumbered 1=interface 2=design-decision 3=obscures-the-change" \
    "$f" 1 "$n" \
    "1. new public interface"  '^[[:space:]]*1[.] It requires a [*][*]new public interface' \
    "2. design decision"       '^[[:space:]]*2[.] It needs a design decision' \
    "3. obscures the change"   '^[[:space:]]*3[.] Its .*[*][*]large enough'

  assert_present "$f: every file item still cites its criterion number" \
    "$f" 1 "$n" 'cite the criterion number'
done

echo "== review-and-merge: the final sweep =="

for f in $RAM_DOCS; do
  if [ ! -f "$f" ]; then bad "$f is missing"; continue; fi
  n=$(total_lines "$f")

  loop=$(find_line "$f" 1 "$n" '^## 4[.] Review loop')
  merge=$(find_line "$f" 1 "$n" '^## 5[.] Merge')
  sweep=$(find_line "$f" 1 "$n" '^### The final sweep')

  if [ -z "$loop" ] || [ -z "$merge" ] || [ -z "$sweep" ]; then
    bad "$f: missing '## 4. Review loop', '## 5. Merge', or '### The final sweep'"
    continue
  fi

  # Position is the invariant: the sweep runs after the loop and before the gates.
  if [ "$sweep" -gt "$loop" ] && [ "$sweep" -lt "$merge" ]; then
    ok "$f: the sweep sits after the review loop and before the merge gates"
  else
    bad "$f: the sweep is out of position (loop $loop, sweep $sweep, merge $merge)"
  fi

  assert_present "$f: the sweep runs at most once per run" \
    "$f" "$sweep" "$merge" 'at most once per run'
  assert_present "$f: the sweep collects termination-ground drops, not merit-ground ones" \
    "$f" "$sweep" "$merge" 'on a [*]termination[*] ground'
  assert_present "$f: a merit-ground drop is never swept" \
    "$f" "$sweep" "$merge" 'never swept'
  assert_present "$f: sweep eligibility is 'none of the three file criteria is true'" \
    "$f" "$sweep" "$merge" 'none of the three .file. criteria'
  assert_present "$f: the sweep keeps one commit per item with its Finding trailer" \
    "$f" "$sweep" "$merge" 'one item per commit[*][*] with its .Finding:. trailer'
  assert_present "$f: the sweep round bars another review round, not another fix" \
    "$f" "$sweep" "$merge" 'buys no further review [*]round[*]; it does not forbid'
  assert_present "$f: a reviewless sweep-round fix must stay small and in-scope" \
    "$f" "$sweep" "$merge" 'never do is trigger'
  assert_present "$f: anything larger is still filed or dropped" \
    "$f" "$sweep" "$merge" 'remains the answer for anything larger'
  assert_present "$f: a sweep-induced blocking finding is reverted, not fixed" \
    "$f" "$sweep" "$merge" 'reverted, not fixed'
  assert_present "$f: a blocking finding the sweep did not induce is fixed, not filed" \
    "$f" "$sweep" "$merge" 'fixed, not filed'
  assert_present "$f: the sweep round is an allowance on top of the cap" \
    "$f" "$sweep" "$merge" 'allowance [*]on top of[*] .reviewsCap'
  # The contradiction was that only one of the two places said so.
  assert_present "$f: the Safety rules grant the same sweep allowance" \
    "$f" "$merge" "$n" 'at most one final-sweep round'

  # The gate list must actually require the sweep, or it is advisory.
  assert_present "$f: entry to the merge gates requires the sweep to have run" \
    "$f" "$merge" $((merge + 8)) 'final sweep has run'

  # Multi-PR batching is recorded as considered-and-rejected so it is not re-proposed.
  assert_present "$f: records why the skill takes one pull request, not several" \
    "$f" "$sweep" "$merge" '^### Why this skill takes one pull request'

  # The CONVERGENCE block reports the sweep.
  conv=$(find_line "$f" 1 "$n" '^CONVERGENCE:')
  if [ -z "$conv" ]; then
    bad "$f: no CONVERGENCE block"
  else
    assert_order "$f: CONVERGENCE reports SWEPT and SWEEP-ROUND" \
      "$f" "$conv" $((conv + 12)) \
      "SWEPT"       '^SWEPT: ' \
      "SWEEP-ROUND" '^SWEEP-ROUND: '
    assert_present "$f: SWEPT is a subset of ABSORBED, not a fifth bucket" \
      "$f" "$conv" "$n" '.SWEPT. is a [*][*]subset[*][*] of .ABSORBED'
  fi
done

echo "== session-closeout: zero tails =="

for f in $CLOSEOUT_DOCS; do
  if [ ! -f "$f" ]; then bad "$f is missing"; continue; fi
  n=$(total_lines "$f")

  assert_present "$f: declares name session-closeout" "$f" 1 10 '^name: session-closeout$'

  # The two passes, and the ordering constraint that is the whole point of them.
  assert_order "$f: defines a completion pass before the merge and a workspace pass after" \
    "$f" 1 "$n" \
    "When to run"      '^## When to run — two passes' \
    "completion pass"  '^- [*][*]Completion pass — before the merge' \
    "workspace pass"   '^- [*][*]Workspace pass — after cleanup'
  assert_present "$f: names --pre-merge-check as the completion pass's hook" \
    "$f" 1 "$n" 'pre-merge-check' 

  assert_order "$f: the three states are defined in order, and there is no fourth" \
    "$f" 1 "$n" \
    "resolved"        '[|] .resolved. [|]' \
    "tracked: <url>"  '[|] .tracked: <url>. [|]' \
    "blocked: <cause>" '[|] .blocked: <cause>. [|]'
  assert_present "$f: states there is no fourth state" "$f" 1 "$n" 'There is no fourth'
  assert_present "$f: tracked requires a ticket that exists now" \
    "$f" 1 "$n" 'ticket that exists right now'
  assert_present "$f: blocked is external causes only" \
    "$f" 1 "$n" '[*][*].blocked. is for external causes only[*][*]'
  assert_present "$f: time is explicitly not a blocker" "$f" 1 "$n" 'Time is not a blocker'

  # Enumerate-from-sources, not from memory: the eight queried sources.
  enum=$(find_line "$f" 1 "$n" '^## 1[.] Enumerate')
  phrase=$(find_line "$f" 1 "$n" '^## 2[.] The phrase check')
  if [ -z "$enum" ] || [ -z "$phrase" ]; then
    bad "$f: missing the enumerate or phrase-check section"
  else
    assert_present "$f: enumerates by query, not by recall" "$f" "$enum" "$phrase" 'never from memory'
    assert_present "$f: FILED URLs are required by the workspace pass, not before filing" \
      "$f" 1 "$n" 'spans both passes, because filing often happens after the merge'
    assert_present "$f: pre-existing dirty state is excluded, and reported" \
      "$f" "$enum" "$phrase" 'PREEXISTING_DIRTY'
    assert_present "$f: a Deferred: trailer counts as durable tracking where there is no backend" \
      "$f" "$enum" "$phrase" 'durable record its flow actually uses'
    assert_present "$f: open PRs are correlated to this run, not listed wholesale" \
      "$f" "$enum" "$phrase" 'A bare$'
    assert_present "$f: unpushed work is judged only for worktrees this run owns" \
      "$f" "$enum" "$phrase" '[*][*]judge[*][*] only'
    # ...and that a no-upstream branch is judged only where pushing is part of the
    # flow. Without this, local mode's pre-squash gate gets a tail it cannot clear.
    assert_present "$f: a no-upstream branch is a tail only where pushing is part of the flow" \
      "$f" "$enum" "$phrase" '^   [*][*]A branch with no upstream is a tail only where pushing'
    assert_present "$f: with no remote, nothing is judged under the unpushed source" \
      "$f" "$enum" "$phrase" 'no remote — nothing to push to'
    assert_absent "$f: does not use git branch --merged (blind to squash merges)" \
      "$f" "$enum" "$phrase" '^[^#]*git branch --merged <base>'
    assert_present "$f: only MERGED means the work landed" \
      "$f" "$enum" "$phrase" 'Only .MERGED. is evidence the work landed'
    if [ "$f" = "$ND/skills/session-closeout/SKILL.md" ]; then
      # notion-dev's copy reads sources 1-4 and 6 from one closeout.py call; the queries and their
      # traps (@{upstream}, the fork push target, direction not difference, PR state not ancestry)
      # are closeout.py's, proven by test_closeout.py through verify-prose-scripts.sh. The
      # judgment over each key stays here.
      assert_present "$f: sources 1-4 and 6 come from one \`closeout.py\` \`sources\` call" \
        "$f" "$enum" "$phrase" '^python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/closeout\.py" sources --project <worktree> --state "\$RUNTIME_STATE" --owned <branch>$'
      assert_present "$f: a source named in \`errors\` was not read, never empty" \
        "$f" "$enum" "$phrase" 'A source named in `errors` was \*\*not read\*\*'
      assert_present "$f: a \`behind\` branch is observed, not judged a tail" \
        "$f" "$enum" "$phrase" '`behind` is observed, NOT a tail'
      assert_present "$f: a \`diverged\` branch is a tail a plain push must not resolve" \
        "$f" "$enum" "$phrase" '`diverged` is a tail, and one a plain$'
      assert_present "$f: a stale branch is read from its pull request, \`git branch --merged\` is blind" \
        "$f" "$enum" "$phrase" 'from the pull request, because `git branch --merged` is blind to squash merges'
      assert_present "$f: a closed-unmerged branch is never deleted" \
        "$f" "$enum" "$phrase" 'A closed-unmerged branch is a tail of its$'
      assert_order "$f: enumerates uncommitted, unpushed, worktrees, PRs, issues, deferred, verification, and the draft" \
        "$f" "$enum" "$phrase" \
        "uncommitted"     'key `uncommitted`' \
        "unpushed"        'key `unpushed`' \
        "worktrees"       'key `worktrees`' \
        "open PRs"        'key `open_prs`' \
        "filed issues"    'Query the set this run recorded' \
        "deferred"        'key `deferred`' \
        "verification"    '^7[.] [*][(]completion[)][*] [*][*]Verification[*][*]' \
        "own draft"       'own draft report'
    else
      # Cited twice on purpose — the prose states the scope, the snippet runs it.
      # Declared rather than loosened: if either citation goes, this goes red.
      assert_count "$f: the unpushed check spans every worktree" \
        "$f" "$enum" "$phrase" 'git worktree list --porcelain' 2
      # Anchored on the emitting line, not the phrase: the no-remote qualification
      # below quotes the same string in prose, and an anchor matching both pins neither.
      assert_present "$f: the unpushed check handles a branch with no upstream" \
        "$f" "$enum" "$phrase" '^ *echo "[$]w [(][$]b[)]: no upstream — never pushed"'
      # A gh-checked-out fork PR has no remote-tracking ref, so @{upstream} fails on a
      # branch that IS pushed. The probe must ask the configured push target before
      # concluding anything.
      assert_present "$f: a failed @{upstream} is not taken as evidence of never pushed" \
        "$f" "$enum" "$phrase" 'No remote-tracking ref is not the same as never pushed'
      assert_order "$f: the unpushed check consults the configured push target" \
        "$f" "$enum" "$phrase" \
        "branch.<b>.remote" 'config --get "branch[.][$]b[.]remote"' \
        "branch.<b>.merge"  'config --get "branch[.][$]b[.]merge"' \
        "fetch the ref"     'fetch -q "[$]r" "[$]m"'
      # Direction, not difference: a sha inequality is equally true of a branch that
      # is merely BEHIND, and reporting that as a tail on a pre-merge gate demands a
      # push that would clobber whoever pushed to the fork.
      assert_present "$f: a behind branch is observed, not judged a tail" \
        "$f" "$enum" "$phrase" 'behind [$]r [$]m — observed, NOT a tail'
      assert_present "$f: a diverged branch is a tail a plain push must not resolve" \
        "$f" "$enum" "$phrase" 'diverged from [$]r [$]m — a tail, and one a plain push must not resolve'
      assert_order "$f: ahead and behind are told apart by ancestry, in that order" \
        "$f" "$enum" "$phrase" \
        "remote is ancestor of local" 'merge-base --is-ancestor "[$]remote_sha" "[$]local_sha"' \
        "local is ancestor of remote" 'merge-base --is-ancestor "[$]local_sha" "[$]remote_sha"'
      assert_present "$f: detects a stale branch by its PR state, not by ancestry" \
        "$f" "$enum" "$phrase" 'gh pr list --head'
      assert_present "$f: a closed-unmerged branch is never deleted" \
        "$f" "$enum" "$phrase" 'CLOSED WITHOUT MERGING'
      assert_order "$f: enumerates uncommitted, unpushed, worktrees, PRs, issues, deferred, verification, and the draft" \
        "$f" "$enum" "$phrase" \
        "git status"      'git status --porcelain' \
        "unpushed"        'rev-list --count .@[{]upstream[}][.][.]HEAD.' \
        "worktrees"       '^   git worktree list$' \
        "open PRs"        'gh pr list --state open --json' \
        "filed issues"    'Query the set this run recorded' \
        "deferred"        "git log --grep '\\^Deferred:'" \
        "verification"    '^7[.] [*][(]completion[)][*] [*][*]Verification[*][*]' \
        "own draft"       'own draft report'
    fi

    # The user's own signal phrases are the check's payload — each must be listed.
    for p in 'one thing left' 'one honest note' 'worth flagging' 'remaining open' \
             'the only remaining item' 'for a follow-up' 'should probably'; do
      assert_present "$f: the phrase check lists \"$p\"" "$f" "$phrase" "$n" "$p"
    done
    assert_present "$f: the completion list excludes the draft report" \
      "$f" 1 "$n" 'Source 8 is deliberately not here'
    assert_present "$f: the draft is inspected only once it is finished" \
      "$f" 1 "$n" 'compose the full draft, then run this source'
    assert_present "$f: rewording instead of resolving is named as the failure" \
      "$f" "$phrase" "$n" 'Do not soften the sentence'
  fi

  assert_present "$f: resolved is the default disposition" "$f" 1 "$n" '.resolved. is the default'
  assert_present "$f: the retry bound is counted per lifecycle pass" \
    "$f" 1 "$n" 'Each lifecycle pass runs at most twice'
  assert_present "$f: the retry bound is not a budget the two passes share" \
    "$f" 1 "$n" 'not a budget of'
  assert_present "$f: the closeout must not start new scope" "$f" 1 "$n" 'Do not start new scope'

  cl=$(find_line "$f" 1 "$n" '^CLOSEOUT:')
  if [ -z "$cl" ]; then
    bad "$f: no CLOSEOUT report block"
  else
    assert_order "$f: CLOSEOUT block carries all five keys" \
      "$f" "$cl" $((cl + 8)) \
      "TAILS-FOUND" '^TAILS-FOUND: ' \
      "RESOLVED"    '^RESOLVED: ' \
      "TRACKED"     '^TRACKED: ' \
      "BLOCKED"     '^BLOCKED: ' \
      "PASSES"      '^PASSES: '
  fi
done

echo "== phase closeout: the same rules, loaded by every phase session =="

# A phase session (ticket, finalize, review-and-merge) reads this short reference instead of the
# whole skill (scripts/verify-load-budget.sh measures why). It restates each rule of the SKILL
# above with its rationale condensed, so every rule the SKILL's assertions pin is pinned here too.
PC=$ND/skills/session-closeout/references/phase-closeout.md
if [ ! -f "$PC" ]; then
  bad "$PC is missing"
else
  n=$(total_lines "$PC")
  assert_order "$PC: the three states are defined in order, and there is no fourth" \
    "$PC" 1 "$n" \
    "no fourth"        '^## States — exactly one each, there is no fourth$' \
    "resolved"         '[|] .resolved. [|]' \
    "tracked: <url>"   '[|] .tracked: <url>. [|]' \
    "blocked: <cause>" '[|] .blocked: <cause>. [|]'
  assert_present "$PC: tracked requires a ticket that exists now" "$PC" 1 "$n" 'ticket that exists right now'
  assert_present "$PC: blocked is external causes only" "$PC" 1 "$n" '^[*][*].blocked. is for external causes only[*][*]'
  assert_present "$PC: time is explicitly not a blocker" "$PC" 1 "$n" '[*][*]Time is not a blocker[.][*][*]'
  assert_present "$PC: time to describe the work was time to start it" "$PC" 1 "$n" '^describe the work, there was time to start it[.]'
  assert_order "$PC: defines a completion pass before the merge and a workspace pass after" \
    "$PC" 1 "$n" \
    "completion pass"  '^- [*][*]Completion pass — before the merge[*][*]' \
    "--pre-merge-check" 'as its .--pre-merge-check. requirement' \
    "workspace pass"   '^- [*][*]Workspace pass — after cleanup[*][*]'
  assert_present "$PC: the completion list excludes the draft report" "$PC" 1 "$n" '[*][*]Source 8 is not here[*][*]'
  enum=$(find_line "$PC" 1 "$n" '^## 1[.] Enumerate — query, never recall$')
  phrase=$(find_line "$PC" 1 "$n" '^## 2[.] Phrase check')
  if [ -z "$enum" ] || [ -z "$phrase" ]; then
    bad "$PC: missing the enumerate or phrase-check section"
  else
    assert_present "$PC: sources 1-4 and 6 come from one \`closeout.py\` \`sources\` call" \
      "$PC" "$enum" "$phrase" '^python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/closeout\.py" sources --project <worktree> --state "\$RUNTIME_STATE" --owned <branch>$'
    assert_present "$PC: a source named in \`errors\` was not read, never empty" \
      "$PC" "$enum" "$phrase" 'A source named in `errors` was$'
    assert_present "$PC: pre-existing dirty state and unowned worktrees are excluded, and reported" \
      "$PC" "$enum" "$phrase" "pre-existing [(]lean intake's .preexisting_status.[)] and skip worktrees with .owned: false."
    assert_present "$PC: a \`behind\` branch is observed, not judged a tail" \
      "$PC" "$enum" "$phrase" '`behind` is observed, NOT a tail'
    assert_present "$PC: a \`diverged\` branch is a tail a plain push must not resolve" \
      "$PC" "$enum" "$phrase" '`diverged` is a tail no plain push$'
    assert_present "$PC: unpushed work is judged only for owned worktrees" \
      "$PC" "$enum" "$phrase" '^   only owned worktrees; report the rest as observed-and-not-judged'
    assert_present "$PC: with no remote, nothing is judged under the unpushed source" \
      "$PC" "$enum" "$phrase" 'no remote — nothing to push to'
    assert_present "$PC: only MERGED means the work landed" "$PC" "$enum" "$phrase" 'Only .MERGED. means the work landed'
    assert_present "$PC: a closed-unmerged branch is never deleted" \
      "$PC" "$enum" "$phrase" 'resolved by a decision, never a deletion'
    assert_present "$PC: open PRs are correlated to \`--owned\`, never listed wholesale" \
      "$PC" "$enum" "$phrase" 'only PRs whose head is an .--owned. branch, never a bare open-PR'
    assert_present "$PC: FILED items are carried forward before the merge" \
      "$PC" "$enum" "$phrase" '^   Completion: every .FILED. item is carried forward'
    assert_present "$PC: FILED URLs are required by the workspace pass, once filing ran" \
      "$PC" "$enum" "$phrase" 'Workspace: each has .tracked:. with its URL once filing ran$'
    assert_present "$PC: a URL demanded before filing would bypass the filing skill" \
      "$PC" "$enum" "$phrase" '^   before filing would force ad-hoc ticket creation outside the filing skill'
    assert_present "$PC: a no-upstream branch is not a tail where the flow does not push" \
      "$PC" "$enum" "$phrase" 'a flow that deliberately does not push treats .no-upstream. the same[.]$'
    assert_present "$PC: a \`Deferred:\` trailer counts as the durable record" \
      "$PC" "$enum" "$phrase" '[(]a .Deferred:. trailer, the PR.s comment record[)]'
    assert_present "$PC: the \`BLOCKED\` list passes straight through, no URL demanded" \
      "$PC" "$enum" "$phrase" '^   report.s .BLOCKED. list is not this source'
    assert_present "$PC: verification reuses receipts through \`workflow.py verify\`" \
      "$PC" "$enum" "$phrase" 'With RUNTIME_STATE use .workflow[.]py verify.'
    assert_order "$PC: enumerates uncommitted, unpushed, worktrees, PRs, filed items, deferred, verification, and the draft" \
      "$PC" "$enum" "$phrase" \
      "uncommitted"  '^1[.] [*][(]completion[)][*] .uncommitted.' \
      "unpushed"     '^2[.] [*][(]completion[)][*] .unpushed.' \
      "worktrees"    '^3[.] [*][(]workspace[)][*] .worktrees.' \
      "PRs"          '^4[.] [*][(]workspace[)][*] .open_prs.' \
      "filed items"  '^5[.] [*][(]completion, then workspace[)][*] [*][*]Filed items[*][*]' \
      "deferred"     '^6[.] [*][(]completion[)][*] .deferred.' \
      "verification" '^7[.] [*][(]completion[)][*] [*][*]Verification[*][*]' \
      "the draft"    '^8[.] [*][(]workspace[)][*] [*][*]The finished draft report[*][*]'
    assert_present "$PC: the draft is inspected only once it is finished" \
      "$PC" "$enum" "$phrase" 'then run this source and step 2 over it, then send'
    for p in 'one thing left' 'one honest note' 'worth flagging' 'remaining open' \
             'the only remaining item' 'for a follow-up' 'should probably' 'left for later' \
             'in a future session' 'not addressed' 'nice to have' 'TODO'; do
      assert_present "$PC: the phrase check lists \"$p\"" "$PC" "$phrase" "$n" "\"$p\""
    done
    assert_present "$PC: rewording instead of resolving is named as the failure" \
      "$PC" "$phrase" "$n" 'Do not soften the sentence'
  fi
  assert_present "$PC: resolved is the default disposition" "$PC" 1 "$n" '^.resolved. is the default'
  assert_present "$PC: the retry bound is counted per lifecycle pass" "$PC" 1 "$n" 'Each lifecycle pass runs at most twice'
  assert_present "$PC: the retry bound is not a budget the two passes share" "$PC" 1 "$n" 'not a budget the two passes'
  assert_present "$PC: the closeout must not start new scope" "$PC" 1 "$n" 'Do not start new scope'
  cl=$(find_line "$PC" 1 "$n" '^CLOSEOUT:$')
  if [ -z "$cl" ]; then
    bad "$PC: no CLOSEOUT report block"
  else
    assert_order "$PC: CLOSEOUT block carries all five keys" \
      "$PC" "$cl" $((cl + 6)) \
      "TAILS-FOUND" '^TAILS-FOUND: ' \
      "RESOLVED"    '^RESOLVED: ' \
      "TRACKED"     '^TRACKED: ' \
      "BLOCKED"     '^BLOCKED: ' \
      "PASSES"      '^PASSES: '
  fi
fi

# Each phase worker reads the reference and runs its own pass of it; none loads the whole skill.
for pair in "$ND/references/run-ticket.md workspace" "$ND/references/finish-run.md workspace" \
            "$ND/skills/review-and-merge/SKILL.md completion"; do
  f=${pair% *}; pass=${pair#* }
  n=$(total_lines "$f")
  assert_present "$f: reads \`phase-closeout.md\`" "$f" 1 "$n" \
    '^(7[.] [(]`--phase record[|]all`[)] )?Read `\$\{CLAUDE_PLUGIN_ROOT\}/skills/session-closeout/references/phase-closeout[.]md`'
  assert_present "$f: runs its $pass pass" "$f" 1 "$n" "(and run its $pass pass|^$pass pass, plus caller)"
  assert_absent "$f: does not run a pass of the whole \`notion-dev:session-closeout\` skill" "$f" 1 "$n" \
    'pass of `notion-dev:session-closeout`'
done

# The callers that invoked the closeout before reporting -- quick-dev's develop
# Phase 6, its pre-merge wiring and its Phase 3 one-PR rule -- were retired with
# quick-dev in 2.0.0. notion-dev's lean flow is pinned by verify-lean-workflow.sh.

echo "== this repo's own development rules =="

if [ ! -f CLAUDE.md ]; then
  bad "CLAUDE.md is missing (this repo's own sessions would have no convergence rule)"
else
  n=$(total_lines CLAUDE.md)
  assert_present "CLAUDE.md sets the one-PR-per-session default" \
    CLAUDE.md 1 "$n" 'One pull request per session is the default'
  assert_present "CLAUDE.md requires the closeout before reporting done" \
    CLAUDE.md 1 "$n" 'session-closeout. skill before reporting'
  assert_present "CLAUDE.md names the signal phrases as unfinished work" \
    CLAUDE.md 1 "$n" 'one thing left'
  assert_present "CLAUDE.md states that widening a PR beats splitting it" \
    CLAUDE.md 1 "$n" '[*]not[*] a reason to defer'
  # The section heading and platform rule name the suite. The runnable example uses
  # the shared fail-closed runner instead of a loop whose trailing echo could mask failure.
  assert_count "CLAUDE.md points at the harness suite" \
    CLAUDE.md 1 "$n" 'scripts/verify-[*][.]sh' 2
  assert_present "CLAUDE.md invokes run-verifications.sh" \
    CLAUDE.md 1 "$n" '^bash scripts/run-verifications[.]sh$'
  # The assertion-sensitivity rules from issue #30. Without these three lines the
  # mechanism exists but nothing tells the next session it is the rule.
  assert_present "CLAUDE.md routes every assertion through scripts/lib/assert.sh" \
    CLAUDE.md 1 "$n" '^Every assertion comes from .scripts/lib/assert[.]sh'
  assert_present "CLAUDE.md states the exactly-one-line anchor rule" \
    CLAUDE.md 1 "$n" 'requires its regex to match [*][*]exactly one[*][*] line'
  assert_present "CLAUDE.md states that a declared count is not an allowlist" \
    CLAUDE.md 1 "$n" 'that is not an allowlist, because it is'
  assert_present "CLAUDE.md states that the label is a claim the regex must honour" \
    CLAUDE.md 1 "$n" '^- [*][*]The label is a claim the regex has to honour'
fi

if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "$fails CHECK(S) FAILED"
fi
exit $(( fails > 0 ? 1 : 0 ))
