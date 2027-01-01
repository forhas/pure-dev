# Enumerated issue-log signatures

The one place that defines the named signatures the notion-dev plugin writes. Call sites cite these names; they never redefine them and never coin variants. `../SKILL.md` owns the grammar, the entry format, the redaction contract and the list of conditions that are routine and must not be logged.

## Registry

| Signature | Kind | Site | Condition | Frequency |
|---|---|---|---|---|
| `unavailable:github` | degraded | any call of `tickets`, `workflow.py` or `gh` | GitHub did not answer, refused for a rate limit, or `gh` is not signed in (`tickets` exit 2). `Kind` is `failed` when the run stopped for it | once/run |
| `error:tickets` | unexpected | any call of `tickets` | the command itself failed (exit 3), or refused something the ticket shows to be allowed. A plain refusal (exit 1) is never logged | once/run |
| `card:source-failed` | degraded | `scripts/card.py` (written by the script, never by hand) | a configured source did not read | once/day |
| `card:section-failed` | degraded | `scripts/card.py` (written by the script, never by hand) | a card section raised | once/day |
| `fallback:local-code-review` | degraded | `review-and-merge` | the configured reviewer was unavailable; the internal-review agent (`notion-dev:reviewer` or `reviewer-light`) was the fallback, so no cross-model review validated the PR | once/run |
| `retry-exhausted:verify` | failed | `run-ticket.md` | the verify step never passed after its retries | per occurrence |
| `unexpected:completeness-verifier-contract-invalid` | unexpected | `review-and-merge` | the completeness verifier ran and returned output failing the contract check on both the initial dispatch and its one permitted retry. Distinct from a verifier that never ran (no output at all), which is an external dispatch failure: this one means the gate could not parse a verifier that did respond, so the defect is in the prompt, the contract, or the parse — a plugin defect, never a verdict about the work | once/run |
| `unexpected:review-report-not-persisted` | unexpected | `run-ticket.md`, `finish-run.md` | **this invocation's** `review-report-<KEY>-<id>.md` write did not land — judged by the write's own status, or by reading the file back and matching the content just written. **Never by the file merely existing**: the path is deterministic per ticket and both callers are re-runnable, so a stale report from an earlier run of the same ticket satisfies an existence test while this run's write failed — and this entry would then be suppressed in precisely the case it exists to catch, leaving the recovery path to consume another run's dispositions as this one's. The write is best-effort and never fails the run, so without this entry a persist that never happened is indistinguishable from one that did | once/run |
| `partial:epic-update` | degraded | `epic-update`, for `run-ticket.md` and `finish-run.md` | `epic-update` returned `partial`, or a `FAILED-TO-FILE` line | once/run |
| `partial:epic-doc` | degraded | `run-ticket.md`, `finish-run.md`, `pick-ticket.md` | `epic-doc`'s `record` returned `EPIC-DOC: failed` — a git assertion failed before the write, or the `docs(epic):` commit could not be pushed to the base branch. The `CAUSE:` line names which; a local commit left behind by a rejected push is reported to the closeout as a tail, never force-pushed | once/run |
| `partial:new-info` | degraded | `new-info.md` | a `note --apply`, or a bootstrap on that path, returned `EPIC-DOC: failed`; a hold, an edit or a note on a ticket or its epic failed. The report names which epic and which step. Never for an `unaffected` skip — that is a judgment, not a failure — and never for a rejected push alone beyond the `failed` it already produced: the remaining epics are reported skipped, not partial. | once/run |
| `partial:fact-routing` | degraded | `references/fact-routing.md` | a ticket run could not route its cross-epic facts: the independent fact-check worker could not be dispatched, delivered nothing, timed out, or was rejected twice; or `/notion-dev:new-info --route` stopped on a precondition or a refused `route-view`. Every affected fact is handed off to the user instead, so nothing is lost — but nothing was routed either. Never for a fact the decision handed off by its rules: that is the gate working | once/run |
| `partial:knowledge-retrieve` | degraded | `knowledge/SKILL.md` | `iwe` missing or `retrieve` failed; brief served alone | once/run |
| `partial:knowledge-retrieve-truncated` | degraded | `knowledge/SKILL.md` | `retrieve` fit only part of the reachable concepts in `retrieveBudget`; the text is kept | once/run |
| `partial:knowledge-capture` | degraded | `knowledge/SKILL.md` | `check` failed or push rejected; nothing written or commit unpushed | once/run |
| `lock-stale:primary` | unexpected | any locked section | `knowledge.py lock take` broke an `owner` older than 60 minutes; the report names the old owner | once/run |
| `lock-timeout:primary` | degraded | any best-effort locked section | `knowledge.py lock take` timed out (`--wait 600`); the section was skipped and the report says which | once/run |
| `missing-dependency:iwe` | degraded | `new-info.md`, `knowledge.md`, `setup.md` | `iwe` absent or below 0.19 at one of the three sites that actually probe for it: `/notion-dev:knowledge`'s precondition block, `/notion-dev:new-info`'s preconditions, and `/notion-dev:setup`'s preflight. **Whether the run aborts is the site's call, not this row's**: `/notion-dev:knowledge` aborts, because every one of its operations is the bundle; `/notion-dev:new-info` and `/notion-dev:setup` state plainly that they do not, because routing a fact and writing a config are still worth doing when the bundle write degrades. `run-ticket.md` and `pick-ticket.md` are deliberately **not** sites — they touch the bundle only through `retrieve`, which degrades to the brief alone and records `partial:knowledge-retrieve`, so a probe there would stop a run that has no reason to stop | once/run |

**A degraded review and a partial epic update are logged by the session that runs the ticket**, once, from the output those skills return.

**Names from before 5.0.0** (`missing-property:…`, `wrong-type:…`, `option-missing:…`, `prefix-mismatch:…`, `mcp-unavailable:…`, `mcp-error:…`) described the ticket store of that time. They stand in old logs, and nothing writes them any more.

## Adding a signature

1. Add the row here first, with a concrete name: no `<placeholder>` in it.
2. Cite the name at the call site, in the form: ``Record `<signature>` per `notion-dev:issue-log`.``
3. Run `scripts/verify-runtime-feedback.sh` in the plugin's repository: it compares the names cited across the plugin with this table.
