# The stop guard of `--non-interactive`

`--non-interactive` means two things, not one: the run never **asks** you anything, and it never
**hands back**. It goes on to its final report, or to a stop that the command names.

**The second half is enforced by a `Stop` hook this plugin ships** (`hooks/stop-guard.sh`), because
instructions alone did not hold. While the project has a live marker of such a run **that belongs to the
stopping session**, the hook refuses the stop and says where to go on.
Ownership comes from a second hook: a `SessionStart` hook
(`hooks/session-env.sh`) publishes the session id, the run writes it into its marker, and the guard compares the two. Without that
half every marker records an empty owner and the guard skips all of them.

It cannot trap a session:

- It refuses at most **3 blocks per marker per session**. A run has two markers, one after the other,
  so that is up to six in one run.
- It ignores a marker more than **2 hours** stale. A run writes its marker between steps, never inside one, so the
  limit has to be longer than the longest step.
- It blocks **only the session that
  owns the run** — a second parallel ticket, or a session where you type, is never refused.
- When anything is unexpected, it lets the session stop.

**The whole of a ticket run carries a marker, intake included.** The two files, in `.claude/notion-dev/runs/`:

| Marker | When |
|---|---|
| `runs/preflight-<session>-<invocation>.json` | From the first step until the ticket is claimed; then the claim retires it |
| `runs/<KEY>-<id>.json` | From the claim to the end |

The `<invocation>` part is there for a second run in the same session: it starts to count its refusals from zero.
A run that has to stop before the claim writes `state: stopped` into the first marker, which is what lets it stop.
