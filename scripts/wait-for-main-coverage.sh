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
# Each poll asks, in this order:
#   1. Is the exact cache key present (`gh cache list --key`)? Yes: stop now.
#      The key, not a workflow status, is the signal.
#   2. Is main's push Test run for the SHA registered and going? Only the
#      run's `test` JOB saves the baseline, so the decision follows that job:
#      keep waiting while it is queued or in progress, stop at once when it
#      completed without success (roundtrip/packaging may still be running, but
#      no baseline will come), and allow a short grace when it succeeded but
#      the key is not visible yet. No run registered yet (the same-second race
#      this wait exists for) is retried for WAIT_NONE_GRACE_S (default 60).
#
# Usage: wait-for-main-coverage.sh SHA [MAX_WAIT_SECONDS] [POLL_SECONDS]
#
# Job time budget (all three set, or none; a partial set is refused):
#   WAIT_JOB_START    epoch seconds when the job began
#   WAIT_JOB_LIMIT_S  the job's timeout-minutes in seconds
#   WAIT_RESERVE_S    time the serial re-measure and publish steps need if the
#                     wait ends in a miss
# The wait is capped at LIMIT - elapsed - RESERVE; when nothing is left the
# script does not wait at all.
#
# Outcome: every exit prints a line, and a ::warning:: unless the baseline was
# found, and appends one line to $GITHUB_STEP_SUMMARY. Exit 0 for every outcome
# but a failed gh query (exit 1, so the step shows as failed; the workflow's
# continue-on-error keeps the job going). It only delays the restore, which
# still decides hit or miss, so the coverage gate is never weakened -- a miss
# re-measures the base.
#
# Needs `gh` with GH_TOKEN (actions: read) and GH_REPO. Uses no timeout(1):
# stock macOS has none, and the tests run there too.
set -euo pipefail

sha="${1:?usage: wait-for-main-coverage.sh SHA [MAX_WAIT_SECONDS] [POLL_SECONDS]}"
max_wait="${2:-900}"
poll="${3:-20}"
none_grace="${WAIT_NONE_GRACE_S:-60}"

# report OUTCOME MESSAGE: one stdout line, a workflow warning unless the
# baseline was found, and a step-summary line.
report() {
  local outcome=$1 message=$2
  if [ "$outcome" = hit ]; then
    echo "$message"
  else
    echo "::warning::${message}"
  fi
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    echo "- baseline wait for \`${sha:0:12}\`: **${outcome}** - ${message}" \
      >>"$GITHUB_STEP_SUMMARY"
  fi
}

set_vars=0
for name in WAIT_JOB_START WAIT_JOB_LIMIT_S WAIT_RESERVE_S; do
  if [ -n "${!name:-}" ]; then
    set_vars=$((set_vars + 1))
  fi
done
if [ "$set_vars" -eq 3 ]; then
  left=$((WAIT_JOB_START + WAIT_JOB_LIMIT_S - $(date +%s) - WAIT_RESERVE_S))
  if [ "$left" -le 0 ]; then
    report no-budget "no time budget left to wait for ${sha}'s baseline (${WAIT_RESERVE_S}s reserved for the re-measure); not waiting"
    exit 0
  fi
  if [ "$left" -lt "$max_wait" ]; then
    echo "job time budget caps the wait at ${left}s (was ${max_wait}s)"
    max_wait=$left
  fi
elif [ "$set_vars" -ne 0 ]; then
  report no-budget "incomplete job time budget (need WAIT_JOB_START, WAIT_JOB_LIMIT_S and WAIT_RESERVE_S together); not waiting"
  exit 0
fi

deadline=$((SECONDS + max_wait))

