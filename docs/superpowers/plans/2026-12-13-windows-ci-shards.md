# Faster Windows Verification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cut the slowest Windows job from about 16 minutes to 3-4, with the same checks.

**Architecture:** The shared runner partitions the globbed harness list by measured weight; a
5-job matrix runs one shard each. The largest harness is split, temp moves to the workspace
drive, and one `ci-ok` job summarises the run.

**Tech Stack:** bash, awk, Python `unittest`, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-13-windows-ci-shards-design.md`

## Global Constraints

- Shell and Python must work unchanged on Ubuntu and Git Bash: no GNU-only flags, LF files.
  A `shell: pwsh` step is allowed in the workflow only (it is not a plugin instruction).
- With no arguments `run-verifications.sh` runs every harness, and still works with no weights
  file (`test_aggregate_runner_never_announces_success_after_failure_or_empty_suite`).
- Every harness has the line `. ./scripts/lib/assert.sh`, takes assertions only from it, and
  is executable. Its label must name only what its regex checks.
- Commit, then mutation-test each new assertion (break, see FAIL, restore).
- `verify-windows.sh` pins: exactly one `shell: bash` line from the `verify-windows:` job to the
  end of the workflow, and `run: bash scripts/run-verifications.sh` on exactly two lines.
  New steps after that point declare no `shell: bash`.
- No file under `plugins/` changes; no version bump.
- Commits end with the session's `Claude-Session:` line; the PR body ends with the session URL.

## Review Focus

- A new harness with no weight entry must still land in a shard (Task 1).
- Bad shard arguments or an empty shard must exit non-zero, never "passed" (Task 1).
- A failed, cancelled or skipped Windows shard must fail `ci-ok`; a skipped required check
  counts as success on GitHub (Task 3).
- Two quick merges to `main` must both run to completion and tag (Task 3).
- The temp move was timed on 4 harnesses only; all of them must pass with it (Task 4).

---

### Task 1: Weighted shards in the runner

**Files:**
- Modify: `scripts/run-verifications.sh`
- Create: `scripts/shard-weights.txt`, `scripts/tests/test_shards.py`, `scripts/verify-shards.sh`

**Interfaces:**
- Produces: `run-verifications.sh [--list] [--shard <index> <total>]`, index 0-based.
  `--list` prints the selected `scripts/verify-*.sh` paths, one per line, and runs nothing.
  Bad arguments exit 2; an empty selection exits 1.
- Weights file: `<basename> <seconds>` per line, `#` comments; unlisted harness weighs 30.
- Partition: sort by weight descending then name ascending (`LC_ALL=C`); each goes to the
  lightest shard, lowest index on a tie.

- [ ] **Step 1: Write `test_shards.py`.** Copy the fixture style of
  `test_aggregate_runner_...` in `test_lean_workflow.py` (copy the runner into a temp
  `scripts/` with a space in the path, run it with `runtime.bash_exe()`). Tests and assertions:
  - `test_shards_partition_every_harness`: harnesses `a..g`, weights for some only; for
    totals 1, 2, 3, 5 the `--list` outputs of all indexes concatenate to each path exactly once.
  - `test_heaviest_harnesses_are_separated`: weights `a 100`, `b 90`, others 1, total 2: `a`
    and `b` are in different shards.
  - `test_runs_without_a_weights_file`: same partition property.
  - `test_bad_arguments_and_empty_shards_fail`: `--shard 2 2`, `--shard 0 0`, `--shard x 2`,
    `--shard 0` exit 2; 2 harnesses with `--shard 2 3` exits non-zero and prints no
    `harness(es) passed`.
  - `test_a_failing_harness_fails_its_shard`: non-zero exit, `FAILED` named.
- [ ] **Step 2: Run** `PYTHONPATH=scripts/tests python3 -m unittest test_shards`. Expected: FAIL.
- [ ] **Step 3: Implement** the arguments in the runner. Keep the three lines
  `verify-windows.sh` pins verbatim (`scripts=(scripts/verify-*.sh)`, `if bash "$harness"; then`,
  `if [ "$failed" -gt 0 ]; then`).
