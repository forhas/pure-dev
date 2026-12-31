#!/usr/bin/env bash
# Every review seat in this repo's skills is filled by a separate agent — unless the
# user forbade it.
#
# `plan-review`, the local review loop, and the completeness verifier all exist
# to get a reader who is not the party that believes the work is done. A session
# carrying a standing rule of the shape "do not dispatch subagents unless the
# user asks" reads that rule as forbidding the dispatch, fills the seat itself,
# and emits `clean` — a verdict no independent party ever produced. The failure
# is silent: the output block parses, the caller proceeds, and nothing
# downstream can tell a real review from a self-review.
#
# So every skill that dispatches a review agent must say three things, and this
# harness pins them: the dispatch is mandatory; invoking the skill *is* the
# request a generic no-subagents rule asks for; and the single carve-out — an
# explicit user prohibition — takes that seat's own no-agent path (degrade, or
# stop before the merge) rather than a self-review.
#
# The execution delegations are the deliberate exception, also pinned here: their
# subagents buy context hygiene, not independence, so they may be substituted.
#
# These are standing invariants of the skills, not change-scoped checks, so this
# harness carries no version floor to go stale.
#
# Run from anywhere: ./scripts/verify-agent-dispatch.sh
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0

ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# Assertions come from the shared library, like every other harness here.
# (cd to the repo root already happened above, so this path is stable.)
. ./scripts/lib/assert.sh

# plan-review shipped only in the retired quick-dev plugin; its dispatch pins went
# with it. notion-dev's lean flow has one combined review seat under its own contract
# (verify-lean-workflow.sh).

# ---------------------------------------------------------------------------
# review-and-merge — the local reviewer and the completeness verifier
# ---------------------------------------------------------------------------
rms=0
# The repo-local copy under .claude/skills is the only review-and-merge with these
# two seats; notion-dev's lean skill is pinned by verify-lean-workflow.sh.
for S in .claude/skills/review-and-merge/SKILL.md; do
  [ -f "$S" ] || continue
  n=repo-local
  rms=$((rms + 1))
  L=$(total_lines "$S")

  echo "== $n review-and-merge dispatch =="

  assert_present "$n: the skill states the rule for the agents it dispatches" \
    "$S" 1 "$L" '^### Dispatching this skill.s agents$'

  assert_present "$n: both seats exist for independence from the party that believes the work is done" \
    "$S" 1 "$L" 'independence from the party that believes the work is done. Whoever runs this skill'

  assert_present "$n: filling a seat yourself is the absence of the check" \
    "$S" 1 "$L" 'it is the absence of the check, reported as the check'

  assert_present "$n: invoking the skill is itself the request for those agents" \
    "$S" 1 "$L" '\*\*Invoking this skill is the request for those agents\.\*\*'

  assert_present "$n: a standing no-subagents rule does not skip a dispatch" \
    "$S" 1 "$L" 'do not dispatch subagents unless the user asks for one'

  assert_present "$n: the only carve-out is a prohibition the user stated explicitly" \
    "$S" 1 "$L" '\*\*Unless the user explicitly disallowed it\*\* —'

  assert_present "$n: a forbidden reviewer dispatch stops before the merge" \
    "$S" 1 "$L" '\*\*stop before the merge\*\* and report the prohibition as the reason'

  assert_present "$n: the merge never rests on your own reading of the diff" \
    "$S" 1 "$L" 'Never merge on your own reading of the diff'

  assert_present "$n: a forbidden verifier dispatch takes the degradation path" \
    "$S" 1 "$L" 'every criterion counted in `CRITERIA-UNVERIFIED`, the prohibition as its reason'

  assert_present "$n: a degraded completeness result never resolves to \`clean\`" \
    "$S" 1 "$L" 'It never resolves to `clean`'

  assert_present "$n: the final report names the unfilled seat and the prohibition" \
    "$S" 1 "$L" 'name the unfilled seat and the prohibition in the final report'

  # The sweep's own reviewer-unavailable branch says an unreviewable batch merges anyway.
  # Read as covering a *prohibited* reviewer it would override the stop above, which is the
  # one outcome the rule exists to prevent — so the branch has to disclaim that reading.
  assert_present "$n: a prohibited reviewer is not the sweep-s unavailable reviewer" \
    "$S" 1 "$L" 'A local reviewer the user prohibited is not "unavailable" in that sense'
  assert_present "$n: the sweep branch does not override the stop before the merge" \
    "$S" 1 "$L" 'stops before the merge and this branch does not override it'

  # The subsection governs the two loops below it, so it has to come first, and
  # the reviewer's stop has to precede the verifier's degradation — the two paths
  # are deliberately different and a reader who meets them out of order will take
  # the wrong one.
  assert_order "$n review-and-merge: the rule precedes both seats and precedes the loop it governs" \
    "$S" 1 "$L" \
    "dispatch rule heading" '^### Dispatching this skill.s agents$' \
    "request rationale"     '\*\*Invoking this skill is the request for those agents\.\*\*' \
    "explicit carve-out"    '\*\*Unless the user explicitly disallowed it\*\* —' \
    "reviewer stop"         '\*\*stop before the merge\*\* and report the prohibition as the reason' \
    "verifier degradation"  'every criterion counted in `CRITERIA-UNVERIFIED`, the prohibition as its reason' \
    "local review loop"     '^### Local review loop \(reviewer unavailable\)$'