# bounded SECONDS CMD...: run CMD, killed when it outlives SECONDS. Prints its
# stdout; its stderr only on failure. Output goes through files so a killed
# command's orphaned children cannot hold this script's pipes open.
bounded() {
  local secs=$1 out err pid killer rc=0
  shift
  out=$(mktemp)
  err=$(mktemp)
  "$@" >"$out" 2>"$err" &
  pid=$!
  (
    sleep "$secs"
    kill "$pid" 2>/dev/null
  ) >/dev/null 2>&1 &
  killer=$!
  wait "$pid" || rc=$?
  kill "$killer" 2>/dev/null || true
  wait "$killer" 2>/dev/null || true
  cat "$out"
  if [ "$rc" -ne 0 ]; then
    cat "$err" >&2
  fi
  rm -f "$out" "$err"
  return "$rc"
}

# gh_bounded ARGS...: gh, killed at the wait deadline (at least 1 s).
gh_bounded() {
  local remaining=$((deadline - SECONDS))
  if [ "$remaining" -lt 1 ]; then
    remaining=1
  fi
  bounded "$remaining" gh "$@"
}

query_failed() {
  report query-error "could not query ${1} for ${sha}; not waiting"
  exit 1
}

none_since=""
settled_since=""
while true; do
  if [ "$SECONDS" -ge "$deadline" ]; then
    report gave-up:deadline "${sha}'s coverage baseline still absent after ${max_wait}s; not waiting longer"
    exit 0
  fi
  if ! cached=$(gh_bounded cache list --key "coverage-baseline-${sha}" \
    --limit 1 --json key --jq 'length'); then
    query_failed "the Actions cache"
  fi
  if [ "$cached" != "0" ]; then
    report hit "coverage baseline is cached for ${sha}; not waiting"
    exit 0
  fi
  if ! run_info=$(gh_bounded run list --workflow test.yml --event push \
    --branch main --commit "$sha" --limit 1 --json databaseId,status \
    --jq 'if length == 0 then "none" else "\(.[0].databaseId) \(.[0].status)" end'); then
    query_failed "main's Test run"
  fi
  if [ "$run_info" = none ]; then
    if [ -z "$none_since" ]; then
      none_since=$SECONDS
    fi
    if [ $((SECONDS - none_since)) -ge "$none_grace" ]; then
      report gave-up:no-run "no main push Test run for ${sha} after ${none_grace}s; not waiting"
      exit 0
    fi
    state="no main Test run registered yet"
  else
    none_since=""
    run_id=${run_info%% *}
    run_status=${run_info#* }
    case "$run_status" in
      queued | in_progress | waiting | pending | requested) ;;
      *)
        report "gave-up:run-${run_status}" "main's Test run for ${sha} is ${run_status} and left no baseline; not waiting"
        exit 0
        ;;
    esac
    if ! job_info=$(gh_bounded run view "$run_id" --json jobs \
      --jq '[.jobs[] | select(.name == "test")] | if length == 0 then "none" else "\(.[0].status) \(.[0].conclusion)" end'); then
      query_failed "main's test job"
    fi
    job_status=${job_info%% *}
    job_conclusion=${job_info#* }
    case "$job_status" in
      completed)
        if [ "$job_conclusion" != success ]; then
          report "gave-up:test-job-${job_conclusion}" "main's test job for ${sha} completed with ${job_conclusion}, so no baseline will be saved; not waiting"
          exit 0
        fi
        if [ -z "$settled_since" ]; then
          settled_since=$SECONDS
        fi
        if [ $((SECONDS - settled_since)) -ge "$none_grace" ]; then
          report gave-up:no-cache-after-success "main's test job for ${sha} succeeded but its baseline is not in the cache after ${none_grace}s; not waiting"
          exit 0
        fi
        state="main's test job finished; waiting for the cache entry"
        ;;
      *) state="main's test job is ${job_status}" ;;
    esac
  fi
  remaining=$((deadline - SECONDS))
  if [ "$remaining" -le 0 ]; then
    continue
  fi
  nap=$poll
  if [ "$remaining" -lt "$nap" ]; then
    nap=$remaining
  fi
  echo "${state} (${sha:0:12}); waiting for its coverage baseline (${nap}s)"
  sleep "$nap"
done
