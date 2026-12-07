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

`resolved` is valid once recording and closeout are done and `workflow.py complete` is the only
step left: the result is written just before `complete`. A stopped turn writes `stopped` or
`failed` with its cause in `notes`; `blocked` holds only external causes (an `outcome: blocked`
turn, the closeout's `blocked:` items), so an internal cause (a round cap, a budget, a failed
step) is never a `blocked` entry. A phase session (`--phase build`
or `review`) writes `phase-done` with the `phase` it finished (an internal build finishes
`review`); the record phase ends `resolved` (`references/phases.md`).

`facts` holds only facts handed off for confirmation (a NEW-INFO entry with `route: handed off`),
never an already-applied one (`routed — applied`). `epic` is the single epic the fact concerns, or
`unknown`; a fact for several epics is one entry per epic. Without a handed-off fact `facts` is `[]`.

Every `tracked:` item of the closeout is a `followups` entry (`key` is its ticket key, or its URL when
it has none), so `followups` is never shorter than `closeout.tracked`.

`new-info` writes `resolved` when every epic of every fact was updated or skipped with a reason and no bundle-only save failed,
else `stopped`. `next-task` copies every field of the ticket run's result except `command`
(`pr`, `merge_sha`, `followups`, `questions`, `approvals_needed` included) and writes
`none-selected` or `epic-complete` when it picked nothing.
