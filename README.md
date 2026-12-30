# pure-dev

A [Claude Code plugin marketplace](https://docs.claude.com/en/docs/claude-code/plugin-marketplaces) hosting opinionated, end-to-end development flows.

## Plugins

| Plugin | What it does |
|---|---|
| [`cs`](plugins/cs/) | A window that sorts your work in Claude Code, project by project: what is your move, what waits for whom, which session to continue in and which ones can close. |
| [`notion-dev`](plugins/notion-dev/) | Development from Notion tickets: `create-task` → `ticket` (or `run-epic` for a whole epic) → review → merge → recording on the epic. It gives `cs` the project's tickets, runs and mail, and `/notion-dev:status` for catching up. |

How they fit: `cs` tracks every session, ticket work or not, in every project. notion-dev runs
the ticket and epic work in its repos and tells `cs` the facts: tickets, epics, unfinished runs, pull
requests, and what came in by mail or Slack. The `cs` window sorts them together with your sessions,
and starts notion-dev's commands when you ask: build a ticket, apply fixes, or **Talk it through**
(`/notion-dev:status`). Neither plugin needs the other.

Each plugin's README covers its prerequisites, configuration, and usage in detail.

## Install

Inside Claude Code:

```
/plugin marketplace add forhas/pure-dev
/plugin install notion-dev@pure-dev
/plugin install cs@pure-dev
```

Run `/reload-plugins` (or restart Claude Code), then `/cs:setup` once per machine and
`/notion-dev:init` in each repo.

Or from a local clone:

```
/plugin marketplace add /absolute/path/to/pure-dev
```

Upgrading notion-dev from 3.x: see its
[Upgrading from 3.x](plugins/notion-dev/README.md#upgrading-from-3x).

## notion-dev release tags

After a version-bumping push to `main`, the existing verification workflow publishes
an annotated `notion-dev-v<version>` tag only after Ubuntu, Windows Git Bash and
Python 3.8 checks pass. The tag identifies the exact tested push SHA, not a later
`main` tip. PR runs never publish tags; only the tagging job has write permission.

Rerunning a successful release is safe: an existing tag at the same commit is a
no-op; a conflicting tag fails and is never moved. A push with no notion-dev changes
does not create a tag. `cs` is not tagged; its version is the manifest's. Changed plugin files require a version bump; versions must
increase. A batched push tags its final verified version, not intermediate commits.
The helper requires available history and a normal ancestor-to-descendant push;
missing history or a force-push boundary fails closed. Retry a failed tagging job
using the original Actions run after correcting permissions/connectivity.

Clients should use a full commit SHA to fetch code and a separate `PLUGIN_VERSION`
label. Tags provide discoverability; they do not replace immutable SHA pins.
Verify the fetched plugin manifest matches the expected version. No GitHub Release
objects or automatic client upgrades are created by this workflow.

The missing historical versions are not automatically backfilled. This automation
starts with 0.45.2; 0.45.1 was restored at `0c06798` after its
[merged-commit CI passed](https://github.com/forhas/pure-dev/actions/runs/36586450346).

Workflow gating follows GitHub's [job dependencies and permissions](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax).

## Repository layout

```
.claude-plugin/marketplace.json   # marketplace manifest
.claude/skills/                   # repo-local maintainer skills (not shipped)
plugins/
  cs/                             # plugin: session tracker, review and window
  notion-dev/                     # plugin: commands + skills + config schema + facts for cs
```

## License

MIT, both plugins — see `plugins/notion-dev/LICENSE`.