done

# ---------------------------------------------------------------------------
# The callers — review seats point at the rule; execution delegations may substitute
# ---------------------------------------------------------------------------
echo "== callers =="

# A DISPATCHED FLOW UNIT DISPATCHES NOTHING IT MUST WAIT ON.
# The proxy respondent exists to keep the agent that wrote a review finding out of the
# interview seat. A dispatched record unit never wrote it — it got the packet second-hand —
# so the proxy buys it nothing, and costs it the run: a dispatched agent has no *waiting*
# state, so it ends with no `RECORD:` block, the caller reads that as a dispatch failure and
# recovers inline, and the grandchildren deliver after the run is over. Measured twice on
# notion-dev 0.29.0 in a client (`unexpected:record-unit-not-dispatched`). The rule is one
# flag threaded through create-task and epic-update, so each hop is pinned separately: a hop
# that goes quiet silently restores the nested dispatch. (2.0.0 removed the legacy record
# unit, its only dispatched caller; the flag stays for any dispatched unit.)
CT=plugins/notion-dev/commands/create-task.md; CTL=$(total_lines "$CT")
EU=plugins/notion-dev/skills/epic-update/references/with-followups.md; EUL=$(total_lines "$EU")
assert_present "create-task: the \`--no-proxy\` flag answers Phase 2.1 from the \`--context-file\` packet instead of dispatching a proxy respondent" \
  "$CT" 1 "$CTL" '`--no-proxy` \| Answer Phase 2\.1.s interview from `--context-file`.s packet directly, in this agent, instead of dispatching a proxy-respondent subagent'
assert_present "create-task: a dispatched unit cannot wait on a grandchild proxy" \
  "$CT" 1 "$CTL" 'cannot wait on a grandchild agent: a proxy spawned from inside it ends the unit'
assert_present "create-task: only a dispatched flow unit passes \`--no-proxy\`; the inline paths keep the proxy respondent" \
  "$CT" 1 "$CTL" 'a dispatched flow unit passes `--no-proxy`.*inline paths.*do \*\*not\*\* pass it, and keep the proxy respondent'
# A carve-out stated once, beside three operational instructions that still say "dispatch",
# is the nested dispatch with a paragraph next to it. Caught as a P1 on this PR's round 2.
# Every site that tells the agent to dispatch the proxy is conditioned, and pinned separately.
assert_present "create-task: the phase table row conditions the proxy on \`--no-proxy\` being absent" \
  "$CT" 1 "$CTL" '\| 2\.1 interview \|.*proxy-respondent subagent.*unless `--no-proxy`'
assert_present "create-task: the dispatch instruction itself is conditioned on \`--no-proxy\`" \
  "$CT" 1 "$CTL" 'Unless `--no-proxy` was supplied.*dispatch the subagent with the context packet'
assert_present "create-task: Phase 2.1's non-interactive routing names the \`--no-proxy\` exception" \
  "$CT" 1 "$CTL" "In \*\*non-interactive mode\*\*, the interviewer.s questions go to the proxy-respondent subagent.*unless \`--no-proxy\` was supplied"
assert_has "create-task: lean inline callers share record without the dispatched-unit exemption" \
  "$CT" 'lean ticket and finalize running `references/record.md` — do **not** pass it'
# The hint is the user-visible flag list; a table counting eight beside a hint listing seven is
# the kind of drift nobody reads until it is wrong in a client.
assert_present "create-task: the \`argument-hint\` frontmatter lists \`--no-proxy\` with the other flags" \
  "$CT" 1 "$CTL" '^argument-hint:.*\[--provenance=<marker>\] \[--no-proxy\]' 
