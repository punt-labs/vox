"""Exercise the wait that lets a PR reuse main's coverage baseline.

A PR that reaches its baseline restore while main's Test run for the merge
base is still going used to miss the cache and re-measure the base serially,
which outran the 40-minute job limit. The wait script holds the restore back
until the baseline's cache entry exists, main's run stops, or the job's time
budget (less the serial re-measure it must still be able to afford) runs out.
"""

from __future__ import annotations

import os
import stat
import subprocess
import time
from pathlib import Path
from typing import cast

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/wait-for-main-coverage.sh"
WORKFLOW = ROOT / ".github/workflows/test.yml"
SHA = "9237f17a3dc045adf8e2ddb2ee83d7d7d95124eb"


class _FakeGh:
    """A `gh` on PATH: `cache list` and `run list` each pop a queued answer."""

    def __init__(
        self,
        bin_dir: Path,
        *,
        runs: list[str],
        caches: list[str],
        fail: bool = False,
        hang_s: int = 0,
    ) -> None:
        self._dir = bin_dir
        self._log = bin_dir / "calls.log"
        (bin_dir / "runs").write_text("\n".join(runs) + "\n")
        (bin_dir / "caches").write_text("\n".join(caches) + "\n")
        gh = bin_dir / "gh"
        gh.write_text(
            "#!/usr/bin/env bash\n"
            f'echo "$*" >> "{self._log}"\n'
            + ("exit 1\n" if fail else "")
            + (f"sleep {hang_s}\n" if hang_s else "")
            + 'case "$1" in cache) q=caches ;; run) q=runs ;; *) exit 2 ;; esac\n'
            + f'f="{bin_dir}/$q"\n'
            + 'first=$(head -n 1 "$f")\n'
            + 'if [ "$(wc -l < "$f")" -gt 1 ]; then\n'
            + '  tail -n +2 "$f" > "$f.next" && mv "$f.next" "$f"\n'
            + "fi\n"
            + 'echo "$first"\n'
        )
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)

    def calls(self, kind: str | None = None) -> list[str]:
        if not self._log.exists():
            return []
        lines = self._log.read_text().splitlines()
        return [c for c in lines if kind is None or c.startswith(kind)]


def _run(
    tmp_path: Path,
    max_wait: int = 5,
    poll: int = 0,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    env.update(extra_env or {})
    return subprocess.run(
        [str(SCRIPT), SHA, str(max_wait), str(poll)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


@pytest.mark.subprocess
def test_the_cache_entry_ends_the_wait_even_while_main_is_still_running(
    tmp_path: Path,
) -> None:
    gh = _FakeGh(tmp_path, runs=["in_progress"], caches=["0", "0", "1"])

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("cache")) == 3
    assert "baseline is cached" in result.stdout
    assert f"--key coverage-baseline-{SHA}" in gh.calls("cache")[0]


@pytest.mark.subprocess
def test_waits_while_main_runs_and_the_cache_is_absent(tmp_path: Path) -> None:
    gh = _FakeGh(
        tmp_path, runs=["in_progress", "in_progress", "completed"], caches=["0"]
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("run")) == 3
    assert "waiting for its coverage baseline" in result.stdout
    assert "completed; not waiting" in result.stdout
    run_call = gh.calls("run")[0]
    for flag in (f"--commit {SHA}", "--branch main", "--event push"):
        assert flag in run_call


@pytest.mark.subprocess
@pytest.mark.parametrize("status", ["completed", "none"])
def test_does_not_wait_when_no_run_is_in_progress(tmp_path: Path, status: str) -> None:
    gh = _FakeGh(tmp_path, runs=[status], caches=["0"])

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(gh.calls("run")) == 1


@pytest.mark.subprocess
def test_wait_is_bounded(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["in_progress"], caches=["0"])

    result = _run(tmp_path, max_wait=0)

    assert result.returncode == 0, result.stderr
    assert "not waiting longer" in result.stdout + result.stderr


@pytest.mark.subprocess
def test_gh_failure_falls_back_without_failing(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["in_progress"], caches=["0"], fail=True)

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "could not query" in result.stdout + result.stderr


@pytest.mark.subprocess
def test_last_sleep_is_cut_to_the_time_left(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["in_progress"], caches=["0"])
    started = time.monotonic()

    result = _run(tmp_path, max_wait=2, poll=40)

    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 15
    assert "not waiting longer" in result.stdout + result.stderr


@pytest.mark.subprocess
def test_a_hung_gh_call_is_cut_at_the_deadline(tmp_path: Path) -> None:
    _FakeGh(tmp_path, runs=["in_progress"], caches=["0"], hang_s=40)
    started = time.monotonic()

    result = _run(tmp_path, max_wait=2, poll=1)

    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 15
    assert "could not query" in result.stdout + result.stderr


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
    _FakeGh(tmp_path, runs=["in_progress"], caches=["0"])
    started = time.monotonic()

    result = _run(
        tmp_path, max_wait=900, poll=40, extra_env=_budget_env(2380, 2400, 17)
    )

    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 15
    assert "not waiting longer" in result.stdout + result.stderr


@pytest.mark.subprocess
def test_no_wait_when_the_job_cannot_afford_the_fallback(tmp_path: Path) -> None:
    gh = _FakeGh(tmp_path, runs=["in_progress"], caches=["0"])

    result = _run(tmp_path, extra_env=_budget_env(1500, 2400, 960))

    assert result.returncode == 0, result.stderr
    assert gh.calls() == []
    assert "no time budget left" in result.stdout + result.stderr


type _Step = dict[str, str | int | bool | dict[str, str]]


def _workflow() -> dict[str, object]:
    return cast("dict[str, object]", yaml.safe_load(WORKFLOW.read_text()))


def _steps() -> list[_Step]:
    jobs = cast("dict[str, dict[str, object]]", _workflow()["jobs"])
    return cast("list[_Step]", jobs["test"]["steps"])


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

    assert first["name"] == "Record job start"
    assert "WAIT_JOB_START" in str(first["run"])
    assert "GITHUB_ENV" in str(first["run"])
    assert env["WAIT_JOB_LIMIT_S"] == "2400"
    assert int(env["WAIT_RESERVE_S"]) >= 840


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
