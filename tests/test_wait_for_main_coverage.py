"""Exercise the wait that lets a PR reuse main's coverage baseline.

A PR that reaches its baseline restore while main's Test run for the merge
base is still going used to miss the cache and re-measure the base serially,
which can take over 30 minutes. The wait script holds the restore back
until the baseline's cache entry exists, main's `test` job (the only job that
saves the baseline) stops, or the job's time budget (less the serial
re-measure it must still be able to afford) runs out.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
import yaml
from _host_tools import BASH, PS

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/wait-for-main-coverage.sh"
WORKFLOW = ROOT / ".github/workflows/test.yml"
SHA = "9237f17a3dc045adf8e2ddb2ee83d7d7d95124eb"

RUN_TIMEOUT_S = 60
AMPLE_WAIT_S = 45
"""A wait limit for runs that end on an answer, never on the limit.

Slow `gh` calls on a loaded machine use up a limit of a few seconds before the
queued answers are read, and the script then gives up with exit 0. It stays
under RUN_TIMEOUT_S, so a run that does reach it still prints why it gave up."""


class _FakeGh:
    """A `gh` on PATH: each subcommand pops a queued answer, last one repeats.

    `cache list` answers 0 or 1; `run list` answers "<id> <status>" or "none";
    `run view` answers "<job status> <job conclusion>" for the `test` job.
    `fail` fails every call, after any hang; `fail_on` names one subcommand
    that fails at once.
    """

    def __init__(
        self,
        bin_dir: Path,
        *,
        runs: list[str],
        caches: list[str],
        jobs: list[str] | None = None,
        fail: bool = False,
        fail_on: str = "",
        hang_s: int = 0,
    ) -> None:
        self._log = bin_dir / "calls.log"
        for name, answers in (
            ("runs", runs),
            ("caches", caches),
            ("jobs", jobs or ["in_progress "]),
        ):
            (bin_dir / name).write_text("\n".join(answers) + "\n")
        gh = bin_dir / "gh"
        gh.write_text(
            "#!/usr/bin/env bash\n"
            f'echo "$*" >> "{self._log}"\n'
            + (f"if [ \"$1 $2\" = '{fail_on}' ]; then exit 1; fi\n" if fail_on else "")
            + (f"sleep {hang_s}\n" if hang_s else "")
            + ("exit 1\n" if fail else "")
            + 'case "$1 $2" in\n'
            + "  'cache list') q=caches ;;\n"
            + "  'run list') q=runs ;;\n"
            + "  'run view') q=jobs ;;\n"
            + "  *) exit 2 ;;\n"
            + "esac\n"
            + f'f="{bin_dir}/$q"\n'
            + 'first=$(head -n 1 "$f")\n'
            + 'if [ "$(wc -l < "$f")" -gt 1 ]; then\n'
            + '  tail -n +2 "$f" > "$f.next" && mv "$f.next" "$f"\n'
            + "fi\n"
            + 'echo "$first"\n'
        )
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)

    def calls(self, prefix: str = "") -> list[str]:
        if not self._log.exists():
            return []
        return [c for c in self._log.read_text().splitlines() if c.startswith(prefix)]


def _script_env(
    tmp_path: Path,
    *,
    path: str | None = None,
    summary: bool = True,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """The environment for one script run: ambient minus everything it reads.

    The CI test job exports WAIT_JOB_START (and sets GITHUB_STEP_SUMMARY) for
    its own baseline wait; pytest inherits them. A run must see only what the
    test passes, so every WAIT_* variable and the step summary are dropped.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("WAIT_") and key != "GITHUB_STEP_SUMMARY"
    }
    env["PATH"] = path or f"{tmp_path}:{os.environ['PATH']}"
    if summary:
        env["GITHUB_STEP_SUMMARY"] = str(tmp_path / "summary.md")
    env.update(extra_env or {})
    return env


def _run(
    tmp_path: Path,
    max_wait: int = AMPLE_WAIT_S,
    poll: int = 0,
    extra_env: dict[str, str] | None = None,
    path: str | None = None,
    summary: bool = True,
) -> subprocess.CompletedProcess[str]:
    env = _script_env(tmp_path, path=path, summary=summary, extra_env=extra_env)
    bash = shutil.which("bash", path=env["PATH"]) or "bash"
    return subprocess.run(
        [bash, str(SCRIPT), SHA, str(max_wait), str(poll)],
        capture_output=True,
        text=True,
        env=env,
        timeout=RUN_TIMEOUT_S,
    )


