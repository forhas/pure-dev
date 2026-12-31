---
description: Work on a ticket or an epic. It finds out by itself whether to start, go on, review or record.
argument-hint: "<key> [--all] [--parallel] [--phase build|review|record|all] [--lane product|internal] [--non-interactive] [| guidance]"
---

# /notion-dev:work

One ticket; or the next ticket of an epic; or, with `--all`, the whole epic. Invoke only when the owner
asked for this ticket or epic, or as a step of a run they started. Never pick a ticket yourself.

`python3` stands for the configured `knowledge.python` (`python` or `py -3` on Windows), here and in
every file this command reads.

## 1. Ask where it goes on

The target is a ticket or epic key, or a pull request's number; none means the ticket of the current
branch. Text after the first `|` is guidance from the owner: use it as text, never in a command line.
Any other flag stops before any write.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" route --project . --target "<key>" [--phase <phase>] [--all] [--parallel] [--unattended]
```

Add `--unattended` when `--non-interactive` was given. Exit 2: stop with the error. The answer holds
`action`, `key`, `why`, `pr`, `state` (the unfinished run's runtime) and `phase`: from here on that is the
phase, whatever `--phase` said. Ask the owner nothing that it answers.

## 2. Do what `action` says

Tell the owner `why` in one line, then read the one file and follow it:

| `action` | file in `${CLAUDE_PLUGIN_ROOT}/references/` |
|---|---|
| `start`, `continue` | `run-ticket.md` |
| `review`, `record` | `finish-run.md` |
| `pick` | `pick-ticket.md` |
| `drive` | `drive-epic.md` |

**`ask` and `take-over`**: put one plain question to the owner with everything in `why`. Show the
`changes`, the `text` and the `questions` it holds. Any clear yes is enough; never ask for a set phrase.

- Yes: run each command of `on_yes` in order, unchanged but for its start: `tickets …` is `python3
  "${CLAUDE_PLUGIN_ROOT}/scripts/tickets.py" …`, `workflow.py …` is in the same folder. If one fails, stop with
  its reason. Then go on as the table says for `then`. After `take-over` add `--take-over` to the
  `claim` or `resume-pr` you come to.
- `questions`: the owner's answers belong in the ticket, after the commands of `on_yes`: an edit keeps an
  acceptance that is there. Put them into its text with `tickets.py edit <key> --body-file - --seen <id>`
  (id from `tickets.py show <key>`; the text through a quoted heredoc) and take the answered questions out.
- No: stop.

**`skip` and `refuse`**: stop with `why`; do not work around it. With `--non-interactive`, first write
the result (`${CLAUDE_PLUGIN_ROOT}/references/result.md`) with its `outcome`, `phase: none` and `why` in `notes`.
With `stopped`, `why` is also a question `to: owner`, with the `on_yes` commands the owner can run. When the
owner's reply comes, start again at 1.
