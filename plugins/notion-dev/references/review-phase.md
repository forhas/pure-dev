# Review phase and escalation

`finalize --phase review` reads this file; a build session resumed with a reviewer's question
is pointed at its Escalation section. `python3` stands for `knowledge.python`, as everywhere.

## Review phase

`finalize <pr> --phase review` runs finalize steps 1–4 and review-and-merge to a confirmed
merge, then ends the phase; it never records. A PR already MERGED ends at once with the same
result. Judge findings against `context.md`: a finding that disputes a listed decision is a
question for the build session, not a silent re-decision. Stop with `outcome: stopped` and
`questions: [{"to": "build", "text": ...}]`; the coordinator resumes the build session by id
for that question only.

## Escalation

The build session, resumed with a reviewer's question, answers that question and nothing
else: no code, PR, Notion or runtime change, and its marker stays stopped. It writes its
result again (`phase-done`, its `phase` as before) with the answer, at most 500 characters, as
`notes`, and stops. The review session, resumed with that answer, continues the review where
it stopped: it drops the finding the answer settles, or keeps it, with the answer as context,
when the answer does not hold up. At most 2 escalations per ticket; past that the coordinator
takes the dispute to the owner.
