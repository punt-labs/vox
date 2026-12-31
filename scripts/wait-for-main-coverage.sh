#!/usr/bin/env bash
# Wait for a PR's merge-base coverage baseline (Actions cache key
# coverage-baseline-<sha>, saved by main's Test run) to appear, so the restore
# that follows can hit it.
#
# Runs in the pull_request `test` job between head coverage and the baseline
# restore. A PR brought up to date in the same minute main's push run starts
# reaches the restore before main has saved the baseline; without this wait it
# falls through to a serial re-measure of the base, which ran past the job's
# limit, 40 minutes at the time (run 49047232791: base measure at 90% when the
# job was cancelled; the baseline was saved 90 s after the restore missed).
#
# Each poll asks, in this order:
#   1. Is the exact cache key present (`gh cache list --key`)? Yes: stop now.
#      The key, not a workflow status, is the signal. The listing covers every
#      ref, so the restore that follows can still miss; it decides.
#   2. Is main's push Test run for the SHA registered? Only the run's `test`
#      JOB saves the baseline, so the decision follows that job: keep waiting
#      while it is queued or in progress, stop at once when it completed
#      without success (roundtrip/packaging may still be running, but no
#      baseline will come) or when the run has no job named `test`, and allow
#      a short grace when it succeeded but the key is not listed yet, whether
#      or not the rest of the run has finished. No run registered yet (the
#      same-second race this wait exists for) is retried for the same grace,
#      WAIT_NONE_GRACE_S (default 60).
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
# found, and appends one line to $GITHUB_STEP_SUMMARY (a summary that cannot be
# written is a warning, never a failure). Exit 0 for every outcome but a failed
# gh query or temp-file setup (exit 1, so the step shows as failed; the
# workflow's continue-on-error keeps the job going) and a signal (143). It only
# delays the restore, which still decides hit or miss, so the coverage gate is
# never weakened -- a miss re-measures the base.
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
    if ! { echo "- baseline wait for \`${sha:0:12}\`: **${outcome}** - ${message}" \
      >>"$GITHUB_STEP_SUMMARY"; } 2>/dev/null; then
      echo "::warning::could not write step summary"
    fi
  fi
}

# release_watchdog: tell gh_bounded's watchdog, if one is running, that the
# child has ended. A subshell writes: if the watchdog is already gone, SIGPIPE
# ends the subshell and not this script.
release_watchdog() {
  (echo ended >&9) 2>/dev/null || true
}

work_out=""
work_err=""
child_pid=""
# KILL, here and in the watchdog: bash can lose a TERM that lands on a child it
# has just forked, and KILL cannot be lost.
cleanup() {
  if [ -n "$child_pid" ]; then
    kill -KILL "$child_pid" 2>/dev/null || true
    release_watchdog
  fi
  if [ -n "$work_out$work_err" ]; then
    rm -f "$work_out" "$work_err"
  fi
}
on_signal() {
  report interrupted "interrupted by a signal while waiting for ${sha}'s baseline; not waiting"
  exit 143
}
trap cleanup EXIT
trap on_signal TERM INT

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

if ! work_out=$(mktemp) || ! work_err=$(mktemp); then
  report query-error "could not create temporary files for ${sha}; not waiting"
  exit 1
fi

deadline=$((SECONDS + max_wait))

# gh_bounded ARGS...: run gh with a watchdog that kills it at the wait deadline
# (at least 1 s out). Runs in this shell, not a command substitution, so a
# signal interrupts the wait at once. Output goes through files so a killed
# command's orphaned children cannot hold this script's pipes open. On return
# gh_out holds stdout, and gh_cut is 1 if the watchdog cut the call; stderr is
# printed only when gh failed by itself.
#
# The watchdog reads one line from a pipe only this shell can write (fd 9),
# with the time left as the read's timeout. A line means gh has ended. No line
# means time ran out, or this shell died and closed the pipe: gh is killed
# either way. The clock is not consulted, since it can lag the timer or step
# back. No signal is sent to the watchdog and nothing waits for it, so it can
# neither delay the script nor outlive it. gh starts before fd 9 opens, so it
# holds no copy.
#
# The watchdog removes gh's stderr file, then kills. This shell takes both signs
# together as a cut: status 137 alone could be a kill from elsewhere, and a
# missing file alone a gh that ended by itself just before the KILL. If the file
# cannot be removed, gh is still killed, and the call counts as a failed query.
gh_out=""
gh_cut=0
gh_bounded() {
  local secs=$((deadline - SECONDS)) rc=0
  gh_cut=0
  if [ "$secs" -lt 1 ]; then
    secs=1
  fi
  gh "$@" >"$work_out" 2>"$work_err" &
  child_pid=$!
  exec 9> >(
    exec >/dev/null 2>&1
    if ! read -r -t "$secs"; then
      rm -f "$work_err" || true
      kill -KILL "$child_pid"
    fi
  )
  wait "$child_pid" 2>/dev/null || rc=$?
  release_watchdog
  exec 9>&-
  child_pid=""
  gh_out=$(cat "$work_out")
  if [ "$rc" -eq 137 ] && [ ! -e "$work_err" ]; then
    gh_cut=1
  elif [ "$rc" -ne 0 ] && ! cat "$work_err" >&2 2>/dev/null; then
    # A watchdog that timed out as gh ended, on this call or the one before,
    # removed the file.
    echo "gh exited with status ${rc}; its error text was lost" >&2
  fi
  return "$rc"
}

# A failed query is an error, unless the watchdog cut it at the wait deadline:
# running out of time is the normal end of a wait.
query_failed() {
  if [ "$gh_cut" -eq 1 ]; then
    report gave-up:deadline "${sha}'s coverage baseline still absent after ${max_wait}s; not waiting longer"
    exit 0
  fi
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
  if ! gh_bounded cache list --key "coverage-baseline-${sha}" \
    --limit 1 --json key --jq 'length'; then
    query_failed "the Actions cache"
  fi
  if [ "$gh_out" != "0" ]; then
    report hit "coverage baseline is cached for ${sha} (listed for any ref, so the restore may still miss); not waiting"
    exit 0
  fi
  if ! gh_bounded run list --workflow test.yml --event push \
    --branch main --commit "$sha" --limit 1 --json databaseId,status \
    --jq 'if length == 0 then "none" else "\(.[0].databaseId) \(.[0].status)" end'; then
    query_failed "main's Test run"
  fi
  run_info=$gh_out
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
    # A completed run is judged by its test job too: the job may have saved
    # the baseline a moment before the key is listed.
    case "$run_status" in
      queued | in_progress | waiting | pending | requested | completed) ;;
      *)
        report "gave-up:run-${run_status}" "main's Test run for ${sha} is ${run_status} and left no baseline; not waiting"
        exit 0
        ;;
    esac
    if ! gh_bounded run view "$run_id" --json jobs \
      --jq '[.jobs[] | select(.name == "test")] | if length == 0 then "none" else "\(.[0].status) \(.[0].conclusion)" end'; then
      query_failed "main's test job"
    fi
    job_info=$gh_out
    if [ "$job_info" = none ]; then
      report gave-up:no-test-job "main's Test run for ${sha} has no job named test, so no baseline will be saved; not waiting"
      exit 0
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
  # Background sleep + wait, so a signal ends the wait at once.
  sleep "$nap" &
  child_pid=$!
  wait "$child_pid" || true
  child_pid=""
done
