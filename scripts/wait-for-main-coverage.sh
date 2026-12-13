#!/usr/bin/env bash
# Wait for main's Test run on a PR's merge base to finish, so its saved
# coverage baseline (cache key coverage-baseline-<sha>) can be restored.
#
# Runs in the pull_request `test` job between head coverage and the baseline
# restore. A PR brought up to date in the same minute main's push run starts
# reaches the restore step before main has saved the baseline; without this
# wait it falls through to a serial re-measure of the base, which ran past the
# job's 40-minute limit (run 49047232791: base measure still at 90% when the
# job was cancelled; the baseline was saved 90 s after the restore missed).
#
# Usage: wait-for-main-coverage.sh SHA [MAX_WAIT_SECONDS] [POLL_SECONDS]
#
# Needs `gh` with GH_TOKEN (actions: read) and GH_REPO. Always exits 0: it only
# delays the restore. Any gh error, no run for the SHA, or a finished run ends
# the wait at once, and the restore that follows decides hit or miss, so the
# coverage gate is never weakened -- a miss still re-measures the base.
set -euo pipefail

sha="${1:?usage: wait-for-main-coverage.sh SHA [MAX_WAIT_SECONDS] [POLL_SECONDS]}"
max_wait="${2:-900}"
poll="${3:-20}"

deadline=$((SECONDS + max_wait))
while true; do
  if ! status=$(gh run list --workflow test.yml --event push --branch main \
    --commit "$sha" --limit 1 --json status --jq '.[0].status // "none"'); then
    echo "::warning::could not query main's Test run for ${sha}; not waiting"
    exit 0
  fi
  case "$status" in
    queued | in_progress | waiting | pending | requested) ;;
    *)
      echo "main's Test run for ${sha}: ${status}; not waiting"
      exit 0
      ;;
  esac
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "::warning::main's Test run for ${sha} still ${status} after ${max_wait}s; not waiting longer"
    exit 0
  fi
  echo "main's Test run for ${sha} is ${status}; waiting for its coverage baseline"
  sleep "$poll"
done
