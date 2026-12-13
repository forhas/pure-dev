#!/usr/bin/env bash
# Shared local/CI entrypoint. A failed (or absent) harness can never report success.
# Usage: run-verifications.sh [--list] [--shard <index> <total>]   (index is 0-based)
# No arguments runs everything. CI's Windows matrix runs one shard per job.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
usage() { echo "usage: run-verifications.sh [--list] [--shard <index> <total>]" >&2; exit 2; }
list=0
index=0
total=1
while [ "$#" -gt 0 ]; do
  case "$1" in
    --list) list=1; shift ;;
    --shard)
      [ "$#" -ge 3 ] || usage
      case "$2$3" in *[!0-9]*) usage ;; esac
      [ -n "$2" ] && [ -n "$3" ] && [ "$2" -lt "$3" ] || usage
      index=$2; total=$3; shift 3 ;;
    *) usage ;;
  esac
done
shopt -s nullglob
scripts=(scripts/verify-*.sh)
if [ "${#scripts[@]}" -eq 0 ]; then
  echo "No verification harnesses found."
  exit 1
fi
if [ "$total" -gt 1 ]; then
  # Heaviest first into the lightest shard. Every globbed harness is assigned exactly once;
  # scripts/shard-weights.txt only moves the balance, and an unlisted harness weighs 30.
  weights=scripts/shard-weights.txt
  [ -f "$weights" ] || weights=/dev/null
  selected=$(
    printf '%s\n' "${scripts[@]}" |
      WEIGHTS="$weights" awk 'BEGIN { while ((getline line < ENVIRON["WEIGHTS"]) > 0) {
                                    if (split(line, f, " ") >= 2 && f[1] !~ /^#/) w[f[1]] = f[2] } }
        { name = $0; sub(/.*\//, "", name); print ((name in w) ? w[name] : 30), $0 }' |
      LC_ALL=C sort -k1,1nr -k2,2 |
      awk -v index_wanted="$index" -v n="$total" '
        { best = 0; for (i = 1; i < n; i++) if (load[i] + 0 < load[best] + 0) best = i
          load[best] += $1; if (best == index_wanted) print $2 }' |
      LC_ALL=C sort
  ) || { echo "Could not compute shard $index of $total."; exit 1; }
  scripts=()
  while IFS= read -r harness; do
    [ -n "$harness" ] && scripts+=("$harness")
  done <<<"$selected"
  if [ "${#scripts[@]}" -eq 0 ]; then
    echo "Shard $index of $total is empty."
    exit 1
  fi
fi
if [ "$list" -eq 1 ]; then
  printf '%s\n' "${scripts[@]}"
  exit 0
fi
failed=0
for harness in "${scripts[@]}"; do
  echo "::group::$harness"
  if bash "$harness"; then
    echo "$harness: OK"
  else
    echo "$harness: FAILED"
    failed=$((failed + 1))
  fi
  echo "::endgroup::"
done
if [ "$failed" -gt 0 ]; then
  echo "$failed harness(es) failed."
  exit 1
fi
echo "All ${#scripts[@]} harness(es) passed."
