# Slack as a source

`scripts/slack_source.py` reads channels and DMs with a Slack **user** token (not a bot
token), standard library only. Each message is one line:
`<time> · <#channel or @person> · <author> · <first 120 characters>`, newest first, thread replies
included.

1. Create a Slack app in the workspace and add these **User Token Scopes**: `channels:history`,
   `groups:history`, `im:history`, `mpim:history`, `channels:read`, `groups:read`, `im:read`,
   `users:read`. Install it to the workspace and copy the user token (`xoxp-…`).
2. Store the token **from a terminal, never in a Claude Code chat**, so it never lands in a
   transcript. You do not have to build the command: `/notion-dev:setup` prints it with both paths
   filled in, and so does the card's warning while no token is set. Its shape:

   ```bash
   <python> <plugin>/scripts/slack_source.py set-token --team T0123
   ```

   It asks for the token without showing it, checks it with Slack, and saves it to
   `~/.claude/notion-dev/slack-T0123.token` (owner-only where the system allows), never in the repo
   or the config. Git Bash on Windows would show what you type, so there `set-token` refuses and
   prints this form instead. Run it, paste the token (nothing shows), press Enter:

   ```bash
   read -rs T && printf '%s\n' "$T" | <python> <plugin>/scripts/slack_source.py set-token --team T0123; unset T
   ```

3. Turn names into ids for the config. `/notion-dev:setup` does this for you:

   ```bash
   <python> <plugin>/scripts/slack_source.py resolve --team T0123 "#general" "@dana"
   ```

`/notion-dev:status` adds `--full` to the same command, so your config does not change. It then
prints whole message texts (not attachments or files), one block per thread with a link to it, names instead of mention ids, and new
replies in threads that started up to 30 days before the period (add `--lookback-days <n>` to the
`read` command to change that). A message is cut at 4,000 characters and the whole output at 25,000,
oldest activity first; lines starting `-- ` say what was left out or not covered. The card does not
look for replies in older threads, so its count misses them.

A missing or rejected token makes the read fail with one line naming the fix; the card shows it as
a warning until the token is set. A `--dm` person you have never messaged passes `resolve` but
fails the read, since there is no DM to read yet.
