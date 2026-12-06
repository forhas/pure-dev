# Recording recovery — when an operation is not simply confirmed

Read by `references/record.md` when `record-next`/`record-input` returns `reconcile`, an
operation is unknown-outcome, a readback does not match the intended effect, an effect
happened before its begin, or a merged PR has no surviving review worker. `python3` stands for `knowledge.python`, as everywhere.

**Landed-effect recovery:** never undo a correct write to obtain a matching receipt. Never
untick/re-tick AC or replay an append after unknown outcome. For the known Notion differences
(absent versus false `allow_async`, or one final newline on insert_content), fetch the target
again and use `workflow.py record-reconcile --state "$RUNTIME_STATE" --operation <child-id>
--readback-call-id <actual-fetch-id>` (optional `--call-id <actual-write-id>`). It binds the
original attempt, actual exchange and fresh readback without changing intent or executing writes.
All other arguments remain exact. Then confirm with record-outcome. For provider reformatting
it returns `judge-effect`, frozen evidence and three binding hashes. The ticket-system adapter
compares the COMPLETE intended effect/readback, including append uniqueness and unrelated
content. Only if matched, save those hashes plus `verdict: "matched"` and a nonempty `evidence`
explanation, then repeat reconciliation with `--readback-verdict <json-path>`. This is an
explicit trusted-host semantic judgment, not automatic text equality or provider attestation.
Missing/partial/duplicate effects, material argument differences, foreign sessions or
unavailable evidence remain unknown. Never invent a matching verdict. This also works with an
existing unknown-outcome child in the same bound host session. Do not reset a journal or invent
a begin. A takeover lacking the original session binding needs explicit reconciliation of
ownership/evidence, not a forced successful receipt. Never repair a mismatch with more writes.

**A different-text create** is NOT equivalent formatting. `record-receipt` quarantines that
operation against replay even if someone later labels it failed. For one already-created page
whose parent/properties/title match exactly, use `workflow.py record-discrepancy --state
<state> --operation <id> --call-id <actual-create> --readback-call-id <fresh-fetch> --explanation
"<complete difference and effect assessment>"`. It captures both texts and fresh readback,
returns an explicit user approval challenge, and performs no provider write. Show the evidence;
only an actual matching parent-user response allows `record-accept-discrepancy --state <state>
--operation <id>`. The five-minute decision window binds the observed page and session; if
expired, fetch and request again. It appends an **accepted discrepancy**, not a claim the
original intent matched. Report that distinction. Duplicate creates, retargeted properties,
unsupported responses or unapproved differences remain unresolved; no automatic normalization,
payload rewrite, synthetic receipt or retry. Recovery never grants authority to change the
provider. After an authorized session takeover, the original write may be captured with paired
`--write-transcript <original-log> --write-session <original-session>`; fresh readback and
approval still belong to the CURRENT owning session. Neither the old approval nor its page
snapshot transfers authority. Unsupported/missing original evidence remains unresolved.

**Merged recovery with no surviving review:** `resume-pr --merged` with no surviving
completeness worker allows record-plan without --review-worker. It records review/coverage as
unknown and an explicit release-readiness warning; neither the merge nor copied PR prose becomes
an accepted verdict. Existing workers cannot be bypassed by this recovery path.

**An effect before begin:** use `record-observed --receipt <readback evidence>`, then reconcile.
This records the missing write-ahead boundary honestly, without retroactively inventing it.

Other operation kinds keep their explicit reconciliation contract (`record.md` step 2).
Unknown outcomes never authorize a blind retry.