def _summary(tmp_path: Path) -> str:
    path = tmp_path / "summary.md"
    return path.read_text() if path.exists() else ""


@pytest.mark.subprocess
def test_the_jobs_own_wait_variables_do_not_leak_into_a_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What the CI test job exports for its own baseline wait.
    ambient_summary = tmp_path / "ambient-summary.md"
    monkeypatch.setenv("WAIT_JOB_START", "1797131250")
    monkeypatch.setenv("WAIT_NONE_GRACE_S", "999")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(ambient_summary))
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["1"])

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "baseline is cached" in result.stdout
    assert "incomplete job time budget" not in result.stdout
    assert not ambient_summary.exists()


@pytest.mark.subprocess
def test_the_cache_entry_ends_the_wait_even_while_main_is_still_running(
    tmp_path: Path,
) -> None:
    gh = _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0", "0", "1"])

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("cache")) == 3, result.stdout
    assert "baseline is cached" in result.stdout
    assert f"--key coverage-baseline-{SHA}" in gh.calls("cache")[0]
    assert "**hit**" in _summary(tmp_path)
    assert "::warning::" not in result.stdout


@pytest.mark.subprocess
def test_waits_while_main_runs_its_test_job_and_the_cache_is_absent(
    tmp_path: Path,
) -> None:
    gh = _FakeGh(
        tmp_path,
        runs=["77 in_progress"],
        jobs=["queued ", "in_progress ", "in_progress "],
        caches=["0", "0", "0", "1"],
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("run view")) == 3, result.stdout
    assert "waiting for its coverage baseline" in result.stdout
    run_call = gh.calls("run list")[0]
    for flag in (f"--commit {SHA}", "--branch main", "--event push"):
        assert flag in run_call
    assert "run view 77" in gh.calls("run view")[0]


@pytest.mark.subprocess
@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out"])
def test_a_failed_test_job_ends_the_wait_at_once(
    tmp_path: Path, conclusion: str
) -> None:
    # The run is still going (roundtrip, packaging) but the job that saves the
    # baseline is over without success: no baseline will ever appear.
    gh = _FakeGh(
        tmp_path,
        runs=["77 in_progress"],
        jobs=[f"completed {conclusion}"],
        caches=["0"],
    )
    started = time.monotonic()

    result = _run(tmp_path, max_wait=500, poll=100)

    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 10
    assert len(gh.calls("cache")) == 1
    assert len(gh.calls("run list")) == 1
    assert len(gh.calls("run view")) == 1
    assert "::warning::" in result.stdout
    assert conclusion in result.stdout
    assert "gave-up:test-job-" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_successful_test_job_without_the_cache_gives_up_after_the_grace(
    tmp_path: Path,
) -> None:
    gh = _FakeGh(
        tmp_path, runs=["77 in_progress"], jobs=["completed success"], caches=["0"]
    )

    result = _run(tmp_path, extra_env={"WAIT_NONE_GRACE_S": "0"})

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("run view")) == 1
    assert "::warning::" in result.stdout
    assert "gave-up:no-cache-after-success" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_run_that_is_neither_going_nor_completed_gives_up_with_a_warning(
    tmp_path: Path,
) -> None:
    gh = _FakeGh(tmp_path, runs=["77 cancelled"], caches=["0"])

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert gh.calls("run view") == []
    assert "::warning::" in result.stdout
    assert "gave-up:run-cancelled" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_completed_run_whose_test_job_failed_gives_up_at_once(
    tmp_path: Path,
) -> None:
    gh = _FakeGh(
        tmp_path, runs=["77 completed"], jobs=["completed failure"], caches=["0"]
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("run view")) == 1
    assert "gave-up:test-job-failure" in _summary(tmp_path)


