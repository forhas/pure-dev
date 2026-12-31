#!/usr/bin/env bash
# Where tickets come from: /notion-dev:new for the owner, epic-update for what a run leaves over, and
# nothing of the Notion adapter they replaced. A standing invariant.
set -uo pipefail
cd "$(dirname "$0")/.."

fails=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# shellcheck source=lib/assert.sh
. ./scripts/lib/assert.sh

ND=plugins/notion-dev
NEW=$ND/commands/new.md; TB=$ND/skills/task-breakdown/SKILL.md
EU=$ND/skills/epic-update/SKILL.md; FU=$ND/skills/epic-update/references/follow-ups.md
LN=$(total_lines "$NEW"); LT=$(total_lines "$TB"); LE=$(total_lines "$EU"); LF=$(total_lines "$FU")

echo "== new.md =="
size=$(wc -c < "$NEW" | tr -d ' ')
if [ "$size" -lt 12000 ]; then ok "new.md is under 12,000 bytes"; else bad "new.md is under 12,000 bytes ($size)"; fi
assert_present "new: the duplicate search sees closed tickets too (\`tickets list --all\`)" "$NEW" 1 "$LN" '`tickets list --all`'
assert_present "new: at most one \`AskUserQuestion\` round" "$NEW" 1 "$LN" '^`AskUserQuestion` round'
assert_present "new: what stays open goes under \`## Open questions\`" "$NEW" 1 "$LN" 'goes under `## Open questions`'
assert_present "new: a \`--file <path>\` holds the text" "$NEW" 1 "$LN" '^- `--file <path>`: the text is in that file'
S4=$(find_line "$NEW" 1 "$LN" '^## 4[.] Create$'); S5=$(find_line "$NEW" 1 "$LN" '^## 5[.] Change a ticket$')
assert_order "new: look, ask, draft, then create" "$NEW" 1 "$LN" \
  look '^## 1[.] Look$' ask '^## 2[.] Ask' draft '^## 3[.] Draft$' create '^## 4[.] Create$'
assert_present "new: the title and the text come from files, with \`--once\` and \`--body-file\`" "$NEW" "$S4" "$S5" \
  '^tickets create --title "[$][(]cat .*--once <id>-1 --body-file [.]claude/'
assert_present "new: a repeat uses the same id, so nothing is made twice" "$NEW" "$S4" "$S5" 'run the same command with the same id'
assert_order "new: the epic, its tickets, then the \"Done when\" list with real keys" "$NEW" "$S4" "$S5" \
  epic '`--type epic`' tickets '`--epic` and `--waits-for`' list '^3[.] Put the "Done when" list with the real keys'
assert_present "new: an edit carries the \`--seen\` id" "$NEW" "$S5" "$LN" '^tickets edit <key> .*--seen <text[.]seen>'
assert_present "new: an edit of a ticket that was not accepted asks before \`tickets accept <key> --seen <id>\`" "$NEW" "$S5" "$LN" \
  '`tickets accept <key> --seen <id>`'
# The example is what gets copied: ticket_model must read its list and its sections.
if PYTHONDONTWRITEBYTECODE=1 ${KNOWLEDGE_PY:-python3} - "$NEW" <<'PY'
import re, sys
sys.path.insert(0, "plugins/notion-dev/scripts")
import ticket_model as model
text = open(sys.argv[1], encoding="utf-8").read()
blocks = re.findall(r"```markdown\n(.*?)```", text, re.S)
epic = next(b for b in blocks if "Done when:" in b)
items, errors = model.done_when(model.goal_lines(epic))
assert not errors and [i["kind"] for i in items] == ["ticket", "external"], (items, errors)
ticket = next(b for b in blocks if "## Requirements" in b)
assert set(model.sections(ticket)) == {"Requirements", "Acceptance criteria", "Context", "Open questions", "Surface"}
assert len(model.questions(ticket)) == 1
PY
then ok "new: ticket_model reads the two examples"; else bad "new: ticket_model reads the two examples"; fi
assert_present "task-breakdown: one ticket is the default" "$TB" 1 "$LT" '^\*\*One ticket is the default\.\*\*'

echo "== follow-ups of a run =="
assert_present "epic-update: \`record-build\` declares the ticket changes" "$EU" 1 "$LE" '`workflow[.]py record-build --state'
assert_order "epic-update: the entry is made, then the goal is read, then the epic is closed" "$EU" 1 "$LE" \
  build 'record-build --state' goal 'knowledge[.]py epic-goal --epic' close '"op":"close_epic"'
assert_present "epic-update: closes only on \`recommendation: close\` with \`rehome\` and \`errors\` empty" "$EU" 1 "$LE" \
  '`recommendation: close`, `rehome` empty and `errors` empty'
assert_present "epic-update: a line of a dropped ticket is named, not met" "$EU" 1 "$LE" 'line whose ticket was dropped is not met'
assert_present "follow-ups: an open ticket for the same work is found first (\`tickets list --all\`)" "$FU" 1 "$LF" '`tickets list --all` once'
for f in "$EU" "$FU" $ND/references/record.md; do
  assert_absent "$f: nobody is asked about filing (\`FILING_DECISIONS\`)" "$f" 1 "$(total_lines "$f")" 'FILING_DECISIONS|[Aa]pproved FILED|filing decision'
done
if PYTHONDONTWRITEBYTECODE=1 ${KNOWLEDGE_PY:-python3} - "$FU" <<'PY'
import json, re, sys
sys.path.insert(0, "plugins/notion-dev/scripts")
import recording
packet = json.loads(re.search(r"```json\n(.*?)```", open(sys.argv[1], encoding="utf-8").read(), re.S)[1])
packet["blocks_goal"]["value"] = "no"
made = recording.followup_body(packet, {}, {"ticket": "SHOP-20", "epic": "SHOP-40", "pr_url": "https://example.invalid/7"})
assert made["to_decide"] and not made["epic"] and "Proposed epic: SHOP-40" in made["body"]
PY
then ok "follow-ups: the script takes the packet as documented"; else bad "follow-ups: the script takes the packet as documented"; fi

echo "== the Notion adapter is gone =="
for path in commands/create-task.md skills/ticket-system skills/input-source skills/ticket-interviewer; do
  if [ -e "$ND/$path" ]; then bad "gone: $path"; else ok "gone: $path"; fi
done
# init.md and issue-log still speak of Notion until they are rewritten.
left=$(grep -rnE 'ticket-system|create-task|ticket-interviewer|input-source|fetchTicket|findEpics|appendToSection|postComment|refreshEpicTasks|listEpicChildren|startEpic|updateStatus' \
  "$ND/commands" "$ND/skills" "$ND/references" "$ND/agents" --include='*.md' |
  grep -vE '^[^:]*/(commands/init|skills/issue-log/|references/convergence)' || true)
if [ -z "$left" ]; then ok "no instruction names an operation of the adapter"; else bad "no instruction names an operation of the adapter: $left"; fi

echo
if [ "$fails" -eq 0 ]; then echo "All checks passed."; else echo "$fails CHECK(S) FAILED"; fi
exit $((fails > 0))