- [ ] **Step 4: Write `shard-weights.txt`** with these values (seconds):
  `verify-lean-workflow 137; verify-review-repair 95; verify-prose-scripts 85; verify-lifecycle 77;
  verify-runtime 72; verify-knowledge-py 67; verify-coordinator 53; verify-evidence 44;
  verify-stop-guard 42; verify-parallel 35; verify-carlos 24; verify-spec-sources 23;
  verify-catchup 18; verify-session-convergence 18; verify-shards 15; verify-release-tags 13;
  verify-decomposition 12; verify-new-info 12; verify-phases 12; verify-knowledge 11;
  verify-windows 9; verify-agent-dispatch 8; verify-context-split 8; verify-feedback-harvest 8;
  verify-runtime-feedback 8; verify-assertions 6; verify-convergence 6; verify-epic-doc 6;
  verify-primary-lock 5; verify-completeness 4; verify-post-merge-ordering 4;
  verify-blocked-disposition 3; verify-lanes 3; verify-load-budget 3; verify-release-metrics 3;
  verify-continuous-execution 2; verify-epic-status 2; verify-mirror 2; verify-retirement 2;
  verify-dependencies 1; verify-python-floor 1; verify-ticket-system 1`
  (each name with its `.sh` suffix).
- [ ] **Step 5: Write `verify-shards.sh`** (header as in `verify-release-tags.sh`): run
  `test_shards`, then, against the real repo with total 5, check that the sorted concatenation of
  the five `--list` outputs equals the sorted glob (plain `sort`, so duplicates show).
- [ ] **Step 6: Run** `bash scripts/verify-shards.sh && bash scripts/verify-assertions.sh`.
  Expected: PASS.
- [ ] **Step 7: Commit** `ci: partition verification harnesses into weighted shards`, then
  mutation-check: make the partition drop one harness, expect FAIL.

### Task 2: Split the large harness and cover release metrics

**Files:**
- Modify: `scripts/verify-lean-workflow.sh`
- Create: `scripts/verify-lifecycle.sh`, `scripts/verify-review-repair.sh`,
  `scripts/verify-release-metrics.sh`

**Interfaces:**
- Consumes: the weight names from Task 1.
- Produces: unittest blocks moved verbatim, each harness with the same header and exit line:
  - `verify-lifecycle.sh`: `test_lifecycle.py`, `test_handoffs.py`
  - `verify-review-repair.sh`: `test_review_repair.py`, `test_scoped_execution.py`
  - stays in `verify-lean-workflow.sh`: `test_execution.py`, `test_lean_workflow.py`,
    `test_boundaries.py`, `test_convergence.py` (all pinned by `verify-windows.sh`) and every
    `assert_*` line.
- `verify-release-metrics.sh`: runs `test_release_metrics.py`, shaped like
  `verify-release-tags.sh`.

- [ ] **Step 1: Record** the test count before:
  `bash scripts/verify-lean-workflow.sh 2>&1 | grep '^Ran '`.
- [ ] **Step 2: Move** the blocks and add the new harnesses (`chmod +x`).
- [ ] **Step 3: Run** the three lean harnesses, `verify-release-metrics.sh`,
  `verify-windows.sh` and `verify-assertions.sh`. Expected: PASS, and the `Ran` counts of the
  three sum to Step 1's.
- [ ] **Step 4: Commit** `ci: split lean-workflow harness, run release-metrics tests`.

### Task 3: Workflow

**Files:**
- Modify: `.github/workflows/verify.yml`, `scripts/tests/test_release_tags.py:136-143`,
  `scripts/verify-shards.sh`, `CLAUDE.md` (test-suite section)

**Interfaces:**
- Consumes: `--shard` from Task 1.
- Produces: check `ci-ok`.

