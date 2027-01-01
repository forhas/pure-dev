# Review against an external spec: `specSources`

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