@pytest.mark.subprocess
@pytest.mark.parametrize("run", ["77 in_progress", "77 completed"])
def test_a_succeeded_test_job_gets_the_grace_for_the_cache_to_appear(
    tmp_path: Path, run: str
) -> None:
    gh = _FakeGh(
        tmp_path, runs=[run], jobs=["completed success"], caches=["0", "0", "1"]
    )

    result = _run(tmp_path, extra_env={"WAIT_NONE_GRACE_S": str(AMPLE_WAIT_S)})

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("cache")) == 3, result.stdout
    assert "baseline is cached" in result.stdout
    assert "**hit**" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_completed_run_with_a_succeeded_job_and_no_cache_gives_up_after_grace(
    tmp_path: Path,
) -> None:
    _FakeGh(tmp_path, runs=["77 completed"], jobs=["completed success"], caches=["0"])

    result = _run(tmp_path, extra_env={"WAIT_NONE_GRACE_S": "0"})

    assert result.returncode == 0, result.stderr
    assert "gave-up:no-cache-after-success" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_missing_or_renamed_test_job_gives_up_at_once(tmp_path: Path) -> None:
    gh = _FakeGh(tmp_path, runs=["77 in_progress"], jobs=["none"], caches=["0"])
    started = time.monotonic()

    result = _run(tmp_path, max_wait=500, poll=100)

    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 10
    assert len(gh.calls("run view")) == 1
    assert "::warning::" in result.stdout
    assert "gave-up:no-test-job" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_run_not_yet_registered_is_retried_before_giving_up(
    tmp_path: Path,
) -> None:
    gh = _FakeGh(
        tmp_path,
        runs=["none", "none", "77 in_progress"],
        jobs=["in_progress "],
        caches=["0", "0", "0", "1"],
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("run list")) == 3, result.stdout
    assert "baseline is cached" in result.stdout


@pytest.mark.subprocess
def test_no_run_for_the_whole_grace_gives_up_with_a_warning(tmp_path: Path) -> None:
    gh = _FakeGh(tmp_path, runs=["none"], caches=["0"])

    result = _run(tmp_path, extra_env={"WAIT_NONE_GRACE_S": "0"})

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("run list")) == 1
    assert "::warning::" in result.stdout
    assert "gave-up:no-run" in _summary(tmp_path)