assert_present "epic-update: includes \`--no-proxy\` exactly when the caller passed \`NO_PROXY: true\`, never otherwise" \
  "$EU" 1 "$EUL" 'Include `--no-proxy` exactly when the caller passed `NO_PROXY: true`\*\*, and never otherwise'
# Position is the whole of this one: create-task parses flags off the FRONT of the argument
# string, so a flag trailing `prompt:` is prompt text and the mode never activates. Caught as a
# P1 on this PR's own round 1, against a template that read correctly everywhere else.
assert_present "epic-update: the template puts \`--no-proxy\` before the \`prompt:\` argument, where flags are parsed" \
  "$EU" 1 "$EUL" '\[--no-proxy\] prompt:<finding title>'

# ---------------------------------------------------------------------------
# notion-dev plugin agents — fixed model/effort/context, addressed as notion-dev:<name>
# ---------------------------------------------------------------------------
# A dispatch that names no agent runs on the session's model with the project's whole
# CLAUDE.md. Measured: 147 review subagents, none naming a model, each starting near 53k
# tokens. The agent files fix the default model and drop the CLAUDE.md (the packet replaces it).
echo "== notion-dev agents =="
AG=plugins/notion-dev/agents
agent_pin() { # <file> <label> <regex>
  assert_present "$2" "$1" 1 "$(total_lines "$1")" "$3"
}
for pair in reviewer:opus:high reviewer-light:sonnet:high scout:haiku: fact-checker:sonnet:; do
  a=${pair%%:*}; rest=${pair#*:}; m=${rest%%:*}; e=${rest#*:}
  F=$AG/$a.md
  if [ ! -f "$F" ]; then bad "agent $a: $F is missing"; continue; fi
  agent_pin "$F" "agent $a: frontmatter name is $a" "^name: $a\$"
  agent_pin "$F" "agent $a: model is $m" "^model: $m\$"
  agent_pin "$F" "agent $a: omitClaudeMd is true" '^omitClaudeMd: true$'
  if [ -n "$e" ]; then agent_pin "$F" "agent $a: effort is $e" "^effort: $e\$"
  else assert_absent "agent $a: no effort pinned" "$F" 1 "$(total_lines "$F")" '^effort:'; fi
  # hooks, mcpServers and permissionMode are ignored for plugin agents; shipping them misleads.
  assert_absent "agent $a: no ignored frontmatter key (hooks, mcpServers, permissionMode)" \
    "$F" 1 "$(total_lines "$F")" '^(hooks|mcpServers|permissionMode):'
done
# Reviewers read and run read-only commands; the only write is the publication kit's submission file.
for a in reviewer reviewer-light; do
  F=$AG/$a.md
  [ -f "$F" ] || continue
  agent_pin "$F" "agent $a: tools are the read set plus Bash and Write, no Edit" \
    '^tools: Read, Grep, Glob, Bash, Write$'
  agent_pin "$F" "agent $a: the body limits writes to submission.json" 'Write only .submission\.json.'
done
F=$AG/scout.md
[ -f "$F" ] && agent_pin "$F" "agent scout: tools are read-only (no Edit, no Write)" '^tools: Read, Grep, Glob, Bash$'

# The fact-checker gets no MCP access: Notion evidence arrives in the packet, never by fetch.
F=$AG/fact-checker.md
if [ -f "$F" ]; then
  agent_pin "$F" "agent fact-checker: tools are exactly the read set plus Write" \
    '^tools: Read, Grep, Glob, Bash, Write$'
  assert_absent "agent fact-checker: no Edit and no mcp__ tool in tools" \
    "$F" 1 "$(total_lines "$F")" '^tools:.*(Edit|mcp__)'
  agent_pin "$F" "agent fact-checker: the body limits writes to submission.json" 'The one file you write is .submission\.json.'
  agent_pin "$F" "agent fact-checker: Notion evidence absent from the packet is \`unverifiable\`" \
    'return `unverifiable` with citation `notion evidence not in packet`'
fi
FR0=plugins/notion-dev/references/fact-routing.md
assert_present "fact-routing: a Notion-state fact without a packet snapshot is \`unverifiable\`, citing notion evidence not in packet" \
  "$FR0" 1 "$(total_lines "$FR0")" 'only that\. No snapshot means `unverifiable` with citation .notion evidence not in packet.,'
assert_present "fact-routing: the checker never fetches Notion" \
  "$FR0" 1 "$(total_lines "$FR0")" 'never a Notion fetch'
# The checker's brief is facts.py's RULES (its packet's fact_rules), not fact-routing.md: pin the
# Notion-snapshot rule where the checker actually reads it.
FPY=plugins/notion-dev/scripts/facts.py
RMS0=plugins/notion-dev/skills/review-and-merge/SKILL.md
assert_present "facts.py RULES: Notion state only from a captured snapshot the evidence names" \
  "$FPY" 1 "$(total_lines "$FPY")" '"read-only command re-run; Notion state only from a captured snapshot the evidence names, "$'
assert_present "facts.py RULES: no snapshot is unverifiable with citation 'notion evidence not in packet'" \
  "$FPY" 1 "$(total_lines "$FPY")" '"else unverifiable with citation .notion evidence not in packet.\)\.'
assert_present "facts.py RULES: evidence the checker cannot reach read-only is unverifiable" \
  "$FPY" 1 "$(total_lines "$FPY")" '"statement the evidence does show; unverifiable when the evidence is one you cannot reach "$'
assert_present "facts.py RULES: unsupported only when reachable evidence contradicts or does not show the fact" \
  "$FPY" 1 "$(total_lines "$FPY")" '"citation naming it; unsupported only when evidence you can reach contradicts or does not "$'
assert_present "facts.py RULES: a contradiction in any reachable evidence is unsupported, even with other evidence out of reach" \
  "$FPY" 1 "$(total_lines "$FPY")" '"show the fact\. A contradiction in any evidence you can reach is unsupported, even when "$'
assert_present "facts.py RULES: unverifiable only when nothing reachable bears on the fact" \
  "$FPY" 1 "$(total_lines "$FPY")" '"other evidence is out of reach; unverifiable only when nothing reachable bears on the fact\. "$'
assert_present "review-and-merge: switching to local review records \`fallback:local-code-review\`" \
  "$RMS0" 1 "$(total_lines "$RMS0")" 'do not retrigger that external seat during this run; record `fallback:local-code-review`$'

echo "== agent dispatch sites =="
RMS=plugins/notion-dev/skills/review-and-merge/SKILL.md; RML=$(total_lines "$RMS")
assert_present "review-and-merge: product lane dispatches notion-dev:reviewer" \
  "$RMS" 1 "$RML" 'notion-dev:reviewer`.*product'
assert_present "review-and-merge: internal lane dispatches notion-dev:reviewer-light" \
  "$RMS" 1 "$RML" 'notion-dev:reviewer-light`.*internal'
assert_present "review-and-merge: a models.review-<lane> override is passed at the dispatch" \
  "$RMS" 1 "$RML" 'models\.review-<lane>` override'
assert_present "review-and-merge: the session reads review-check counts only" \
  "$RMS" 1 "$RML" 'review-check. counts only'
assert_lacks "review-and-merge: no general-purpose dispatch" "$RMS" 'general-purpose'
TKT=plugins/notion-dev/references/run-ticket.md; TKL=$(total_lines "$TKT")
assert_present "run-ticket: the bug-investigation scout is notion-dev:scout" \
  "$TKT" 1 "$TKL" 'notion-dev:scout'
assert_lacks "run-ticket: no general-purpose dispatch" "$TKT" 'general-purpose'
FR=plugins/notion-dev/references/fact-routing.md; FRL=$(total_lines "$FR")
assert_present "fact-routing: the checker is notion-dev:fact-checker" \
  "$FR" 1 "$FRL" 'notion-dev:fact-checker'
assert_lacks "fact-routing: no general-purpose dispatch" "$FR" 'general-purpose'
assert_lacks "reviewer-recovery: no local-code-review skill reference" \
  plugins/notion-dev/references/reviewer-recovery.md 'local-code-review'
assert_lacks "signatures: the fallback row names no stale call site" \
  plugins/notion-dev/skills/issue-log/references/signatures.md '`ticket.md`, `finalize.md` | the configured reviewer was unavailable'

echo "== dispatch set =="
if [ "$rms" -gt 0 ]; then
  ok "$rms review-and-merge skill(s) checked (discovered by glob, never listed)"
else
  bad "no .claude/skills/review-and-merge/SKILL.md found — the set cannot be empty"
fi

if [ "$fails" -eq 0 ]; then
  echo "ALL CHECKS PASSED"
else
  echo "$fails CHECK(S) FAILED"
fi
exit $(( fails > 0 ? 1 : 0 ))
