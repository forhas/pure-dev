#!/usr/bin/env bash
# Standing invariant: the deterministic procedures that used to live as prose the model re-executed
# every run (spec §5.10) are scripts, and each instruction site makes the one call. The scripts are
# tested (scripts/tests/test_<module>.py); this harness runs those tests and pins every call at its
# one site, so a site that drifts back to prose, or calls a script that no longer exists, goes red.
set -uo pipefail
cd "$(dirname "$0")/.."
fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }
. ./scripts/lib/assert.sh
PYBIN=${KNOWLEDGE_PY:-python3}
ND=plugins/notion-dev

# By module name, not a discover pattern: a pattern that matches no file runs nothing and passes.
unit() {    # unit <test module> <label>
  local out
  if out=$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts/tests $PYBIN -m unittest "$1" 2>&1); then
    ok "$2"
  else
    bad "$2"
    printf '%s\n' "$out" | tail -40    # a red unit test must say which test and why
  fi
}

echo "== issue_log.py =="
IL=$ND/skills/issue-log/SKILL.md
ILPY=$ND/scripts/issue_log.py
unit test_issue_log "header, entry format, dedup on the last heading, note in its own section, redaction refusals, CLI"
assert_present "issue-log makes the one \`issue_log.py\` \`record\` call with \`--evidence-file\`" "$IL" 1 "$(total_lines "$IL")" \
  'scripts/issue_log\.py" record --project "\$REPO_ROOT" --signature .* --kind .* --where .* --evidence-file <file>'
assert_present "issue-log routes a recurrence note through \`--note-file\`" "$IL" 1 "$(total_lines "$IL")" 'goes in `--note-file` on the same call'
assert_absent "issue-log no longer spells out the dedup steps" "$IL" 1 "$(total_lines "$IL")" 'Search for a line matching exactly'
assert_present "the url pattern refuses a scheme-less host of two or more labels before a slash" "$ILPY" 1 "$(total_lines "$ILPY")" '^ +r"\\b\(\?:\[A-Za-z0-9-\]\+\\\.\)\{2,\}\[A-Za-z\]\{2,\}/\|"$'
assert_present "the url pattern refuses a single-label host unless its TLD is a \`SOURCE_EXTENSIONS\` file extension" "$ILPY" 1 "$(total_lines "$ILPY")" '^ +r"\(\?<!\[\\w\.-\]\)\[A-Za-z0-9-\]\+\\\.\(\?!" \+ SOURCE_EXTENSIONS \+ r"/\)\[A-Za-z\]\{2,\}/"\)\),$'
assert_present "the script writes \`notion-dev-issues.md\`" "$ILPY" 1 "$(total_lines "$ILPY")" '^LOG_NAME = "notion-dev-issues\.md"$'
assert_present "the script refuses a field that is not \`one line\`" "$ILPY" 1 "$(total_lines "$ILPY")" 'field \+ " must be one line'
assert_present "the script dedups on the last matching heading, \`starts[-1]\`" "$ILPY" 1 "$(total_lines "$ILPY")" 'start = starts\[-1\]$'

