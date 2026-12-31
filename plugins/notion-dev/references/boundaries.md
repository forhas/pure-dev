# Deterministic boundaries

Runs use schema 6 / result contract 5. No new agent, scheduler or provider-authentication
stack. Platform caveats: `references/runtime.md`, Platform.

Review consumption uses `references/review-accounting.md`: bounded index, lossless finding pages,
hash-bound dispositions before acceptance, and actual user authorization for one extra correction
review. Existing compact delta partitioning and all source/evidence freshness checks remain.

## Actual host captures

SessionStart exports NOTION_DEV_SESSION_ID and NOTION_DEV_TRANSCRIPT from the host's hook
payload. Restart Claude Code after updating. Custom Claude homes work without guessing paths.
An explicit --transcript/--session may name the actual parent log when the hook lacks the path;
never select another session or synthesize a log. Windows paths are decoded and shell-quoted.

The transcript is evidence for two things: an approval the owner typed, and the tool call of a
Skill hook. Foreign/child sessions, conflicting IDs, failed responses and incomplete tails fail
closed. If a message or call is not yet flushed, wait and retry the capture, not the call. No
retyping, escaping or summaries. The local host and its log are trusted, not attested: a forged log
can forge local evidence. Missing evidence stops; no fabricated fallback.

The ticket itself is not captured: `runtime.py ticket` and `refresh` read it from GitHub.
On an authorized takeover, claim/resume-pr first transfers session ownership and clears the old
freshness receipt; run `ticket` next, before implementation, review or any write.

## One factual owner; freeze author-written ticket narrative

Keep decision, essential reason, evidence and release obligations in context.md during authoring.
Accepted recording facts own downstream summaries after review. Correct affected code/docs/PR
occurrences in one batch, in place, rather than appending a story while retaining the old claim.
A new factual claim requires evidence and review even when labeled non-blocking.

Freeze author-written ticket narrative before internal review. Its stage and claim are read live. Final Implementation/review history is written once during recording. If a required
pre-merge narrative edit cannot wait, include it before its source is independently reviewed.
Never ignore human changes under the same headings.

PR facts use `requirement` (string) and `behavior`, `validation`, `risks`, `mandatory` (objects
with stable semantic keys and fact-string values). Corrections
replace a key, not a positional array element or an appended competing explanation. Duplicate
named paragraphs fail rendering. Review status stays outside these facts.
Use stable named facts, retaining all mandatory disclosures and distinguishing merge
prerequisites from release obligations. Never invent sign-off. Use the rendered file for the PR;
rendering is not verification. Correct facts into a new output file, keeping human edits.
Review history stays in runtime, not the PR body.
For numerical claims a value may be `{kind:"ratio",numerator:19,denominator:71,unit:"errors",
population:"retained tail only",source:"archive reference"}`, or `{kind:"comparison",
baseline:{p50:100,p95:200},observed:{p50:104,p95:190},nonincrease:false,unit:"ms",
population:"one run",source:"archive reference"}`. The renderer computes arithmetic and rejects
a requested nonincrease contradicted by any column. It does not validate invented input numbers.
Independent review must check source values and inference: a truncated tail sample cannot
establish whole-run proportions or rank of bias, nor does admission shedding alone prove latency
safety. Reuse immutable benchmark evidence when correcting prose; do not rerun merely to reword it.
Any other string fact carrying a figure (a unit, percentage or multiplier) must cite the artifact
that produced it — `(artifact: test_name)`, a verification receipt, an exported JSON/CSV or a
generated diff — or, for a defined parameter only, an immediately following `(spec: <section>)`.
Use configured `figureUnits`; spec citations never substantiate a measured improvement.
Otherwise rendering fails. Restating a figure in a sentence is not evidence, and the
combined reviewer audits the artifact references, not the prose around them.

## Release obligations are one ledger

