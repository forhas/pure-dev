# Sources for the card

Read by `/notion-dev:setup` when the owner chose email or Slack. `<main>` and `python3` are as there.

A source is a read-only command the project card and `/notion-dev:status` run. The owner chose **Email**, **Slack** or both. An existing entry is kept unless the owner drops it.

- **Email** — the owner supplies the command: one line per item, newest first, no output when nothing is new, exit 0, unsent drafts left out; `{since}` is replaced by a `YYYY-MM-DD` date. Ask also for a `review` command, which the `cs` window needs to tell sent mail from drafts: one block per message, `== <id> · <sent|received|draft> · <time> · <people> · <subject>`, an optional `link: https://…` line, then the text with every line indented. Offer to write both into the owner's script. Without it the review says that it cannot tell drafts apart.
- **Slack** — ask for the team id (`T…`) and the channels and DMs by name, then:
  ```bash
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/slack_source.py" resolve --team <team> "#channel" "@person"
  ```
  No token yet → the error names the `set-token` command. Print it for the owner to run in their own terminal (the token never goes into chat), with the Slack app's user token scopes: `channels:history`, `groups:history`, `im:history`, `mpim:history`, `channels:read`, `groups:read`, `im:read`, `users:read`. Resolve again when they say done; otherwise continue without the Slack source. Write the ids into `read`, keeping `{python}`, `{plugin}` and `{since}` literal:
  ```
  {python} "{plugin}/slack_source.py" read --since {since} --team <team> --channel <id> --dm <user id>
  ```
  and the same command with `--blocks` into `review`. On a re-run, add that `review` to an existing Slack source that has none.

Append `{"name", "rank", "authoritativeFor", "read", "review"}` to the config's `sources[]` (`rank` ≥ 1; the higher wins when two disagree). Then smoke-test it: run its `read` from `<main>`, with `{since}` = today (`date +%Y-%m-%d`), `{python}` = `knowledge.python` and `{plugin}` = `${CLAUDE_PLUGIN_ROOT}/scripts`, and show the first line or the error. Run its `review` the same way and check that every block has a state and that an unsent draft, if the owner has one, reads `draft`. No output means nothing new. An error keeps the entry, shown to the owner (a `--dm` person with no DM channel yet passes `resolve` and fails here).

Then publish the card again:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/card.py" publish --root <main>
```
