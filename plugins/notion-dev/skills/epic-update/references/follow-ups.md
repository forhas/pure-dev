# Follow-ups of a run

A FILED item becomes a ticket without a question to anybody. The script decides where it goes: it joins an
epic at once when it blocks that epic's goal, or when a label rule of the project (`convergence.destinations`)
names the epic. Every other one waits for the owner under "To decide", with the epic only proposed in its text.

**First look for one that is there.** `tickets list --all` once. An open ticket that already asks for the same:
leave the item out of `followups` and name that ticket in the report. Unsure: file it and name the other
ticket in `evidence`.

Then write one packet for each item into `followups` of `record-facts.json`, from the accepted finding and its
judgment:

```json
{"title":"Bound the retry","type":"improvement","goal":"<why>","scope":"<what is in, what is not>",
 "evidence":"<what was seen, and where>",
 "verified_facts":[{"fact":"<checked fact>","citation":"<file:line, command output or source>"}],
 "requirements":[{"text":"<what must be true>","facts":[1]}],
 "acceptance":["<what can be observed when it is done>"],
 "blocks_goal":{"value":"yes|no","reason":"<the Done when line that needs it, or why none does>"},
 "premises_to_verify":[],"hypothesis":[],"edge_cases":[],"open_questions":[],
 "labels":[],"surface":["src/retry/**"],"waits_for":["SHOP-12"],"lands_with":"SHOP-21"}
```

- `type`: `feature`, `bug`, `improvement`, `research` or `internal`. Everything from `premises_to_verify` on is optional.
- Every requirement cites its facts by number. What nobody checked goes under `premises_to_verify`, an idea for
  the fix under `hypothesis`, what only the owner can answer under `open_questions`.
- `labels` come from the judgment. `meta` is work on tooling, CI, knowledge or the plugin: it never joins the
  epic it was found in.
- `surface`: the files it touches, as globs. `waits_for`: tickets that must be merged first. `lands_with`: a ticket
  it should be folded into.

`record-plan` renders the packets and refuses one with a gap, before anything is written. A missing or
unknown filing history is not an empty list: rebuild it from the review's judgments, or report it.