A *release* is whatever makes a change reach its consumers — a versioned release, a deployment
(test or production) or an activation; consumers may be external or internal. Every
merged-but-undelivered obligation — a contract change its consumers must accept, a release note,
a config line, a measurement that gates delivery — is one `## Release obligations` item in
the epic brief (epic-doc `format.md`), with its source ticket, whether sign-off is needed and the
automated gate (if any) that surfaces it. Request sign-off once per release from that list, not
per ticket; who signs off is project knowledge (its instructions file), never plugin logic. A
deliverable promised to someone is a `commitment:` item; selection warns when it is merged but
undelivered while later children keep adding obligations ahead of it.

## Compact delta publication

Use `workflow.py review-prepare` for new full/delta dispatches. It verifies the committed tree
before allocating a worker and provides `verification_receipts`. Generated reports declared via
`verify.steps[].outputs` or `--output STEP=PATH` are archived after the producing command; a
missing/not-regenerated output fails verification. Cite the archive with its receipt, not its
mutable source path. A later contradictory run blocks reuse and needs affected-claim review.
For independent targeted commands, `runtime.py verify --output PATH` also archives outputs.
Only named outputs are archived: never recursively collect build directories or secrets.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" review-inputs --state "$RUNTIME_STATE" --worktree "$WORKTREE" --pr <owner/repository#number>
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" review-prepare --project "$REPO_ROOT" --state "$RUNTIME_STATE" --worktree "$WORKTREE" --inputs <returned-inputs-path>
```
The first helper reads the live PR with gh, verifies its HEAD, derives the actual base/head diff
and snapshots the authoritative ticket/inventory. Fetch missing base commits through the host,
then retry; never guess a base. Specifications come from the project's `specSources`; arbitrary
coverage/log files cannot become a spec.
Do not dispatch with instructions to ignore stale inputs. Full/delta dispatches use this path.
Extra immutable benchmark archives may use `--file <name>=<path>` under accurate labels.
Once a run binds typed inputs it cannot downgrade.
For delta add `--previous <accepted-worker>` and changed named inputs. Refresh typed sources or
explicitly remove obsolete ones; no implicit stale inheritance. Prepare inputs BEFORE requesting
an extra correction-review allowance so its exact scope is authorized. `review-prepare` rechecks
the live PR and budget before verification. Before merge run `workflow.py review-check --state
<state> --worktree <path> --worker <accepted-review-id>`; changed body/base/head needs affected
review, not a prose override. Its local receipt is bound to that worker/session for five minutes
and required by merge-gate for typed packets. It performs no provider writes and does not
replace the ticket freshness gate. A race after observation remains a provider API boundary;
merge still uses --match-head-commit.
Keep declared `--depends` consistent. Logs are in the generated manifest: do not supply an old
test_log separately. Applicable inherited test-log inputs refresh to the new receipts.

Read delta.json, required paged sections, and delta_publication's prior index first. Prior
verdicts and references to audit/recording sections replace eager full-report loading. Retrieve
full sections only for affected claims or a specific doubt. Full evidence remains available.
Whole-file dependency checks remain conservative; no automatic "comment edits are safe" rule.

A delta can publish the following alternative to the full result:
```json
{
 "report":"Concise changed-scope conclusion",
 "requirements_complete":true,
 "delta_review":{"previous":"<id>","manifest_sha256":"<hash>","checked_requirement_ids":["R1","AC1"],"disposition":"sufficient"},
 "delta_result":{
   "baseline_sha256":"<delta_publication hash>",
   "changed_requirements":[{"id":"R1","verdict":"met","citation":"<new evidence>"}],
   "reused_requirement_ids":["AC1"],
   "updated_sections":{"claims":{"status":"checked","evidence":"<claims examined>","findings":[]}},
   "reused_sections":["code_review","blocking_findings","caveats","triage","recording"]
 }
}
```
Partition every requirement and section exactly once. Include correction_review when required;
correction_reuse remains runtime-owned. requirements_complete/delta_review are current independent
attestations, not inherited. Check indirect effects on EVERY ID. Only current evidence may be
inherited; changed judgments still need resolved citations. Updated sections are complete
replacements, retaining applicable release obligations and accepted corrections. Explicit reuse
means the independent reviewer found that section still applicable. Runtime assembles the full
result and applies the existing publication/merge gates; full publication remains supported.
Reports render audit counts, not a second copy of their evidence; complete audit objects
remain in the same result.

## Canonical recording and execution

`record-plan --review-worker <final-accepted-id>` selects the actual result, inventory and
runtime verification receipts; no consume wrapper, older result or manual evidence copying. Unknown verification stays unknown. Full review archives
remain intact; only the redundant rendered narrative is omitted from the canonical view.

`record-next --state <state> [--begin]` returns one operation in the existing plan order.
`plan-children` means declare the complete write set, not execute the parent. Use `record-view
--state <state> --name review --field recording` or names requirements/verification/
release_obligations/accepted_claim_corrections for complete scoped facts, never head/tail/cut.
`confirm-children` returns the receipt for already-confirmed children; confirm that parent through
record-outcome. `complete` means the plan is reconciled, not that closeout may be skipped.

Declare children with record-children. A change to a ticket is a `ticket_call`:
```json
[{"name":"epic-log","target":"<ticket or epic URL>","data":{
 "ticket_call":{"op":"comment","args":{"key":"SHOP-40","kind":"epic-log","text":"<Markdown for people>"}}
}}]
```
| `op` | `args` |
|---|---|
| `create` | `title`, `type`, `body`; optional `epic`, `waits_for` (list), `to_decide` (true/false) |
| `comment` | `key`, `kind` (`epic-log`, `note`, …), `text`: what was done, checks, decisions, open points; no hashes, internal ids or operation names |
| `tick` | `key`, `verdicts`: criterion text to `met`, `not-met` or `unverified` |
| `move` | `key`, `to`; optional `reason`; `ready` needs `seen`. A dropped or delivered ticket stays so; a merged one is not dropped |
| `accept` | `key` of a ticket this run created for the owner, never its own; `seen`, which `tickets show` prints with the text; optional `epic` |
| `close_epic` | `key`; optional `open_tickets` (`keep` or `drop`) |

`record-run` makes it (`references/record.md` step 2), once, however often it is run. Do not make it with
`tickets` or `gh`.

A configured Skill hook is a `host_call`, `{"name":"Skill","input":{"skill":"<name>","args":"<text>"}}`:
`record-next --begin`, then invoke that exact tool/input once.
`record-receipt --state <state> --operation <id>` selects the exact frozen tool/input and binds it to
the session, frozen input and durable begin. Inspect the response/readback before record-outcome
confirmed with its actual receipt. Tool transport success alone is not successful provider work.

Local synchronous hooks instead declare `local_command: {"argv":["<interpreter>","<script>"],
"cwd":"<directory>"}`. Use record-run: it journals begin, executes without shell interpolation,
saves logs and confirms exit 0. The command's contract must mean completed work, not background
launch. Nonzero/timeout/interruption is unknown outcome because partial effects may exist.
Confirmed hooks never replay. Do not invent a script to replace a configured skill.

Use actual UTF-8 JSON files, not /dev/fd or hand-escaped Python path literals.

## Measurement

### Common recording builders

For ticket-status, ticket-resolution and epic-record `plan-children`:
```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" record-build --state "$RUNTIME_STATE" --parent <operation-id>
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" record-next --state "$RUNTIME_STATE"
```
then `record-run` for each change it returns. The builder takes the text from the accepted review; it
does not paraphrase acceptance criteria, infer approval, or decide an epic is complete. In a comment's `text`,
`{{follow-up-1}}` becomes a link to the ticket that the change of that name, of the same parent, made.

`record-children` also accepts flat recipes for a host tool: `{"name","target","tool","input"}`. This only
removes wrapper construction, not scope checks. Local synchronous
hooks still use local_command/record-run; never replace a configured skill with an invented script.

## Performance checks

Regression fixtures are not proof of live savings. Track capture errors, self-induced full
reviews, stale-copy/induced findings, delta/full fresh-token ratio, report/view sizes, recording
requests and post-completion turns. Measure parent plus children; cache reads separately.
No omitted requirements, silent stale reuse, truncated evidence or weaker correctness gates.
