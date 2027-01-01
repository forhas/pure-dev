---
name: issue-log
description: Use whenever a notion-dev command or skill hits anything unexpected at runtime — GitHub not reachable, a command that failed by itself, a value that had to be guessed at, a retry, a fallback taken, an abort, a failed precondition, or any warning shown to the user. Records a deduplicated, redacted entry in the repo's notion-dev issue log so the plugin author can diagnose it. Also the authority on which conditions are routine and must never be logged.
---

# issue-log — durable record of runtime deviations

The notion-dev plugin has no runtime. There is no `finally`, no exception handler, no process supervising a run. An entry exists in this log because an instruction told an agent to write one and the agent complied.

That shapes what this log is good at. It captures quiet degradations well — they happen mid-flow, while the agent is already following instructions. It captures hard failures unreliably: a killed process, an exhausted context, or a user interrupt leaves nothing running to record its own death. **A short log is not evidence of a healthy run.**

The log is written for the **plugin author**, not the client. It is pure diagnostics. It never advises the client how to fix anything and never classifies whether an entry is the client's setup or the plugin's bug — the author does that.

## When to write an entry

Two layers, both mandatory.

**Layer 1 — the standing rule.** Anything unexpected at runtime, including conditions nobody enumerated in advance: a command that failed by itself, a reply of an unexpected shape, a value guessed at, a retry, a fallback taken, an abort, a failed precondition, a warning shown to the user. Invent a signature under the grammar below.

**Layer 2 — enumerated sites.** The known degradation points carry explicit signature names,
listed in `references/signatures.md`. Cite the registered name so common cases group instead of
fragmenting into free-form prose. **Read `references/signatures.md` before writing the first entry
of this run** — not on invoking this skill. It is a lookup catalogue consulted only when something
is actually being recorded, and a run with no degradations never needs it.

Write **at the moment of the deviation**, never batched to the end of a run. A run that dies loses batched entries, and those are the runs whose record matters most.

## What is never logged

This list is as load-bearing as the standing rule. Logging a routine absence or answer buries the real
entries under normal operation.

| Condition | Why it is routine |
|---|---|
| `tickets` or `workflow.py` refuses with a reason (exit 1) | A rule did its job: a ticket that is not accepted, waits for another or changed meanwhile, a claim on another machine. The refusal is the outcome of the run. |
| A ticket is in no epic, an epic has no brief yet, a list is empty | Most tickets have no epic, and a first brief is made when it is needed. |
| `work <epic>` passes over a ticket, or selects none | It says why, and the result carries it. |
| An open `external:` line under "Done when", or a goal that is `undefined` | The owner's decision. Neither holds an epic open by mistake, and the report names them. |
| A user declining a gate, choosing Revise, or aborting at a confirmation prompt | A user's decision, not a plugin deviation. An abort is still recorded where stops belong: the run marker gets `workflow.py marker … --status stopped --cause <cause>` and the final report names it. Anything that *went wrong* around the decision (a failed write, a guessed value) is still logged under its own signature. |
| Any failure of this skill itself | See "Best-effort" below. Never recurse. |

**One asymmetry to get right.** A refusal is routine; a command that *broke* is not. Exit 2 of `tickets` (GitHub is
not available) and exit 3 (the command itself failed) are logged, as `unavailable:github` and `error:tickets`. So
is a refusal that contradicts what the ticket shows: that is the plugin being wrong, not the rule working.

## Entry fields

The script below writes the file, its header and the entry layout; you supply the judgment —
signature, `Kind`, `Where`, and the three descriptive fields plus `Context`.

**`Kind` is not the signature's class.** They are two different closed vocabularies, and conflating them is the mistake this warning exists to stop: `Kind` is one of exactly `failed` / `degraded` / `unexpected` and answers *did the run continue?*, while the class is the part of the signature before the colon and answers *what kind of condition is this?* Writing `--kind unavailable` on an `unavailable:github` entry restates the signature and throws away the only thing the field carries. Measured in a client: four live entries, and every one of the four had copied its own class into `Kind`.

| `Kind` | Meaning |
|---|---|
| `failed` | The run aborted here. |
| `degraded` | The run continued but did less than it should have. |
| `unexpected` | Catch-all: something was wrong and you cannot confidently say which of the above applies. |

## Signature grammar

`<class>:<subject>` — no spaces. `<class>` is always kebab-case, from this closed list:

| Class | Use |
|---|---|
| `unavailable` | A service could not be reached at all, or refused everybody (rate limit, not signed in). |
| `error` | A command of the plugin, or a service that answered, failed by itself. |
| `abort` | A guardrail or precondition stopped the run although nothing was wrong with the ticket. |
| `retry-exhausted` | An operation was retried per its own contract and still failed. |
| `fallback` | A secondary path ran because the primary was unavailable. |
| `partial` | An operation completed some of its work and not the rest. |
| `missing-dependency` | A tool the plugin needs is absent or too old. |
| `lock-stale`, `lock-timeout` | The lock on the primary checkout was broken, or not obtained. |
| `card` | The project card could not show something. Written by `scripts/card.py` itself. |
| `unexpected` | Nothing above fits. |

`<subject>` is a short kebab-case name for the thing that failed (`github`, `epic-update`, `verify`). A name that comes
from somewhere else — a config key, a tool — is kept **exactly as its source spells it** (`retrieveBudget`, never
`retrieve-budget`). Signature identity is what dedup keys on: two spellings give two headings for one condition,
and the count that keeps this file bounded splits between them. The subject never carries anything read from a
ticket, and never an error's raw text.

