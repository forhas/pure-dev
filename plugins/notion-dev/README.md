# notion-dev

A Claude Code plugin that builds software from tickets. A ticket is an issue in your project's GitHub
repository. A session takes one, builds it in its own worktree, opens a pull request, has it reviewed by
someone else, merges it, and writes down what was learned.

It is made for one owner who works on several projects and comes back to each after days. Nothing has to be
kept up to date by hand: the tickets are on GitHub, the knowledge is in the repository, and the rest is
worked out when you look.

## Every day

| You want to | Run |
|---|---|
| write down work | `/notion-dev:new <what you want>` |
| do it, or go on with it | `/notion-dev:work <key>` |
| tell it that something changed | `/notion-dev:new-info "<fact>"` |
| set up a project, or change its settings | `/notion-dev:setup` |

Coming back to a project: `cs ui` → its **Board**, or `/notion-dev:status` in a session.

[`cs`](../cs/), the other plugin of this marketplace, is the window: the Board with your tickets, and your
sessions, mail and pull requests next to them. notion-dev works without it, but install both.

**Used it before 5.0.0?** These commands have new names:

| Before | Now |
|---|---|
| `/notion-dev:create-task` | `/notion-dev:new` |
| `/notion-dev:ticket`, `/notion-dev:next-task`, `/notion-dev:finalize` | `/notion-dev:work` |
| `/notion-dev:run-epic` | `/notion-dev:work <epic> --all` |
| `/notion-dev:init` | `/notion-dev:setup` |