echo "== primary_sync.py =="
PS=$ND/scripts/primary_sync.py
unit test_primary_sync "lock then fetch/checkout/ff-pull, release on a failed take, re-entrant and --held keep the lock, idempotent release, CLI"
TAKE='scripts/primary_sync\.py" take --project "\$REPO_ROOT" --session <run id> --section '
REL='scripts/primary_sync\.py" release --project "\$REPO_ROOT" --session <run id>'
for site in commands/knowledge.md:3 commands/new-info.md:1 commands/create-task.md:1 skills/epic-doc/references/write-path.md:1; do
  f=$ND/${site%%:*}; n=${site##*:}
  assert_count "$f: \`primary_sync.py\` \`take\` replaces lock, checkout and pull ($n)" "$f" 1 "$(total_lines "$f")" "$TAKE" "$n"
  assert_count "$f: \`primary_sync.py\` \`release\` ($n)" "$f" 1 "$(total_lines "$f")" "$REL" "$n"
  assert_absent "$f: no hand-written \`knowledge.py\` \`lock take\` left" "$f" 1 "$(total_lines "$f")" 'knowledge\.py" lock take'
done
assert_present "the take is knowledge.py's primary \`lock\` \`take\` under \`--run\` <run id>" "$PS" 1 "$(total_lines "$PS")" 'code, lines = lock\(root, "take", "--run", session, "--section", section'
assert_present "the base is fast-forwarded with \`--ff-only\`" "$PS" 1 "$(total_lines "$PS")" 'git\(root, "pull", "-q", "--ff-only", "origin", branch\)'
assert_order "the branch is resolved before the lock is taken, so a config error never holds it" "$PS" 1 "$(total_lines "$PS")" \
  branch 'branch = branch or epic_branch\(root\)' lock 'code, lines = lock\(root, "take"'
assert_present "any error after this call's own take releases it (\`except BaseException\`)" "$PS" 1 "$(total_lines "$PS")" '^    except BaseException:$'
assert_count "a failed or erroring take releases only a lock it \`taken\` itself (twice: the cause path and the error path)" "$PS" 1 "$(total_lines "$PS")" 'if result\["lock"\] == "taken":' 2

echo "== pr_gate.py =="
PG=$ND/scripts/pr_gate.py
RM=$ND/skills/review-and-merge/SKILL.md
GA=$ND/skills/review-and-merge/references/github-api.md
unit test_pr_gate "head and base, base contained, required and failing checks, every GraphQL thread page, failed reads never pass, CLI"
# The order in the turn (take, rebase, verify, pr-gate, confirm, merge, release) is verify-parallel.sh's.
assert_count "review-and-merge makes the one \`pr_gate.py\` \`check\` call with \`--head <reviewed-head>\` and the frozen body by \`--state\`" "$RM" 1 "$(total_lines "$RM")" \
  'scripts/pr_gate\.py" check --project "\$WORKTREE" --pr <pr> --head <reviewed-head> --base <base> --state "\$RUNTIME_STATE"' 1
assert_present "ticket renders the frozen PR body with \`pr-body\` under \`--state\`, where the review's gate finds it" "$ND/commands/ticket.md" 1 "$(total_lines "$ND/commands/ticket.md")" \
  'workflow\.py pr-body --facts pr-facts\.json --state "\$RUNTIME_STATE" --config <config>'
assert_present "github-api's merge gate is the \`pr_gate.py\` \`check\` call" "$GA" 1 "$(total_lines "$GA")" \
  'scripts/pr_gate\.py" check --project "\$WORKTREE" --pr <pr> --head <reviewed-head> --base <base> --state "\$RUNTIME_STATE"'
assert_absent "review-and-merge no longer re-queries the thread pages by hand" "$RM" 1 "$(total_lines "$RM")" 'Re-query ALL GraphQL thread pages'
assert_absent "github-api no longer lists the hand-run gate commands" "$GA" 1 "$(total_lines "$GA")" '^gh pr checks <pr> --required  '
assert_present "the gate reads checks with \`--required\`" "$PG" 1 "$(total_lines "$PG")" '\["pr", "checks", str\(pr\)\] \+ \(\["--required"\] if required else \[\]\)'
assert_present "the gate follows \`endCursor\` to the next page" "$PG" 1 "$(total_lines "$PG")" 'cursor = info\.get\("endCursor"\)'
assert_present "the gate compares the live \`body\` with the frozen body file, CRLF as LF only" "$PG" 1 "$(total_lines "$PG")" 'if body is not None and lf\(facts\.get\("body"\)\) != body:'
assert_present "the gate tells \`no (required )?checks reported\` from a failed read" "$PG" 1 "$(total_lines "$PG")" '^NO_CHECKS = re\.compile\(r"no \(required \)\?checks reported"\)$'

echo "== closeout.py =="
CO=$ND/scripts/closeout.py
SC=$ND/skills/session-closeout/SKILL.md
unit test_closeout "one key per source, @{upstream} and fork push targets by direction, PR state not ancestry, owned PRs, stashes, runtime workers, deferred trailers, failed reads in errors"
assert_present "session-closeout makes the one \`closeout.py\` \`sources\` call with \`--owned\`" "$SC" 1 "$(total_lines "$SC")" \
  'scripts/closeout\.py" sources --project <worktree> --state "\$RUNTIME_STATE" --owned <branch>'
assert_absent "session-closeout no longer carries the hand-run unpushed loop" "$SC" 1 "$(total_lines "$SC")" "rev-list --count '@\{upstream\}\.\.HEAD'"
assert_count "the seven source keys are \`uncommitted\`, \`unpushed\`, \`worktrees\`, \`open_prs\`, \`stashes\`, \`runtime_open\`, \`deferred\`" "$CO" 1 "$(total_lines "$CO")" \
  '^        "(uncommitted|unpushed|worktrees|open_prs|stashes|runtime_open|deferred)": ' 7
assert_present "a fork branch's configured push target is read from its git config" "$CO" 1 "$(total_lines "$CO")" 'git\(where, "config", "--get", "branch\." \+ branch \+ "\.remote"\)'
assert_present "a stale branch is found by its PR state, \`--state all\`" "$CO" 1 "$(total_lines "$CO")" '"pr", "list", "--head", branch, "--state", "all"'

echo "== notion_config.py =="
NC=$ND/scripts/notion_config.py
TCFG=$ND/skills/ticket-system/references/config.md
TSK=$ND/skills/ticket-system/SKILL.md
unit test_notion_config "primary config from a worktree, defaults, filled maps, resolved set, schema usability and signatures, CLI"
assert_present "config.md makes the one \`notion_config.py\` \`resolve\` call with \`--schema\`" "$TCFG" 1 "$(total_lines "$TCFG")" \
  '^python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/notion_config\.py" resolve --project "\$REPO_ROOT" --schema <file>$'
assert_present "ticket-system resolves its config through \`notion_config.py\` \`resolve\`" "$TSK" 1 "$(total_lines "$TSK")" \
  'Resolve the configuration with `notion_config\.py resolve`'
RT=$ND/scripts/runtime.py
FE=$ND/skills/ticket-system/references/find-epics.md
assert_present "a run reads its ticket only from its own project: \`Store\` of the \`config\`" "$RT" 1 "$(total_lines "$RT")" 'store = Store\(Path\(config\)\.resolve\(\)\.parent\)'
assert_present "findEpics filters by \`scopeProperties\`" "$FE" 1 "$(total_lines "$FE")" 'When `scopeProperties` is configured, add each'
assert_absent "findEpics never filters by \`staticProperties\`" "$FE" 1 "$(total_lines "$FE")" 'staticProperties'
FT=$ND/skills/ticket-system/references/fetch-ticket.md
assert_present "fetchTicket aborts on pinned \`scopeProperties\`" "$FT" 1 "$(total_lines "$FT")" 'abort here if any pinned `scopeProperties`'
assert_absent "fetchTicket never aborts on \`staticProperties\`" "$FT" 1 "$(total_lines "$FT")" 'staticProperties'
assert_absent "config.md no longer spells out the statusMap defaults" "$TCFG" 1 "$(total_lines "$TCFG")" '^inProgress  → "In Progress"$'
# The call applies the property-name defaults and every usability check (test_notion_config); the
# reference says to use its output and keeps only the rules the call cannot apply, each pinned here.
assert_absent "config.md no longer spells out a property-name default" "$TCFG" 1 "$(total_lines "$TCFG")" '\(default `"'
assert_present "config.md: use the call's values, never re-derive a default or usability by hand" "$TCFG" 1 "$(total_lines "$TCFG")" \
  'one records\. Use these values; never re-derive a default, a map entry or a property.s usability$'
assert_present "config.md: \`usable: null\` on the parent relation is checked, not guessed" "$TCFG" 1 "$(total_lines "$TCFG")" \
  '^by hand\. `usable: null` on the parent relation means its target is not comparable: check it\.$'
assert_present "config.md: an unusable parent relation is never written to or filtered on" "$TCFG" 1 "$(total_lines "$TCFG")" \
  'no operation ever writes to or filters on it'
assert_present "config.md: an unusable epic marker is never queried" "$TCFG" 1 "$(total_lines "$TCFG")" \
  '[*][*]no operation queries the property[*][*]'
assert_present "config.md: the plugin writes only \`inProgress\` and \`implemented\`" "$TCFG" 1 "$(total_lines "$TCFG")" \
  '^The plugin actively [*][*]writes[*][*] only `inProgress`.* and `implemented`'
assert_present "config.md: resolved-set membership is case-insensitive" "$TCFG" 1 "$(total_lines "$TCFG")" \
  'matches any member, case-insensitively'
assert_present "config.md: an option the live database lacks never matches, wrong in the safe direction" "$TCFG" 1 "$(total_lines "$TCFG")" \
  'simply never matches.*Wrong in the safe direction'
assert_present "config.md: headings match ignoring trailing Notion attributes" "$TCFG" 1 "$(total_lines "$TCFG")" \
  'ignoring trailing Notion attributes'
assert_present "the resolved set is \`implemented\`, \`done\`, \`cancelled\`" "$NC" 1 "$(total_lines "$NC")" '^RESOLVED = \("implemented", "done", "cancelled"\)$'
assert_present "an unknown parent relation target is usable null, never a guessed \`wrong-type\`" "$NC" 1 "$(total_lines "$NC")" \
  '^            usable = entry\["self_referential"\]          # None: unknown, never a guessed wrong-type$'
assert_present "an unusable property carries its \`missing-property:\` or \`wrong-type:\` signature" "$NC" 1 "$(total_lines "$NC")" \
  'entry\["signature"\] = \("missing-property:" if entry\["state"\] == "absent" else "wrong-type:"\) \+ key'

# Dry-run findings (LAST, notion-dev 3.0.0): each guard names the mechanism, not the prose around it.
DRY_ND=plugins/notion-dev
DRY_INIT=$DRY_ND/commands/init.md
DRY_STY=$DRY_ND/skills/ticket-system/references/styling.md
DRY_RI=$DRY_ND/scripts/review_inputs.py
DRY_REC=$DRY_ND/scripts/recording.py
DRY_WF=$DRY_ND/scripts/workflow.py
assert_present "init stages \`.mcp.json\` only when \`git check-ignore\` says it is not ignored" "$DRY_INIT" 1 "$(total_lines "$DRY_INIT")" \
  '^git check-ignore -q \.mcp\.json [|][|] git add \.mcp\.json'
assert_present "styling writes a colored heading as an \`<h2 color\` block tag" "$DRY_STY" 1 "$(total_lines "$DRY_STY")" \
  '^Write headings as `<h2 color="blue">Tasks</h2>`'
assert_present "review-inputs adopts the live body when only the host session link differs (\`attribution_only\`)" "$DRY_RI" 1 "$(total_lines "$DRY_RI")" \
  '^        attribution_only[(]frozen[.]read_bytes'
assert_present "review-inputs freezes the live body in the branch that tests \`attributed\`" "$DRY_RI" 1 "$(total_lines "$DRY_RI")" \
  '^    if not frozen[.]exists[(][)] or ours or attributed:$'
assert_present "the accepted write tools name create-pages" "$DRY_REC" 1 "$(total_lines "$DRY_REC")" \
  '^WRITE_TOOLS = .*notion-create-pages'
assert_present "record-receipt binds a create-pages call through \`equivalent_write\`" "$DRY_WF" 1 "$(total_lines "$DRY_WF")" \
  '^ +and equivalent_write[(]expected, actual[)]\),$'

# 3.0.2 field-test fixes: one mechanism each, anchored on one line.
assert_present "the budget approval instruction asks for the phrase alone as the whole message" "$DRY_ND/scripts/runtime.py" 1 "$(total_lines "$DRY_ND/scripts/runtime.py")" \
  'send this exact phrase, alone as the whole message,'
assert_present "review-accounting asks for the phrase alone as the whole message" "$DRY_ND/references/review-accounting.md" 1 "$(total_lines "$DRY_ND/references/review-accounting.md")" \
  '^phrase, alone as the whole message, only if they authorize it'
assert_present "capture cites the PR only for a refused source, never \`--no-verify\`" "$DRY_ND/skills/knowledge/references/capture.md" 1 "$(total_lines "$DRY_ND/skills/knowledge/references/capture.md")" \
  'cite the PR only, never `--no-verify`'
assert_present "create-ops: a bare file name ending in \`.md\` is written as inline code" "$DRY_ND/skills/ticket-system/references/create-ops.md" 1 "$(total_lines "$DRY_ND/skills/ticket-system/references/create-ops.md")" \
  'bare file name ending in `[.]md`'
assert_present "claim initialises submodules through \`init_submodules\`" "$DRY_WF" 1 "$(total_lines "$DRY_WF")" \
  '^            submodules = init_submodules[(]worktree[)]$'
assert_present "release-metrics takes \`--workflow\` for the catch-up script" "scripts/analysis/release-metrics.py" 1 "$(total_lines scripts/analysis/release-metrics.py)" \
  'add_argument[(]"--workflow"'
assert_present "scope reads a block-tag heading (\`<h\`) as a section boundary through \`HEADING_LINE_RE\`" "$DRY_ND/scripts/scope.py" 1 "$(total_lines "$DRY_ND/scripts/scope.py")" \
  '^HEADING_LINE_RE = .*<h'

echo
if [ "$fails" -eq 0 ]; then
  echo "All checks passed."
else
  echo "$fails CHECK(S) FAILED"
fi
exit $((fails > 0))