- [ ] **Step 1: Add the failing assertions** to `verify-shards.sh`, on the workflow:
  - one line passes `--shard "${{ strategy.job-index }}" "${{ strategy.job-total }}"`
  - one `fail-fast: false`
  - one concurrency `group:` line containing `pull_request` and `github.run_id`
  - one `if: always()`
  - `needs: [verify, verify-windows, verify-python-floor]` exactly twice (`assert_count`)

  In `test_release_tags.py`, expect jobs `{"verify", "verify-windows", "verify-python-floor",
  "ci-ok"}` and assert the `ci-ok` section carries the same `needs:` and `if: always()`.
- [ ] **Step 2: Run** `bash scripts/verify-shards.sh; bash scripts/verify-release-tags.sh`.
  Expected: both FAIL.
- [ ] **Step 3: Edit the workflow.**

Top level:
```yaml
concurrency:
  group: verify-${{ github.event_name == 'pull_request' && github.ref || github.run_id }}
  cancel-in-progress: true
```
In `verify-windows` (job id unchanged):
```yaml
    strategy:
      fail-fast: false
      matrix:
        shard: [1, 2, 3, 4, 5]
```
Before "Install iwe":
```yaml
      - name: Temp on the workspace drive
        shell: pwsh
        run: |
          $t = Join-Path (Split-Path -Qualifier $env:GITHUB_WORKSPACE) '\t'
          New-Item -ItemType Directory -Force $t | Out-Null
          "TEMP=$t","TMP=$t","TMPDIR=$($t -replace '\\','/')" | Add-Content $env:GITHUB_ENV
```
The run line becomes
`run: bash scripts/run-verifications.sh --shard "${{ strategy.job-index }}" "${{ strategy.job-total }}"`.

New job, placed **before** `tag-notion-release` (its test reads to end of file):
```yaml
  ci-ok:
    if: always()
    needs: [verify, verify-windows, verify-python-floor]
    runs-on: ubuntu-latest
    steps:
      - name: Require every verification job
        env:
          RESULTS: ${{ join(needs.*.result, ' ') }}
        run: |
          for r in $RESULTS; do
            [ "$r" = success ] || { echo "a verification job ended: $r"; exit 1; }
          done
```
Comment the `if: always()` (a skipped required check counts as success) and the concurrency
group (a shared push group would drop pending runs and lose a release tag).

- [ ] **Step 4:** In `CLAUDE.md`, add one sentence under the test-suite section: CI shards
  Windows by `scripts/shard-weights.txt`; a new harness runs without an entry.
- [ ] **Step 5: Run** `bash scripts/run-verifications.sh`. Expected: all harnesses passed.
- [ ] **Step 6: Commit** `ci: shard Windows verification and add ci-ok gate`, then mutation-check
  each new assertion.

### Task 4: Ship and measure

- [ ] **Step 1:** Push `ci/windows-shards`, open the PR.
- [ ] **Step 2:** Confirm all 5 shards, `verify`, `verify-python-floor` and `ci-ok` are green,
  and that the shard logs together list 42 harnesses, each once.
- [ ] **Step 3:** Record per-job durations in the PR body. Expected: slowest Windows job at most
  4 minutes. If slower, move weights toward the measured times and push once.
- [ ] **Step 4:** Merge with the repo-local `review-and-merge` skill; confirm the `main` run is
  green; run `session-closeout`.

### After the merge (owner): require `ci-ok` on `main`

```bash
gh api -X POST repos/forhas/pure-dev/rulesets --input - <<'JSON'
{"name": "main requires ci-ok", "target": "branch", "enforcement": "active",
 "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
 "rules": [{"type": "required_status_checks", "parameters": {
   "strict_required_status_checks_policy": false,
   "required_status_checks": [{"context": "ci-ok", "integration_id": 15368}]}}]}
JSON
```
Check: `gh api repos/forhas/pure-dev/rules/branches/main` lists `required_status_checks`.
Undo: delete it under Settings, Rules, Rulesets.
