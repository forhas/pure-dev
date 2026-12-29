# Slack full read for /notion-dev:status (4.1.0)

## Why
`slack_source.py read` cuts messages to 120 characters and `status.md` allows no other read, so the
report guesses at decisions and open questions. It also misses new replies in older threads, shows
no thread structure or link, and leaves mentions as ids.

## Design
- `read --full`, appended by `/notion-dev:status` to Slack sources. No config change. Without the
  flag the output is unchanged (the project card).
- One block per thread or lone message, ordered by latest activity, with a link built from
  `auth.test`'s workspace url. Text keeps its lines, always indented; mentions and links readable.
- Old threads: history from `--lookback-days` (30) before `--since`; a parent whose `latest_reply`
  is in the period has its replies read. The parent shows as context.
- Bounds: 4,000 characters a message, 25,000 in total (Claude Code cuts Bash output near 30,000).
  Cuts and omissions are stated; `--` lines say what is not covered.
- Deadline 60 s with `--full` (12 s without). The period is read before old threads; a timeout
  prints what was read and says so.

## Approaches
- A, look-back over history (chosen): no new scope, direct read of the configured channels; misses
  threads older than the look-back, and says so.
- B, `search.messages`: any age, but needs `search:read`, an app reinstall, and Slack's search index.
- C, remembered threads: needs a state file, which `status` does not keep.