@pytest.mark.subprocess
def test_wait_is_bounded(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"])

    result = _run(tmp_path, max_wait=0)

    assert result.returncode == 0, result.stderr
    assert "not waiting longer" in result.stdout
    assert "::warning::" in result.stdout
    assert "gave-up:deadline" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_gh_error_is_a_visible_warning_and_fails_the_step(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"], fail=True)

    result = _run(tmp_path)

    assert result.returncode == 1
    assert "::warning::" in result.stdout
    assert "could not query" in result.stdout
    assert "query-error" in _summary(tmp_path)


@pytest.mark.subprocess
def test_last_sleep_is_cut_to_the_time_left(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"])
    started = time.monotonic()

    result = _run(tmp_path, max_wait=2, poll=40)

    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 15
    assert "not waiting longer" in result.stdout


@pytest.mark.subprocess
def test_a_hung_gh_call_is_cut_at_the_deadline(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"], hang_s=40)
    started = time.monotonic()

    result = _run(tmp_path, max_wait=2, poll=1)

    # Running out of time is the normal end of a wait, not a query error.
    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 15
    assert "could not query" not in result.stdout
    assert "gave-up:deadline" in _summary(tmp_path)


def _tool_path(tmp_path: Path, exclude: tuple[str, ...] = ()) -> str:
    """A PATH holding the fake gh and the tools the script needs, no timeout."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in (
        "bash",
        "env",
        "date",
        "sleep",
        "mktemp",
        "cat",
        "rm",
        "head",
        "tail",
        "wc",
        "mv",
        "kill",
    ):
        found = shutil.which(name)
        if found and name not in exclude and not (tools / name).exists():
            (tools / name).symlink_to(found)
    gh = tmp_path / "gh"
    (tools / "gh").symlink_to(gh)
    assert shutil.which("timeout", path=str(tools)) is None
    assert shutil.which("gtimeout", path=str(tools)) is None
    return str(tools)


@pytest.mark.subprocess
def test_works_without_a_timeout_binary(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0", "1"])

    result = _run(tmp_path, path=_tool_path(tmp_path))

    assert result.returncode == 0, result.stderr
    assert "baseline is cached" in result.stdout


@pytest.mark.subprocess
def test_a_hung_gh_is_cut_without_a_timeout_binary(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"], hang_s=40)
    started = time.monotonic()

    result = _run(tmp_path, max_wait=2, poll=1, path=_tool_path(tmp_path))

    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 15
    assert "gave-up:deadline" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_missing_mktemp_is_reported_not_silent(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["1"])

    result = _run(tmp_path, path=_tool_path(tmp_path, exclude=("mktemp",)))

    assert result.returncode == 1
    assert "::warning::" in result.stdout
    assert "could not create temporary files" in result.stdout
    assert "query-error" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_hit_says_the_restore_may_still_miss(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["1"])

    result = _run(tmp_path)

    assert "restore may still miss" in result.stdout


@pytest.mark.subprocess
def test_an_unset_step_summary_does_not_fail_a_hit(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["1"])

    result = _run(tmp_path, summary=False)

    assert result.returncode == 0, result.stderr
    assert "baseline is cached" in result.stdout


@pytest.mark.subprocess
def test_an_unwritable_step_summary_warns_and_does_not_fail_a_hit(
    tmp_path: Path,
) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["1"])
    missing = tmp_path / "no-such-dir" / "summary.md"

    result = _run(tmp_path, extra_env={"GITHUB_STEP_SUMMARY": str(missing)})

    assert result.returncode == 0, result.stderr
    assert "baseline is cached" in result.stdout
    assert "::warning::could not write step summary" in result.stdout


def _leftovers(pgid: int) -> list[str]:
    """Command lines of the processes still in process group `pgid`."""
    ps = subprocess.run(
        [PS, "-ww", "-eo", "pgid=,args="], capture_output=True, text=True, check=True
    ).stdout
    found: list[str] = []
    for line in ps.splitlines():
        group, _, args = line.strip().partition(" ")
        if group == str(pgid):
            found.append(args.strip())
    return found


@pytest.mark.subprocess
def test_leftovers_are_listed_in_full_on_a_narrow_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # ps cuts its lines at COLUMNS, even into a pipe. A cut line hides a
    # process from a search by name. The padding outruns the width on any host.
    monkeypatch.setenv("COLUMNS", "80")
    with subprocess.Popen(
        [BASH, "-s", "x" * 200, "last-argument"],
        stdin=subprocess.PIPE,
        start_new_session=True,
    ) as proc:  # leaving the block closes stdin, which ends bash
        listed = _leftovers(proc.pid)

    assert len(listed) == 1
    assert listed[0].endswith("last-argument")


@pytest.mark.subprocess
def test_the_watchdog_is_gone_when_the_call_finishes_first(
    tmp_path: Path,
) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["1"])
    env = _script_env(tmp_path)
    # Its own session: the script and everything it starts share one process
    # group whose id is the script's pid, so only our own processes are seen.
    proc = subprocess.Popen(
        [BASH, str(SCRIPT), SHA, "3571", "1"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=30)
        time.sleep(0.5)
        leftovers = _leftovers(proc.pid)
    finally:
        # Signals only the group this test started.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)

    assert proc.returncode == 0, stderr
    assert "baseline is cached" in stdout
    assert leftovers == []


@pytest.mark.subprocess
def test_a_lost_signal_never_delays_a_finished_call(tmp_path: Path) -> None:
    # bash can lose a TERM that lands on a subshell it has just forked. Here
    # every signal that can be lost is: only KILL, which cannot be, arrives.
    gh = _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0", "1"])
    lossy = tmp_path / "lossy-kill.sh"
    lossy.write_text(
        'kill() { if [ "$1" = -KILL ]; then builtin kill "$@"; fi; return 0; }\n'
    )

    result = _run(tmp_path, extra_env={"BASH_ENV": str(lossy)})

    assert result.returncode == 0, result.stderr
    assert "baseline is cached" in result.stdout, result.stdout
    assert len(gh.calls("cache")) == 2


def _until(condition: Callable[[], bool], within_s: float = 20) -> bool:
    """Poll `condition`; whether it came true in time."""
    give_up = time.monotonic() + within_s
    while not condition():
        if time.monotonic() > give_up:
            return False
        time.sleep(0.05)
    return True


@pytest.mark.subprocess
def test_a_hung_gh_is_cut_and_reported_whatever_the_clock_says(
    tmp_path: Path,
) -> None:
    # Unsetting SECONDS makes it a plain variable, so the script's clock never
    # reaches the deadline, as when the wall clock steps back during the wait.
    # A gh that is never cut wakes up and answers that the baseline is cached.
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["1"], hang_s=40)
    stopped = tmp_path / "stopped-clock.sh"
    stopped.write_text("unset SECONDS\nSECONDS=0\n")

    result = _run(tmp_path, max_wait=2, extra_env={"BASH_ENV": str(stopped)})

    assert result.returncode == 0, result.stdout
    assert "gave-up:deadline" in _summary(tmp_path), result.stdout
    assert "could not query" not in result.stdout


@pytest.mark.subprocess
def test_killing_the_script_leaves_no_gh_running(tmp_path: Path) -> None:
    gh = _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"], hang_s=40)
    proc = subprocess.Popen(
        [BASH, str(SCRIPT), SHA, "3571", "1"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=_script_env(tmp_path),
        start_new_session=True,
    )

    def running(name: str) -> int:
        return sum(name in args for args in _leftovers(proc.pid))

    try:
        # gh has started, and beside the script its forked watchdog.
        assert _until(lambda: bool(gh.calls()) and running(SCRIPT.name) == 2)
        proc.kill()
        proc.wait(timeout=30)
        assert _until(lambda: running(f"{tmp_path}/gh") == 0)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


@pytest.mark.subprocess
def test_a_gh_that_ended_by_itself_is_never_killed(tmp_path: Path) -> None:
    # Its process id is already reaped and may belong to another process. The
    # watchdog's clock is put past the deadline, where a late answer leaves it.
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["1"])
    log = tmp_path / "watchdog.log"
    late = tmp_path / "late-clock.sh"
    late.write_text(
        f"kill() {{ echo \"kill $*\" >>'{log}'; }}\n"
        "read() {\n"
        f"  trap \"echo ended >>'{log}'\" EXIT\n"
        "  local rc=0\n"
        '  builtin read "$@" || rc=$?\n'
        "  SECONDS=$((SECONDS + 1000))\n"
        "  return $rc\n"
        "}\n"
    )

    result = _run(tmp_path, extra_env={"BASH_ENV": str(late)})

    assert "baseline is cached" in result.stdout, result.stderr
    assert _until(lambda: log.exists() and "ended" in log.read_text())
    assert log.read_text() == "ended\n"


def _hold_the_gap(tmp_path: Path) -> dict[str, str]:
    """Hold the watchdog between its `rm` and its KILL until gh has ended.

    The KILL is dropped: gh's process id is reaped by then.
    """
    held = tmp_path / "held-gap.sh"
    held.write_text(
        "kill() { :; }\n"
        "rm() {\n"
        '  command rm "$@"\n'
        '  while builtin kill -0 "${child_pid:-}" 2>/dev/null; do sleep 0.05; done\n'
        "}\n"
    )
    return {"BASH_ENV": str(held)}


@pytest.mark.subprocess
def test_a_gh_failing_by_itself_as_time_runs_out_is_a_query_error(
    tmp_path: Path,
) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"], hang_s=3, fail=True)

    result = _run(tmp_path, max_wait=1, extra_env=_hold_the_gap(tmp_path))

    assert result.returncode == 1, result.stdout
    assert "query-error" in _summary(tmp_path)
    assert result.stderr == "gh exited with status 1; its error text was lost\n"


@pytest.mark.subprocess
def test_a_gh_answering_as_time_runs_out_does_not_excuse_a_later_failure(
    tmp_path: Path,
) -> None:
    _FakeGh(
        tmp_path,
        runs=["77 in_progress"],
        caches=["0"],
        hang_s=3,
        fail_on="run list",
    )

    result = _run(tmp_path, max_wait=1, extra_env=_hold_the_gap(tmp_path))

    assert result.returncode == 1, result.stdout
    assert "query-error" in _summary(tmp_path)


@pytest.mark.subprocess
def test_a_hung_gh_is_cut_even_when_rm_fails(tmp_path: Path) -> None:
    # A gh that is never cut wakes up and answers that the baseline is cached.
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["1"], hang_s=40)
    broken = tmp_path / "broken-rm.sh"
    broken.write_text("rm() { return 1; }\n")

    result = _run(
        tmp_path,
        max_wait=2,
        extra_env={"BASH_ENV": str(broken), "TMPDIR": str(tmp_path)},
    )

    assert "baseline is cached" not in result.stdout


@pytest.mark.subprocess
def test_sigterm_reports_interrupted_and_cleans_up(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"], hang_s=40)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    env = _script_env(tmp_path, extra_env={"TMPDIR": str(scratch)})

    proc = subprocess.Popen(
        [BASH, str(SCRIPT), SHA, "100", "1"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    time.sleep(1.5)
    proc.send_signal(signal.SIGTERM)
    stdout, _ = proc.communicate(timeout=15)

    assert proc.returncode == 143
    assert "::warning::" in stdout
    assert "interrupted" in stdout
    assert "interrupted" in _summary(tmp_path)
    assert list(scratch.iterdir()) == []


def _budget_env(elapsed_s: int, limit_s: int, reserve_s: int) -> dict[str, str]:
    return {
        "WAIT_JOB_START": str(int(time.time()) - elapsed_s),
        "WAIT_JOB_LIMIT_S": str(limit_s),
        "WAIT_RESERVE_S": str(reserve_s),
    }


@pytest.mark.subprocess
def test_wait_is_capped_by_the_job_time_left_after_the_fallback_reserve(
    tmp_path: Path,
) -> None:
    # 2400 s limit, 2380 s used, 17 s reserved for the re-measure: 3 s to wait.
    _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"])
    started = time.monotonic()

    result = _run(
        tmp_path, max_wait=900, poll=40, extra_env=_budget_env(2380, 2400, 17)
    )

    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 15
    assert "not waiting longer" in result.stdout


@pytest.mark.subprocess
def test_no_wait_when_the_job_cannot_afford_the_fallback(tmp_path: Path) -> None:
    gh = _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"])

    result = _run(tmp_path, extra_env=_budget_env(1500, 2400, 960))

    assert result.returncode == 0, result.stderr
    assert gh.calls() == []
    assert "no time budget left" in result.stdout
    assert "::warning::" in result.stdout
    assert "no-budget" in _summary(tmp_path)


@pytest.mark.subprocess
@pytest.mark.parametrize(
    "present",
    [
        ("WAIT_JOB_START",),
        ("WAIT_JOB_LIMIT_S",),
        ("WAIT_RESERVE_S",),
        ("WAIT_JOB_START", "WAIT_JOB_LIMIT_S"),
        ("WAIT_JOB_LIMIT_S", "WAIT_RESERVE_S"),
    ],
)
def test_a_partial_budget_configuration_is_refused_not_ignored(
    tmp_path: Path, present: tuple[str, ...]
) -> None:
    gh = _FakeGh(tmp_path, runs=["77 in_progress"], caches=["0"])
    full = _budget_env(0, 2400, 960)

    result = _run(tmp_path, extra_env={k: full[k] for k in present})

    assert result.returncode == 0, result.stderr
    assert gh.calls() == []
    assert "::warning::" in result.stdout
    assert "incomplete job time budget" in result.stdout
    assert "no-budget" in _summary(tmp_path)


type _Step = dict[str, str | int | bool | dict[str, str]]


def _workflow() -> dict[str, object]:
    return cast("dict[str, object]", yaml.safe_load(WORKFLOW.read_text()))


def _test_job() -> dict[str, object]:
    jobs = cast("dict[str, dict[str, object]]", _workflow()["jobs"])
    return jobs["test"]


def _steps() -> list[_Step]:
    return cast("list[_Step]", _test_job()["steps"])


def _step(name: str) -> _Step:
    return next(s for s in _steps() if s.get("name") == name)


def test_workflow_waits_before_restoring_the_baseline() -> None:
    names = [str(step.get("name", "")) for step in _steps()]
    wait = names.index("Wait for main's coverage baseline")
    restore = names.index("Restore exact merge-base coverage")
    measure = names.index("Measure PR merge base with the same coverage harness")

    assert wait < restore < measure


def test_workflow_wait_step_is_best_effort_and_bounded() -> None:
    step = _step("Wait for main's coverage baseline")
    timeout = step["timeout-minutes"]

    assert step["continue-on-error"] is True
    assert isinstance(timeout, int)
    assert timeout >= 15
    assert "wait-for-main-coverage.sh" in str(step["run"])
    assert step["if"] == _step("Restore exact merge-base coverage")["if"]


def test_workflow_budgets_the_wait_from_the_jobs_own_start() -> None:
    first = _steps()[0]
    env = cast("dict[str, str]", _step("Wait for main's coverage baseline")["env"])
    job_timeout = cast("int", _test_job()["timeout-minutes"])

    assert first["name"] == "Record job start"
    assert "WAIT_JOB_START" in str(first["run"])
    assert "GITHUB_ENV" in str(first["run"])
    assert int(env["WAIT_JOB_LIMIT_S"]) == job_timeout * 60
    assert int(env["WAIT_RESERVE_S"]) >= 2100  # 33 min to measure main, 2 to publish


def test_actions_read_is_granted_to_the_test_job_only() -> None:
    workflow = _workflow()
    top = cast("dict[str, str]", workflow["permissions"])
    jobs = cast("dict[str, dict[str, object]]", workflow["jobs"])
    job = cast("dict[str, str]", jobs["test"]["permissions"])

    assert "actions" not in top
    assert job == {"contents": "read", "actions": "read"}
    for name, other in jobs.items():
        if name != "test":
            assert "permissions" not in other
