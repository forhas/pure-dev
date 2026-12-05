# The JSON result

Every run that a coordinator may read ends by writing one JSON result with
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/workflow.py" result-write --project "$REPO_ROOT" --from -`
(the object on stdin; `python3` stands for the `knowledge.python` config key). The script
validates, writes atomically to the primary checkout's `.claude/notion-dev/results/<session>.json`
(session from `NOTION_DEV_SESSION_ID`, or `--session`), and refuses an invalid object with the
problem list: fix the object and write again. Never hand-write the file, and never save a
markdown report: `/notion-dev:run-epic` reads this file with `coordinator.py result-view` and nothing else.

Schema 1: every key below is required and no other key is allowed.

| key | value |
|---|---|
| `schema` | `1` |
| `session` | the host session id (`NOTION_DEV_SESSION_ID`) |
| `command` | `ticket`, `finalize`, `next-task`, `new-info` or `run-epic` |
| `phase` | `build`, `review`, `record`, `all` or `none` |
| `lane` | `product`, `internal`, `exploration`, `runbook` or `null` |
| `ticket` | the ticket key, or `null` |
| `outcome` | `resolved`, `phase-done`, `stopped`, `blocked`, `failed`, `none-selected` or `epic-complete` |
| `pr`, `merge_sha` | the PR number and merge commit, or `null` |
| `ci` | `green`, `red`, `pending` or `none` |
| `followups` | `[{key, title, blocks_goal}]`, `blocks_goal` a boolean |
| `facts` | `[{text, epic, evidence}]` |
| `questions` | `[{to, text}]`, `to` is `owner` or `build` |
| `approvals_needed` | `[{phrase, reason}]` |
| `blocked` | `[{cause}]`, each an external cause |
| `closeout` | `{found, resolved, tracked, blocked}` from `notion-dev:session-closeout`, counts; `found` equals the other three summed and `blocked` equals the length of `blocked` |
| `notes` | at most 500 characters |

`resolved` is valid only after `workflow.py complete`. A stopped turn writes `stopped` (or
`blocked` / `failed`) with its cause in `blocked` or `notes`. `new-info` writes `resolved` when
every epic of every fact was updated or skipped with a reason, else `stopped`; each fact it routed
or handed off goes in `facts`. `next-task` copies the ticket run's fields and writes `none-selected`
or `epic-complete` when it picked nothing.
