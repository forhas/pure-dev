# new-info bundle-only fallback Implementation Plan

**Goal:** a fact no epic takes is still saved to the knowledge bundle.
**Spec:** docs/superpowers/specs/2026-12-07-new-info-bundle-only-design.md

## Global Constraints
- Version 2.1.0. Linux and Windows Git Bash.
- The record load chain has 16 B of headroom: `capture.md` and `knowledge/SKILL.md` stay
  unchanged; all new rules live in `references/bundle-only.md`, read only by `new-info`.

## Task 1 (only task)
- [ ] Add assertions to `scripts/verify-new-info.sh`; run; expect FAIL.
- [ ] Create `plugins/notion-dev/references/bundle-only.md` (trigger, gate, apply, capture form,
      `--pr`, report).
- [ ] `commands/new-info.md`: `## Bundle only` pointer before `## \`--pr\``; OUTCOME rule covers it.
- [ ] README, CHANGELOG, manifest 2.1.0.
- [ ] `bash scripts/run-verifications.sh` passes; mutate each guarded line, expect FAIL; commit.

## Review Focus
- A user Skip at one epic must suppress the fallback.
- A fallback that is the run's first write under `--pr` creates the note branch.
- A rejected push stops the run like any other unpushed commit.
