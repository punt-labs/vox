"""Exercise the wait that lets a PR reuse main's coverage baseline.

A PR that reaches its baseline restore while main's Test run for the merge
base is still going used to miss the cache and re-measure the base serially,
which outran the 40-minute job limit. The wait script holds the restore back
until main's run finishes.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import cast

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/wait-for-main-coverage.sh"
WORKFLOW = ROOT / ".github/workflows/test.yml"
SHA = "9237f17a3dc045adf8e2ddb2ee83d7d7d95124eb"


def _fake_gh(bin_dir: Path, statuses: list[str], fail: bool = False) -> Path:
    """Install a `gh` that prints one status per call, then repeats the last."""
    log = bin_dir / "calls.log"
    queue = bin_dir / "statuses"
    queue.write_text("\n".join(statuses) + "\n")
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$*" >> "{log}"\n'
        + ("exit 1\n" if fail else "")
        + f'first=$(head -n 1 "{queue}")\n'
        + f'if [ "$(wc -l < "{queue}")" -gt 1 ]; then\n'
        + f'  tail -n +2 "{queue}" > "{queue}.next" && mv "{queue}.next" "{queue}"\n'
        + "fi\n"
        + 'echo "$first"\n'
    )
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    return log


def _run(
    tmp_path: Path, max_wait: int = 5, poll: int = 0
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    return subprocess.run(
        [str(SCRIPT), SHA, str(max_wait), str(poll)],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


@pytest.mark.subprocess
def test_waits_while_main_run_is_in_progress_then_stops(tmp_path: Path) -> None:
    log = _fake_gh(tmp_path, ["in_progress", "in_progress", "completed"])

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(log.read_text().splitlines()) == 3
    assert "waiting for its coverage baseline" in result.stdout
    assert "completed; not waiting" in result.stdout
    assert f"--commit {SHA}" in log.read_text()
    assert "--branch main" in log.read_text()
    assert "--event push" in log.read_text()


@pytest.mark.subprocess
@pytest.mark.parametrize("status", ["completed", "none"])
def test_does_not_wait_when_no_run_is_in_progress(tmp_path: Path, status: str) -> None:
    log = _fake_gh(tmp_path, [status])

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(log.read_text().splitlines()) == 1


@pytest.mark.subprocess
def test_wait_is_bounded(tmp_path: Path) -> None:
    _fake_gh(tmp_path, ["in_progress"])

    result = _run(tmp_path, max_wait=0)

    assert result.returncode == 0, result.stderr
    assert "not waiting longer" in result.stdout + result.stderr


@pytest.mark.subprocess
def test_gh_failure_falls_back_without_failing(tmp_path: Path) -> None:
    _fake_gh(tmp_path, ["in_progress"], fail=True)

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "could not query" in result.stdout + result.stderr


type _Step = dict[str, str | int | bool]


def _steps() -> list[_Step]:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    return cast("list[_Step]", workflow["jobs"]["test"]["steps"])


def test_workflow_waits_before_restoring_the_baseline() -> None:
    names = [str(step.get("name", "")) for step in _steps()]
    wait = names.index("Wait for main's coverage baseline")
    restore = names.index("Restore exact merge-base coverage")
    measure = names.index("Measure PR merge base with the same coverage harness")

    assert wait < restore < measure


def _step(name: str) -> _Step:
    return next(s for s in _steps() if s.get("name") == name)


def test_workflow_wait_step_is_best_effort_and_bounded() -> None:
    step = _step("Wait for main's coverage baseline")
    timeout = step["timeout-minutes"]

    assert step["continue-on-error"] is True
    assert isinstance(timeout, int)
    assert timeout >= 15
    assert "wait-for-main-coverage.sh" in str(step["run"])
    assert step["if"] == _step("Restore exact merge-base coverage")["if"]


def test_workflow_can_read_actions() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    permissions = cast("dict[str, str]", workflow["permissions"])

    assert permissions["actions"] == "read"
