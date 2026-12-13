# Faster Windows verification

## Intent
CI takes about 16 minutes (up to 19.6), almost all of it the Windows job. Cut that to about
3 minutes with the same checks, coverage and release gating.

**Non-goals:** moving Windows checks off pull requests, path filters, reducing per-process cost
in tests or `scripts/lib/assert.sh`.

## Evidence (GitHub `windows-latest`, 2026-12-13)
- 38 harnesses run serially; per-harness medians over 12 runs total about 940 s, of which
  `verify-lean-workflow.sh` is 310 s.
- Spike, slowest job wall time: 3 shards 427 s; 5 shards with `lean-workflow` split 219 s.
- Spike, four heavy harnesses, three runs each: temp on the workspace drive 237-264 s against
  a 303-407 s baseline (median 322 to 254, about 21% faster).
- Defender real-time monitoring is already off on the image; disabling it again gained nothing.
- Not measured: 5 shards and the temp move together.

## Approaches
- **Static harness lists per shard.** Simple, but a new harness is silently skipped.
- **Alphabetical round-robin.** No upkeep, but badly balanced (about 9 min at 4 shards).
- **Weighted partition computed from the glob (chosen).** Every harness lands in exactly one
  shard by construction; stale weights only affect balance.
- Parallel harnesses inside one runner: rejected (1.6x locally, shared-state risk).

## Design
1. `scripts/run-verifications.sh` takes an optional shard index and total, plus a way to list a
   shard without running it. With no arguments it runs everything, as today.
   - Weights live in one small file (harness name, seconds); an unlisted harness gets a default.
   - Partition: heaviest first into the lightest shard, deterministic (`LC_ALL=C`), portable
     bash/awk.
2. `verify-windows` becomes a 5-job matrix with `fail-fast: false`. Index and total come from
   `strategy.job-index` and `strategy.job-total`, so the matrix and the total cannot disagree.
   `tag-notion-release` keeps `needs: verify-windows`, which waits for every shard.
3. A new harness asserts that the shards are disjoint, that their union is the full glob, and
   that the workflow passes both strategy values. Each assertion is mutation-tested.
4. Split `verify-lean-workflow.sh` into three harnesses, moving unittest calls and assertions
   without changing them. `test_lean_workflow.py` stays in `verify-lean-workflow.sh`, which
   `verify-windows.sh` pins.
5. Concurrency: cancel superseded **pull request** runs only. Each push run gets its own group
   (`github.run_id`): a shared group drops pending runs even without `cancel-in-progress`,
   which would lose a release tag.
6. Windows shards set `TEMP`, `TMP` and `TMPDIR` to a directory on the workspace's drive, as
   its 8.3 short path (like the default `RUNNER~1` temp), so short-path regressions still fail.
7. Run `test_release_metrics.py` from a harness; today only the Linux 3.8 job runs it.
8. A `ci-ok` job (`needs` all three verification jobs, `if: always()`) fails unless every one
   succeeded. It is the single check a `main` ruleset can require, so shard count and matrix
   names never affect the setting. The owner creates the ruleset after the merge.

The Linux jobs are unchanged and run all harnesses unsharded. No plugin files change, so no
version bump.

## Done when
All jobs are green, the shard lists cover every harness once, and the slowest Windows job is
about 3-4 minutes on the pull request.

## Left to the builder
Argument spelling, weights file format, and how the three split harnesses are named and grouped.