Enumerated signatures live in `references/signatures.md`. **Cite a registered name whenever one applies; never coin a variant of one that already exists.** Layer 1 invents new signatures under this same grammar, reusing an existing class wherever one fits and falling back to `unexpected:<subject>`. Constraining the catch-all to the grammar is what keeps it groupable — free-form entries make the log unsearchable, which defeats its purpose.

## Redaction

Redaction is structural: a per-field whitelist, not a cleanup pass. Writing a compliant entry and writing a redacted entry are the same act.

| Field | May contain |
|---|---|
| signature | A class from the list above and a fixed subject or a config key. |
| `Kind` | One of the three values above. |
| `Occurrences` | An integer. |
| `First seen` / `Last seen` | A UTC timestamp and the plugin version. |
| `Where` | Command name, phase name, skill name, step number. Optionally a ticket key such as `SHOP-67`. |
| `Expected` | The plugin's expectation, stated in terms of the plugin's config, commands and files. |
| `Observed` | The shape of what was there — present, absent, an exit code, or an error's **class and message shape**, with every id, URL, path, and quoted value stripped out (see below). |
| `Effect` | What the plugin did, skipped, or aborted. |
| `Context` | `key=value` pairs joined by ` · `, drawn only from the closed list below. |

**`Context` permitted keys:** `op` (the `tickets` command), `exit`, `stage`, `phase`, `lane`, `reviewer`, `delivers`.
Values are the plugin's own words for these (`op=move · exit=2 · stage=in-progress`).

**`Observed` for an error.** An error's raw text routinely embeds an address, a repository name or a path. Every
other field in this table stays a closed vocabulary; this is the one with external input. Reduce it to its class
and message *shape*, keeping only the error type and the surrounding words:

- **Wanted** — `HTTP 502: the server answered with an error page`
- **Forbidden** — `HTTP 502 at <api-url> for <owner>/<repository>` (a live error spells both out in full)

If nothing is left after stripping, use the error's class name alone. Two failures of one thing that need
different repairs get two signatures (see "Write procedure"): `error:tickets-json` beside `error:tickets`.

### Forbidden, without exception

Ticket titles. Ticket bodies. Any part of a ticket's content. PR titles, descriptions, or contents. Diffs or code. User ids and logins. Email addresses. Personal names. Full ids of any service's records. Absolute filesystem paths. URLs of any kind.

**The title of an epic and the name of a release count as ticket content.**

`Observed` and `Effect` are the leak risk, because they are prose. **They describe plugin behavior, never ticket content.**

The rationale, so a future editor does not relax this: clients forward this file to the plugin author, possibly without reading it. Plugin bugs live in the plugin's logic, not the client's data, so identifiers are sufficient to diagnose.

## Write procedure

Signature is the identity. Write the evidence as JSON to a file outside the working tree
(`$(mktemp)`), then make the one call (`python3` stands for `knowledge.python`):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_log.py" record --project "$REPO_ROOT" --signature '<class>:<subject>' --kind <failed|degraded|unexpected> --where '<command → step>' --evidence-file <file>
```

The evidence file is `{"expected": …, "observed": …, "effect": …, "context": {"<permitted key>": "<value>"}}`,
each value one line; omit `context` when no permitted pair applies. The script owns the rest: the
file is the **primary checkout's** `.claude/notion-dev/notion-dev-issues.md` from any worktree,
created with its header and a self-ignoring `.gitignore`; timestamps and the version come from the
clock and the plugin manifest; a repeat of a signature changes only `Last seen` and `Occurrences`
of its last `## <signature>` section and never adds another. Exit 2 is a refusal naming what it
refused — a forbidden pattern (email, URL, absolute path, UUID, an id of 32 hex digits, a Slack id), a multi-line
field, a key outside the vocabularies. Reduce the value to its shape and call again.

**On a repeat, the descriptive fields keep their first-seen values.** If `Observed` would differ materially from what is recorded, that is a different condition and belongs under a different signature. **Give it a different signature, not a second section under the same one** — extend the **subject** with a short kebab-case discriminator drawn from the `Observed` difference itself, so the two conditions have distinct identities: `unavailable:github-signed-out` beside `unavailable:github-rate-limit`. It is in-grammar by construction. Never a bracketed or space-bearing suffix — the script refuses it, and a reader splitting the file into sections would fold it into the entry above. The discriminator is subject to every redaction rule the signature is, since it lands in a `##` heading.

**A recurrence worth more than a count** — a second consumer of the same defect, a wider exposure window, a prediction the later run confirmed — goes in `--note-file` on the same call, as a bolded lead-in or a `###` subsection. The script places it inside that signature's own section, still counts the occurrence, and refuses a note line that opens a depth-one or depth-two heading.

`Occurrences` counts **write events**, not underlying incidents. Most enumerated sites are specified as "log one warning per run", so for those it counts runs. The registry marks each site's frequency. Entries are never reordered and never removed; dedup is what bounds the file.

## Best-effort

- A failure to create, read, or write this log — any non-zero exit other than a refusal you can fix — **never fails the run**.
- A failure of this log is **never itself logged**. No recursion. This skill never invokes itself.
- Concurrent runs in parallel worktrees can lose an occurrence increment. This is accepted: the log is diagnostics, not accounting.
