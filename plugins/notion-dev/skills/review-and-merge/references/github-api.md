# GitHub API reference for the review loop

Exact commands for reading, replying to, and resolving PR review threads. `<pr>` is the PR number; `{owner}`/`{repo}` placeholders are expanded automatically by `gh api`.

## Reading review state (always paginate)

REST reads return at most one page (30 items) by default — later comments are silently missed without `--paginate`:

```bash
gh api --paginate repos/{owner}/{repo}/pulls/<pr>/comments   # inline review comments
gh api --paginate repos/{owner}/{repo}/pulls/<pr>/reviews    # review summaries
gh api --paginate repos/{owner}/{repo}/issues/<pr>/comments  # PR-level (issue) comments
```

**`--paginate` applies `--jq` per page, not to the combined result.** This is the trap: an
aggregating filter (`last`, `first`, `length`, `add`, `max_by`) runs once per page and prints
one result per page. Capturing that in a shell variable yields a multi-line value — and
interpolating it into another jq expression produces invalid syntax, so the command fails or,
worse, silently matches nothing:

```bash
# WRONG — one line of output per page; $ID becomes "null\n123\n456"
ID=$(gh api --paginate repos/{owner}/{repo}/pulls/<pr>/reviews --jq '[.[]|select(...)]|last|.id')
```

`--slurp` wraps all pages into one outer array, but **`--slurp` cannot be combined with
`--jq`** (`gh` rejects it: *"the `--slurp` option is not supported with `--jq`"*). So slurp
first, then filter with external `jq`, flattening pages with `.[][]`:

```bash
# RIGHT — single value, all pages considered
ID=$(gh api --paginate --slurp repos/{owner}/{repo}/pulls/<pr>/reviews \
  | jq -r '[.[][] | select(...)] | last | .id')
```

Per-item filters that print one line each (no aggregation) are unaffected — `--paginate --jq`
is fine for those.

## Thread resolution state (GraphQL only)

Thread **resolution state is not in the REST payload**. Query it via GraphQL to know which threads to skip (already resolved) and to get each thread's node `id` (needed to resolve it); the merge gate's own query is `pr_gate.py`'s:

```bash
gh api graphql -f query='
  query($owner:String!,$repo:String!,$pr:Int!,$cursor:String){
    repository(owner:$owner,name:$repo){
      pullRequest(number:$pr){
        reviewThreads(first:100, after:$cursor){
          pageInfo{ hasNextPage endCursor }
          nodes{ id isResolved comments(first:100){ nodes{ databaseId } } }
        }
      }
    }
  }' -F owner={owner} -F repo={repo} -F pr=<pr> -F cursor=null
```

Rules that are easy to get wrong:

- **GraphQL is not covered by REST `--paginate`.** `reviewThreads(first:100)` returns one page. If `pageInfo.hasNextPage` is true, re-run with `-F cursor=<endCursor>` and accumulate ALL pages before deciding anything.
- **Map every comment in a thread, not just the root.** A thread can contain replies; map every comment `databaseId` back to that thread's `id`/`isResolved`. Otherwise a reply's REST `comment_id` won't resolve to a thread and its state is lost.
- **Re-run this query after each review round.** The REST polling reads do not return thread node ids, and new comments create new threads. Without a refresh, new threads have no `threadId` and the merge gate can never clear.

## Replying

In-thread reply to an inline review comment (use the REST `comment_id` / `databaseId`):

```bash
gh api repos/{owner}/{repo}/pulls/<pr>/comments/<comment_id>/replies -f body="..."
```

Reply to non-inline review notes or PR-level comments:

```bash
gh pr comment <pr> --body "..."
```

## Resolving a thread

Replying does **not** resolve a thread — resolution is separate state. After replying (Agree, Partially agree, and Disagree alike), resolve using the thread's GraphQL node `id`:

```bash
gh api graphql -f query='mutation($id:ID!){ resolveReviewThread(input:{threadId:$id}){ thread{ isResolved } } }' -F id=<thread-node-id>
```

## Merge-gate verification

Before merging, in the turn: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pr_gate.py" check --project "$WORKTREE" --pr <pr> --head <reviewed-head> --base <base> --state "$RUNTIME_STATE"`
(`{"passed", "reasons"}`; exit 0 passed, 1 not). It reads the live head and base, every required
check and every check, and every `reviewThreads` page, and tells gh's `no checks reported` (cli/cli#9682:
zero checks, which passes) from a failed read (which never does).

Merge and confirm:

```bash
gh pr merge <pr> --<strategy>            # <strategy> = git.mergeStrategy from .claude/notion-dev.config.json, default squash
gh pr view <pr> --json state             # must report MERGED before deleting anything
gh pr view <pr> --json headRepositoryOwner,headRepository,headRefName
gh api --method DELETE "repos/<headOwner>/<headRepo>/git/refs/heads/<head-branch-encoded>"
```

**Percent-encode the ref.** `gh api` takes a URL path, so a `#` — legal in a git ref, special in a URL — is parsed as a fragment and silently dropped: `…/heads/feature/foo#bar` is sent as `…/heads/feature/foo`, deleting an unrelated branch. Encode `%` first (it is the escape character, `%25`), then `#` (`%23`); leave `/` as-is. `?` needs no handling — `git check-ref-format` rejects it, so it cannot appear in a branch name.

```
%  →  %25        #  →  %23
```

**Delete from the head repository, not `origin`.** On a fork-based PR the head branch lives in the fork while `origin` is the base repo, so `git push origin --delete <head-branch>` either fails or deletes a same-named base branch instead. Resolve the head repo from the PR and target it. A `403` on a fork you cannot write to is expected — report it and continue.

**Order matters — never delete before `state` reads `MERGED`.** With a merge queue on the base branch, `gh pr merge` exits 0 having only *enqueued* the PR (`gh pr merge --help`: "If required checks have passed, the pull request will be added to the merge queue"), and `state` still reads `OPEN`. Deleting the head branch then destroys the ref the queue is building from. Poll at 30s intervals to a ~15-minute bound, then stop and report rather than deleting.

**Never `--delete-branch`**: its local-cleanup step has to move the worktree holding the head branch onto the base branch, which the primary checkout already holds, so git refuses (`fatal: '<base>' is already used by worktree at '<primary>'`) and the command exits non-zero *after* the remote merge has already succeeded (cli/cli#13380). Deleting the remote branch explicitly avoids the whole path. A `--delete` that fails because the branch is already gone (auto-delete-on-merge) is not an error.

On a non-zero exit from `gh pr merge`, check state before anything else — never re-run the merge:

```bash
gh pr view <pr> --json state   # MERGED → merge succeeded; do NOT re-run gh pr merge
```

Only if state is still `OPEN` treat it as a real merge failure and diagnose.
