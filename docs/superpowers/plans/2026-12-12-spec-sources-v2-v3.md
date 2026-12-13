# specSources v2 and v3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans.

**Goal:** fail a claim on an unresolvable cited ID (#120); flag epics whose cited sections changed (#121).

**Architecture:** `specs.py` gains digesting and a two-revision compare; `workflow.py claim` calls
the first; `new-info --spec-drift` drives the second through its existing per-epic flow.

**Tech Stack:** Python standard library, git, Markdown instructions.

**Spec:** docs/superpowers/specs/2026-12-12-spec-sources-v2-v3-design.md

## Global Constraints

- No behavior change without `specSources`; `specs.py` is never imported for a keyless project.
- argv only, no shell; Windows Git Bash and WSL; UTF-8, LF.
- One PR, version 3.3.2 -> 3.4.0.

## Review Focus

- A resolver that writes files into the fresh worktree: the failed claim must still remove it.
- A spec that is an uninitialised submodule in the primary: stop, never read the superproject.
- A stored commit that no longer exists: stop and ask for `--since`, never report "no change".
- A broken resolver: stop, never report every section removed.
- A source added after the stored commit: no baseline for it, not a failure.

---

### Task 1: check citations at claim (v2)

**Files:** `plugins/notion-dev/scripts/specs.py`, `scripts/workflow.py` (`claim`), test `scripts/tests/test_spec_sources.py`.

**Produces:** `specs.digests(configured, ticket_text, worktree, python) -> {name: {"revision": str, "ids": {id: sha256}}}`;
runtime state key `spec_citations`.

- [ ] Tests: `test_claim_records_each_cited_id_and_revision`;
  `test_claim_with_an_unresolvable_id_stops_and_leaves_no_worktree_or_branch` (resolver also writes a file; retry succeeds after the fix);
  `test_claim_without_the_key_records_nothing` (`sys.modules["specs"] = None`); resume records nothing new.
- [ ] Run, see failures. Implement. Run, pass. Commit.

### Task 2: compare two revisions (v3 script)

**Files:** `specs.py`, test `test_spec_sources.py`.

**Produces:** `specs.py drift --project P --ref R --tickets F [--since REV]` printing
`{"revision", "since", "baseline", "changed": [{source,id,status,tickets}], "missing": [...], "epics": [{epic, fact}]}`;
`specs.py mark --project P --revision SHA` writing `.claude/notion-dev.spec-checked.json` = `{"revision": SHA}`.
`F` is `[{"key", "epic", "file"}]`. Status is `changed|added|removed`.

- [ ] Tests (folder source and submodule source): changed/added/removed/unchanged; one fact per epic
  naming IDs and tickets; `{path}`-less resolve refused; no baseline; `--since` overrides stored;
  unknown stored commit stops; uninitialised submodule stops; two IDs all failing on one side stops;
  dirty checkout content is ignored.
- [ ] Run, see failures. Implement (`git archive <rev>:<path>` into a temporary folder; `Unresolved(Invalid)` for a
  nonzero exit or empty output). Run, pass. Commit.

### Task 3: command, docs, release (v3 wiring)

**Files:** create `plugins/notion-dev/references/spec-drift.md`; modify `commands/new-info.md`,
`skills/epic-doc/references/note.md`, `README.md`, `CHANGELOG.md`, `.claude-plugin/plugin.json`,
`schema` description, `scripts/verify-spec-sources.sh`, `scripts/verify-windows.sh`.

- [ ] Harness assertions first (flag, reference, forced thread, mark only when no epic failed); see them fail.
- [ ] Write the instructions and docs. `bash scripts/run-verifications.sh` passes. Mutation-check new assertions. Commit.