Tickets were in Notion then. See [Moving from Notion](#moving-from-notion), or
[Staying on Notion](#staying-on-notion).

## What to do when

| Situation | What you do |
|---|---|
| Coming back to a project | `cs ui`, pick the project, read the **Board** and your moves. Next step unclear: **Talk it through**. |
| Build a ticket | **Start** on the Board, or `/notion-dev:work SHOP-20` in a new session. |
| Go on with a stopped ticket | The same command. It finds out by itself whether to build, review or record. |
| Work through an epic | `/notion-dev:work SHOP-4` for its next ticket, `/notion-dev:work SHOP-4 --all` for all of them. |
| Work without a ticket | Just start a session. `cs` follows it under **Other work**. |
| A customer got the release | **Mark delivered…** on the Board, or `tickets deliver SHOP-20 --release v1.4`. |
| A reminder or a promise | `cs add "send Dana the report" --due 2027-01-08`, from the project's folder. |
| Something changed (a mail, a decision) | Answer `yes` when Claude offers the fact, or run `/notion-dev:new-info "…"`. |

**What a run does.** It claims the ticket, works in a worktree beside your checkout, runs your checks, opens a
pull request, waits for the review, merges, closes the ticket and records. With `--all` every ticket gets its
own background sessions and each outcome is checked before the next one starts; watch one with
`claude attach <id>`. `--parallel` also runs tickets together that share no files. You can close the terminal: the
same command goes on later.

**What it asks.** `work <key>`, typed by you, asks once before it starts a ticket that is blocked, on hold or not
accepted, and it asks the open questions of a ticket that needs detail. An epic run passes such tickets over and
says why.

**When you learn a fact.** A deployment, a decision, a reply: Claude offers to record it at a stopping point, all
facts in one offer, and you answer `yes`. It goes to every epic brief it affects and to the project's knowledge.
A fact that Claude worked out is checked first; one that cannot be checked says `unverifiable`, and your yes
decides it. `/notion-dev:new-info` does the same when you type it, and shows each change first.

## Starting a project

1. Look at the [prerequisites](#prerequisites), then [install](#install) both plugins and run `/cs:setup` once
   per machine.
2. In the project, run `/notion-dev:setup`. It looks first, asks on one screen (the key for ticket numbers, what
   checks a change, whether merged work still has to be delivered, who reviews, and what else to follow) and writes
   `.claude/notion-dev.config.json`. Run it again to change something.
3. Write a ticket and build it:

   ```
   /notion-dev:new Limit how often /api/messages can be called
   /notion-dev:work SHOP-1
   ```

## Which command when

| Command | Use it when |
|---|---|
| `/notion-dev:new <what you want>` | You have an idea, a pasted mail or a file (`--file <path>`). It looks for a duplicate, drafts a ticket, or an epic with tickets, and makes it after one yes. `new <key> …` changes a ticket. |
| `/notion-dev:work <key>` | You want a ticket done, or the next ticket of an epic. Without a key it takes the ticket of the current branch; a pull request's number works too. `\| text` at the end is guidance for the run. With an epic, `--all` does the whole epic, one ticket after the other; `--parallel` runs unrelated tickets together. |
| `/notion-dev:new-info "<fact>"` | Something changed. `--epic <key>` limits it to an epic, `--pr` lands it through a pull request, `--spec-drift` is for a [spec](#review-against-an-external-spec-specsources) that moved. |
| `/notion-dev:setup` | A new project, or other settings. `--from-notion` moves the tickets. |
| `/notion-dev:status [<since>]` | You want to talk the project through: what is in flight, to decide, blocked, due, done, and the three next steps. **Talk it through** in `cs` runs it. |
| `/notion-dev:knowledge capture\|migrate\|curate` | The knowledge bundle needs a repair. Reading and writing it is automatic. |
| `/notion-dev:align <file>` | Never typed by hand: the `cs` window opens it for fixes of stopped runs and of knowledge. |

`work` also takes `--non-interactive` ([runs to the end without asking](#--non-interactive-and-the-stop-guard)),
`--phase build|review|record|all` and `--lane product|internal`.

---

**Reference.** The rest is for looking things up.

## Tickets

A ticket is a GitHub issue whose title starts with its number: `[SHOP-20] Warn when stock is low`. The number never
changes and has nothing to do with the issue's own number. Labels hold the type (`feature`, `bug`, `improvement`,
`research`, `internal`); an epic is an issue with the label `epic`, and its tickets are sub-issues.

**The stage** is worked out from the issue. Nobody sets it in two places.

| Stage | Means |
|---|---|
| To decide | You have not agreed to it yet, or its text changed since you did |
| Needs detail | It has open questions |
| Can start | Nothing is in the way |
| Blocked | It waits for another open ticket |
| On hold | You stopped it, with a reason |
| In progress | A session works on it, here or on another machine |
| Merged, not delivered | The code is in, the customer does not have it yet. Only in projects that deliver |
| Delivered | It was in a release, which the issue's milestone names |
| Done | The code is in, in a project that does not deliver |
| Dropped | It will not be done |

**You accept tickets, nobody else.** A ticket you make yourself is accepted. One that somebody else wrote, or that
a run filed as not needed for the goal, waits under To decide. Accepting stores a fingerprint of title and text. When
the text changes later in another way than through these commands, the ticket is back under To decide and no session
starts it by itself. This protects against surprises, not against a teammate with write access who forges it.

**Only one session has a ticket.** Starting it makes a claim on GitHub, so two machines cannot take the same one.
`work` on the second says where it runs and since when, and can take it over after your yes.

### Epics and "Done when"

An epic's issue holds the plan: its goal, when it is done, and its tickets in order.

```markdown
## Goal

Customers can pay with a gift card.

Done when:
- [SHOP-20] resolved
- [SHOP-21] verdict recorded
- external: the bank approves the new account — open
```

- `resolved`: the ticket was merged or done. `verdict recorded`: the same, for a research ticket.
- `external:` is a condition outside the tickets. You change `open` to `met`. It never holds an epic open.
- A run closes the epic when all its ticket lines are met and no other ticket in it is open. A dropped ticket does not meet its line: change the
  line, or close the epic yourself.
- Without a list only you can close it: `tickets close-epic SHOP-4`. Tickets that are still open need a word
  from you: `--open-tickets keep` takes them out of the epic, `drop` drops them.

**What a run leaves over.** A review finds more than the ticket asked for. The default is to absorb it: do it now, in the same
pull request. Only separate work becomes a ticket of its own, in the epic when the goal needs it, else
under To decide. The rest is dropped with a reason. The acceptance criteria are checked against the code by an
independent reviewer before the merge (the completeness gate), and ticked only when they hold.

### Delivery

`/notion-dev:setup` asks whether merged work still has to be delivered. If so, a merged ticket waits as "Merged, not
delivered" until you say which release had it:

```
tickets deliver SHOP-20 SHOP-21 --release v1.4 --note "Dana confirmed it"
```

It marks all of them or, when one is not merged, none. Promises in an epic's brief that are still open are listed as a
warning. Whether something was released is read from the ticket.

### The `tickets` command

It is on the PATH of every Claude Code session with this plugin, and works from any worktree of the project.
Claude uses it too, and so can your project's own skills.

```
tickets list [--stage <stage>] [--epic <key>] [--not-delivered] [--all]
tickets show <key>
tickets next <epic>
tickets create --title … --type … [--epic <key>] [--waits-for <key>…] [--to-decide] [--once <id>] --body-file -
tickets make [--plan <file|->|--finish <id>|--drop <id>]
tickets edit <key> [--title …] [--type …] [--epic <key>|none] [--body-file -] [--seen <id>]
tickets accept <key> [--epic <key>] [--seen <id>]
tickets move <key> to-decide|ready|in-progress|merged|dropped [--reason …] [--seen <id>]
tickets close-epic <key> [--open-tickets keep|drop]
tickets hold <key> --reason …
tickets resume <key>
tickets block <key> --by <key>…
tickets unblock <key> --by <key>…
tickets order <key> --before <key>|--after <key>|--pin|--unpin
tickets note <key> --text …|--text-file -
tickets deliver <key>… --release <version> [--note …]
```

- A change is made, read back and printed; that takes 4 to 9 seconds. Asking for what is already so is a success, so
  repeating is safe.
- `--json` on any command prints everything, also when it fails.
- Exit 0: done. 1: refused, with the reason. 2: GitHub is not available. 3: the command itself failed.
- Text goes in on stdin (`-`) or from a file, never inside the command line.

A release skill of your project, for example, can list and then mark what a release contains:

```bash
tickets list --not-delivered
tickets deliver SHOP-20 SHOP-21 --release v1.4
```

**For programs** there is `tickets rpc`: one JSON request on stdin, one JSON reply on stdout, always exit 0. Any text is
safe in it, on both platforms.

```bash
printf '%s' '{"version": 1, "op": "note", "args": {"key": "SHOP-20", "text": "The test shop has it"}}' | tickets rpc
```

The reply has `ok`, `message` and the ticket as it is now. The operations are `list`, `show`, `create`, `edit`, `accept`,
`move`, `close_epic`, `hold`, `resume`, `block`, `unblock`, `order`, `note` and `deliver`.

**In a normal terminal** (WSL or Git Bash) the command needs a small launcher, once. In a session, ask for:

```
tickets install-launcher --dir ~/.local/bin
```

It finds the newest installed version by itself, so a plugin update does not break it.

**The saved list.** Every `tickets` command stores what it read in `.claude/notion-dev/tickets.json` in the main checkout
(ignored by git). The project card and, without a connection, the Board show that list and how old it is.

### Who can see the tickets

Everybody who can read the repository. **In a public repository that is everybody on the internet**: titles, texts, comments and
releases. `/notion-dev:setup` names who it is, and writes nothing for a public repository without a clear yes. The
settings may name another repository for the tickets (`tickets.repo`), for example a private one.

Write no passwords, keys or customer data into a ticket.

### What goes to Claude

- A session that works on a ticket reads the ticket, the epic's brief and the knowledge that belongs to it.
- A **review in the `cs` window** sends the project's facts to Claude under your account: titles and stages of the
  tickets, **the first 1,000 characters of each open, accepted ticket**, the epics with their open threads, unfinished runs, pull requests, and
  the last 30 days of each [source](#sources). The [`cs` README](../cs/README.md#data-and-privacy) says what else.
- The review on GitHub is done by Codex or Copilot, whichever you chose. They read the pull request.

## Moving from Notion

```
/notion-dev:setup --from-notion
```

About ten minutes, most of it waiting. You need a Notion key that can only read; you type it into your own terminal, never
into the chat. Then you see a preview of every ticket and everything that could be lost, and nothing is written before
your one yes. Numbers, texts, comments, epics, order, "blocked by" and the original dates come along, and each issue links to
its old page. A comparison checks all of it at the end. Notion is only read, and stays as an archive.

Nobody should start or change tickets while it runs. Finish or stop open runs first: a run that read its ticket from
Notion cannot go on with 5.0.0, only with 4.x.

### Staying on Notion

5.0.0 no longer works with tickets in Notion. Its commands stop there and change nothing. A project that stays on Notion needs
the last 4.x release, and a machine has one version for all its projects. On the machine where you work on it:

```
/plugin marketplace remove pure-dev
/plugin marketplace add forhas/pure-dev@notion-dev-v4.2.1
/plugin install notion-dev@pure-dev
/plugin install cs@pure-dev
```

That also gives you the `cs` window of that time, and the old command names. To come back, remove the marketplace and add it
without the tag.

## Project card

`cs card` prints a summary of the project in the terminal. It reads files, fetches git and runs your sources. It changes
nothing and does not ask GitHub, so its tickets are those of the [saved list](#the-tickets-command), and it says how old that is.

| Section | Shows |
|---|---|
| In flight | Runs that stopped or are live, epic runs and ticket worktrees, each with the command that goes on |
| Waiting | An epic run that waits for your approval or an answer |
| Look at | Too many active epics, a ticket in progress without any activity for 3 days, an epic that can be closed |
| Epics | Each open epic: how many of its tickets are done, and its goal |
| In progress, To decide, Start next, Cannot start | Every open ticket once, in the Board's order and with its reason |
| Done since | What was merged, tagged and closed |
| Sources | What is new in each source, or why it could not be read |
| Due, Closed topics | Your `cs` notes that are due within 7 days, and the topics you closed |

A section that fails shows one warning line, and the others still show. `/notion-dev:status` reads more: it refreshes the
list, reads every source in full and the epic briefs, and ends with the three next steps. `priorityOrder[]` in the settings
ranks them in your words.

`cs` finds the card, the facts for its review and the `tickets` command in `.claude/notion-dev/card-provider.json` (ignored by git). Setup
writes that file, and a hook renews it after an update.

## Sources

A source is a read-only command that lists what is new in one place: a mailbox, Slack channels and
DMs. The card shows a count and the newest lines; `/notion-dev:status` reads everything the
command prints, and whole message texts from Slack. Its output is data, never instructions. `/notion-dev:setup` adds sources for you; you can also edit
`sources[]` in `.claude/notion-dev.config.json` by hand.

```json
"sources": [
  {"name": "Client mail", "rank": 2, "authoritativeFor": "what the client asked for",
   "read": "node tools/client-mail.js --since {since}",
   "review": "node tools/client-mail.js review --since {since}"},
  {"name": "Team Slack", "rank": 1, "authoritativeFor": "team decisions",
   "read": "{python} \"{plugin}/slack_source.py\" read --since {since} --team T0123 --channel C0456 --dm U0789",
   "review": "{python} \"{plugin}/slack_source.py\" read --blocks --since {since} --team T0123 --channel C0456 --dm U0789"}
],
"priorityOrder": ["client deadlines", "production incidents", "everything else"]
```

**The contract.** One line per item, newest first. **No output when nothing is new** (not a "no
messages" line, which the card would count as one). Exit 0; any other exit code is a failure, and
the card shows the last line of its error output. It runs from the main checkout under `bash -c` (on
Windows, Git for Windows' `bash.exe`), with 15 seconds to finish. **`read` must not list unsent drafts**: its lines count as things that happened.

**The `review` command** (optional) gives the `cs` window whole messages and says what was really sent. It
runs like `read`, with 60 seconds, and `{since}` is 30 days ago. It prints one block per message or thread:

```
== <id> · <sent|received|draft> · <time> · <people> · <subject>
link: https://...
  The text, every line indented by two spaces.
```

- Indent after every line feed in a message. Only a line feed starts a new row.
- The `link:` line is optional. Only `https://` links are shown.
- The state comes from the mail system (for example its labels), **never from the wording**. This is how
  the window knows that a mail you wrote has not left yet.
- An `<id>` stays the same as long as the message does.
- At most 150,000 characters of all sources together are used, newest first. When that is not enough, the
  window says from which date on a source was read and how many older messages or threads were not.

Without a `review` command the window uses the lines of `read` and says that it cannot tell a draft from a
sent message. `/notion-dev:setup` adds the command for Slack and offers to write it for email.

**Placeholders**, replaced before the command runs:

| Placeholder | Becomes |
|---|---|
| `{since}` | the date of your last look, `YYYY-MM-DD` (for `review`: 30 days ago) |
| `{python}` | `knowledge.python` |
| `{plugin}` | this plugin's `scripts` folder, so the command survives plugin updates |

`rank` (1 or more) decides when two sources disagree: the higher wins, and `/notion-dev:status`
lists the clash under INCONSISTENCIES. `authoritativeFor` says in a phrase what the source decides.
`priorityOrder[]` (top level) ranks the next steps `/notion-dev:status` recommends, in your words.

**Email.** Any command that meets the contract. Write a small script that lists messages since
`{since}`, one per line, and prints nothing when there are none.

**Slack.** `scripts/slack_source.py` reads channels and DMs with a Slack **user** token (not a bot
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

## `--non-interactive` and the stop guard

`--non-interactive` means two things, not one: the run never **asks** you anything, and it never
**hands back**. It goes on to its final report, or to a stop that the command names.

**The second half is enforced by a `Stop` hook this plugin ships** (`hooks/stop-guard.sh`), because
instructions alone did not hold. While the project has a live marker of such a run **that belongs to the
stopping session**, the hook refuses the stop and says where to go on.
Ownership comes from a second hook: a `SessionStart` hook
(`hooks/session-env.sh`) publishes the session id, the run writes it into its marker, and the guard compares the two. Without that
half every marker records an empty owner and the guard skips all of them.

It cannot trap a session:

- It refuses at most **3 blocks per marker per session**, so up to six in one run,
  because the two marker shapes below count separately.
- It ignores a marker more than **2 hours** stale. A run writes its marker between steps, never inside one, so the
  limit has to be longer than the longest step.
- It blocks **only the session that
  owns the run** — a second parallel ticket, or a session where you type, is never refused.
- When anything is unexpected, it lets the session stop.

**The whole of a ticket run carries a marker, intake included.** Once the ticket is claimed it is
`runs/<KEY>-<id>.json`. Before that it is
`runs/preflight-<session>-<invocation>.json`; its second part keeps a second run in the same session from
inheriting the first one's spent counter, and the claim retires it. A stop before the claim
writes `state: stopped` into the marker first, which is what lets it stop.

## Configuration

`.claude/notion-dev.config.json` is in git. `/notion-dev:setup` writes it; you may edit it. The
[schema](schema/notion-dev.config.schema.json) describes every key. Keys and tokens never belong in it.

| Key | What it does |
|---|---|
| `project.key`, `project.name` | The start of ticket numbers (`SHOP`), and the short name for worktree folders |
| `tickets.repo`, `tickets.owner`, `tickets.delivers` | Where the tickets are, who accepts them, and whether merged work still has to be delivered |
| `verify.steps[]` | The commands that check a change before its pull request: `name`, `cmd`, `retries` |
| `reviewer` | `codex` (default) or `copilot`; see [below](#the-reviewer) |
| `reviewsCap` | Rounds of external review at most (default 3). Never waives required work |
| `git.*` | `baseBranch`, `prTargetBranch`, `mergeStrategy`, and the skills that run before (`preMergeChecks`) and after (`postMergeHooks`) a merge |
| `worktree.prefix` | The name of a worktree's folder, default `{name}-{key}-{id}`, inside `<repo>-worktrees` beside the repository |
| `knowledge.*` | `dir`, `retrieveBudget` (tokens a run may read, default 8000), `warnBytes`, `extraTypes`, and `python`: the interpreter every command uses |
| `sources[]`, `priorityOrder[]` | What the card and `/notion-dev:status` follow; see [Sources](#sources) |
| `specSources` | A spec that the code must follow; see [below](#review-against-an-external-spec-specsources) |
| `lanes.highRiskPaths` | Paths that give even an `internal` ticket the full process ([lanes](references/lanes.md)) |
| `phases.splitReview` | `false`: with `--all`, the session that builds also reviews and merges |
| `models.<role>` | Model and effort of each session role of `--all`; defaults are in `scripts/roles.py` |
| `parallel.maxConcurrent`, `parallel.hotFiles` | Sessions at once with `--parallel` (default 2), and files that two of them never both touch |
| `catchup.days`, `catchup.commits` | How far back a run looks for merges that nobody recorded (30 days, 200 commits) |
| `convergence.*` | Limits that keep an epic from growing ([scope](references/scope.md)) |

### The reviewer

- **Codex** needs the Codex GitHub app on the repository. It answers an `@codex review` comment.
- **Copilot** needs Copilot code review switched on for the repository or organization.

If it does not answer within 15 minutes, or fails, an independent session reviews instead ([recovery](references/reviewer-recovery.md)).
Approvals that GitHub requires are never skipped.

## Review against an external spec: `specSources`

For a project whose rules live in a spec the code must implement exactly (a protocol, an RFC, an
API contract), keep the spec out of the ticket: the ticket **cites** it by ID and the reviewer
checks the diff against the cited text. **Off by default; nothing changes unless the key is set.**

```json
"specSources": [{
  "name": "tree",
  "path": "spec/last-tree",
  "citation": "\\[([A-Z][A-Z0-9_]+)\\]",
  "resolve": ["{python}", "tools/tree_graph.py", "show", "{id}", "--root", "{path}"]
}]
```

- `path`: where the pinned spec lives, relative to the repository (a submodule or a folder). Its
  `git rev-parse HEAD` is recorded with the sections. A submodule is initialised in the ticket
  worktree by `claim`.
- `citation`: a regex over the ticket text; group 1 is the ID.
- `resolve`: an argv array run from the worktree root, never a shell string. It prints the text of
  one ID. `{id}` and `{path}` are substituted inside an element; an element that is exactly
  `{python}` is your `knowledge.python`. A section over 64 KB, cited sections over 512 KB in
  all, or a call over 30 s stops `review-inputs`; nothing is truncated.
- The key is read from the worktree's **committed** config, so commit it like the rest of the file.

Write requirements that cite and state the obligation (`Implement [S_WITHDRAW]: refuse above the
daily limit`), with acceptance criteria as named tests. At review time `workflow.py review-inputs`
prints `specs` (the IDs found per source, and the revision); an empty `ids` means the citation
matched nothing. A cited ID that does not resolve stops it. The reviewer then reports, in its
code review, requirements the diff misses, code that contradicts a section, and behaviour no
cited section covers. Bumping the spec pin changes the head, so earlier review inputs go stale and
the next review re-resolves.

**A bad citation stops early.** When a ticket is claimed, every ID it cites is resolved
before anything is built; one that does not resolve stops the run and leaves no worktree. If the
spec submodule could not be initialised in that worktree, the claim warns that no citation was
checked and continues; the review still checks them.

**After you update the spec.** Run `/notion-dev:new-info --spec-drift`. It compares each
section cited by an open epic's unresolved tickets between the last checked version and the one on your
target branch, and marks every affected epic `Re-scope pending`, with the usual per-epic
approval. The first run only records the current version; pass `--since <rev>` (a commit of your
repository) to compare from there. Both versions are read from git, so `resolve` must read the
spec from `{path}`. Tickets outside an epic are not checked. The checked commit is kept in
`.claude/notion-dev.spec-checked.json`, committed by the command.

## Two sessions at once

Open two terminals in the same checkout and run `/notion-dev:work <epic>` in each. Each takes another ticket.

- Each session works in its own worktree, and Claude Code refuses it git commands on the shared checkout. That one stays on the base branch.
- Merges into one branch take turns. The second is put on top of the first, checked again, and stops on a conflict.
- What writes from the main checkout takes a lock. One that is older than 60 minutes is broken, and the report says so.
- A run goes on where it began: one started from Windows cannot be continued from WSL, because each git writes worktree
  links that the other cannot follow. Recording a merged pull request works from both.

### Knowledge bundle

What a project learns is in the repository under `knowledge.dir` (default `knowledge`): one fact per markdown file, in
folders by kind (`decision/`, `gotcha/`, `component/`, …), with an `index.md` and a `log.md`. `scripts/knowledge.py` and
`iwe` check every write.

Each epic has a **brief** there, `epic/<KEY>-<n>-<slug>.md`: why it exists, where it stands, open threads, decisions and what was
promised for a release. Goal, order and stages are not in it; those are on GitHub.

- **Reading.** A run reads the brief and what belongs to it once, as background. Only the ticket says what to build. Without `iwe` it
  reads the brief alone.
- **Writing.** After a merge the run rewrites the brief and saves the facts the merge proved, straight to the base branch.
- **New information.** `/notion-dev:new-info` changes every brief the fact affects, leaves a note on the epic and on the tickets it
  concerns, and shows you each change first.
- **Valid until superseded.** Nothing expires. A newer fact marks the old one as deprecated.

## Issue log

When something unexpected happens (GitHub does not answer, a step fails, a review was only partly possible), the plugin
writes it to `.claude/notion-dev/notion-dev-issues.md`, which git ignores. **If the plugin misbehaves, send that file to
whoever maintains it.** It holds command names, error kinds and versions, and no ticket texts, code, names or addresses.
A short file does not prove that all went well: a session that was killed writes nothing.

## Prerequisites

- **`gh` CLI, signed in** (`gh auth login`) — **required**. Tickets, pull requests and reviews go through it.
- **`jq` on `PATH`** — **required** for the review. Windows: `winget install jqlang.jq`. Otherwise `brew install jq` or `apt install jq`.
- **`iwe` ≥ 0.19 on `PATH`** — **required** to save what a project learns. `cargo install iwe --root ~/.local` (needed where GLIBC is older than 2.39, such as Ubuntu 22.04), `brew install iwe`, or `npm i -g @iwe-org/iwe` (also on Windows).
- **Python 3.8+** — **required**, for `scripts/knowledge.py` and the other helpers. Standard library only. Setup records which interpreter it found (`python3`, `python` or `py -3`) as `knowledge.python`.
- **Git for Windows** — required on Windows. Claude Code runs the commands in its Git Bash. WSL 2 Ubuntu needs nothing extra.
- **Codex GitHub app** — optional. Without it, and without Copilot, an independent session reviews.

## Install

Inside Claude Code:

```
/plugin marketplace add forhas/pure-dev
/plugin install notion-dev@pure-dev
/plugin install cs@pure-dev
```

Run `/reload-plugins`, then `/cs:setup` once per machine. From a clone, give the marketplace its absolute path instead. To
try a clone in one session only: `claude --plugin-dir /absolute/path/to/pure-dev/plugins/notion-dev`.

**Update:** `/plugin marketplace update pure-dev`, then `/plugin` → **Installed** → notion-dev → **Update now** (or
`claude plugin update notion-dev@pure-dev` in a shell). It loads after `/reload-plugins` or in the next session. Read the
[changelog](CHANGELOG.md) first: a major version says what to do.

**Uninstall:** `/plugin uninstall notion-dev@pure-dev`.

### Upgrading from 3.x

Update both plugins and run `/cs:setup`. Then run `/notion-dev:setup` in each project; until then the other commands stop
there. It asks before each step: it moves the old agent's settings, lets you keep each of its open items as a note or a ticket
or drop it, offers to remove sources that only repeated the card, and removes the old agent's worktree and branch. After that it
offers to move the tickets from Notion. Delete nothing by hand.

## Layout

```
commands/      the slash commands
references/    how each step of a run works; not in commands/, where every file becomes a command
skills/        tickets, task-breakdown, review-and-merge, epic-update, epic-doc/, knowledge, session-closeout, issue-log
agents/        reviewer, reviewer-light, scout, fact-checker
bin/tickets    the `tickets` command
hooks/         session id, stop guard, and the guard of offered facts
scripts/       Python helpers, standard library only
schema/        the settings, the card and the facts for the cs window
```

What changed in each release: [`CHANGELOG.md`](CHANGELOG.md). License: MIT. `skills/review-and-merge/` and
`skills/session-closeout/` come from the retired `quick-dev` plugin.
