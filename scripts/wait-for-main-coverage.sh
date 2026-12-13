#!/usr/bin/env bash
# Wait for a PR's merge-base coverage baseline (Actions cache key
# coverage-baseline-<sha>, saved by main's Test run) to appear, so the restore
# that follows can hit it.
#
# Runs in the pull_request `test` job between head coverage and the baseline
# restore. A PR brought up to date in the same minute main's push run starts
# reaches the restore before main has saved the baseline; without this wait it
# falls through to a serial re-measure of the base, which ran past the job's
# 40-minute limit (run 49047232791: base measure at 90% when the job was
# cancelled; the baseline was saved 90 s after the restore missed).
#
# Each poll asks two questions, in this order:
#   1. Is the exact cache key present (`gh cache list --key`)? Yes: stop now.
#      main's job saves the baseline before its workflow ends, so the key, not
#      the workflow status, is the signal.
#   2. Is main's push Test run for the SHA still queued or in progress? No:
#      the baseline will never appear, stop and let the restore miss.
#
# Usage: wait-for-main-coverage.sh SHA [MAX_WAIT_SECONDS] [POLL_SECONDS]
#
# Job time budget (all three set, else MAX_WAIT_SECONDS alone applies):
#   WAIT_JOB_START    epoch seconds when the job began
#   WAIT_JOB_LIMIT_S  the job's timeout-minutes in seconds
#   WAIT_RESERVE_S    time the serial re-measure and publish steps need if the
#                     wait ends in a miss
# The wait is capped at LIMIT - elapsed - RESERVE; when nothing is left the
# script does not wait at all.
#
# Needs `gh` with GH_TOKEN (actions: read) and GH_REPO. Always exits 0: it only
# delays the restore. Any gh error or timeout, no run for the SHA, a finished
# run, or the deadline ends the wait, and the restore that follows decides hit
# or miss, so the coverage gate is never weakened -- a miss still re-measures
# the base.
set -euo pipefail

sha="${1:?usage: wait-for-main-coverage.sh SHA [MAX_WAIT_SECONDS] [POLL_SECONDS]}"
max_wait="${2:-900}"
poll="${3:-20}"

if [ -n "${WAIT_JOB_START:-}" ] && [ -n "${WAIT_JOB_LIMIT_S:-}" ] &&
  [ -n "${WAIT_RESERVE_S:-}" ]; then
  left=$((WAIT_JOB_START + WAIT_JOB_LIMIT_S - $(date +%s) - WAIT_RESERVE_S))
  if [ "$left" -le 0 ]; then
    echo "no time budget left to wait for ${sha}'s baseline (reserve ${WAIT_RESERVE_S}s for the re-measure); not waiting"
    exit 0
  fi
  if [ "$left" -lt "$max_wait" ]; then
    echo "job time budget caps the wait at ${left}s (was ${max_wait}s)"
    max_wait=$left
  fi
fi

deadline=$((SECONDS + max_wait))

# gh_bounded ARGS...: run gh, killed when the wait deadline passes. A bound of
# at least 1 s keeps timeout(1) from treating 0 as "no limit".
gh_bounded() {
  local remaining=$((deadline - SECONDS))
  [ "$remaining" -ge 1 ] || remaining=1
  timeout "$remaining" gh "$@"
}

while true; do
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "::warning::${sha}'s coverage baseline still absent after ${max_wait}s; not waiting longer"
    exit 0
  fi
  if ! cached=$(gh_bounded cache list --key "coverage-baseline-${sha}" \
    --limit 1 --json key --jq 'length'); then
    echo "::warning::could not query the Actions cache for ${sha}; not waiting"
    exit 0
  fi
  if [ "$cached" != "0" ]; then
    echo "coverage baseline is cached for ${sha}; not waiting"
    exit 0
  fi
  if ! status=$(gh_bounded run list --workflow test.yml --event push \
    --branch main --commit "$sha" --limit 1 --json status \
    --jq '.[0].status // "none"'); then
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
  remaining=$((deadline - SECONDS))
  if [ "$remaining" -le 0 ]; then
    continue
  fi
  nap=$poll
  if [ "$remaining" -lt "$nap" ]; then
    nap=$remaining
  fi
  echo "main's Test run for ${sha} is ${status}; waiting for its coverage baseline (${nap}s)"
  sleep "$nap"
done
