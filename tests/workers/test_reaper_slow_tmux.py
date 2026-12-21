"""The orphan-session cleanup finishes when tmux answers slowly.

These run a real executable named tmux, so they belong to the subprocess tier.
"""

from __future__ import annotations

import os
import stat
import sys
import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Self, final
from unittest.mock import patch
from uuid import uuid4

import pytest
from test_workers import FakeWorkerProvider, _registry

from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.hook_sessions import HookContextStore
from punt_vox.daemon.workers import startup_probes
from punt_vox.daemon.workers.records import WorkerRecords
from punt_vox.daemon.workers.start_request import WorkerStart
from punt_vox.daemon.workers.startup import WorkerStartup
from punt_vox.daemon.workers.startup_probes import StartupProbes
from punt_vox.daemon.workers.tmux import TmuxWorkerProvider

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.subprocess

_SCRIPT = """#!{python}
import pathlib
import sys
import time

here = pathlib.Path(sys.argv[0]).resolve().parent
time.sleep(float((here / "delay").read_text()))
command = sys.argv[5]
if command == "list-sessions":
    print((here / "session").read_text())
elif command == "show-environment":
    print((here / "owner").read_text())
elif command == "display-message":
    print(2**31 - 1)
elif command == "kill-session":
    with (here / "killed").open("a") as killed:
        killed.write(sys.argv[7] + "\\n")
"""


@final
class _SlowTmux:
    """A real executable named tmux that holds every answer for ``delay_s``."""

    __slots__ = ("_bin", "_handle")
    _bin: Path
    _handle: str

    def __new__(cls, root: Path, *, delay_s: float, handle: str, owner: str) -> Self:
        self = super().__new__(cls)
        self._bin = root / "bin"
        self._handle = handle
        self._bin.mkdir(parents=True)
        script = self._bin / "tmux"
        script.write_text(_SCRIPT.format(python=sys.executable))
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        (self._bin / "delay").write_text(str(delay_s))
        (self._bin / "session").write_text(handle)
        (self._bin / "owner").write_text(owner)
        return self

    def on_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", f"{self._bin}{os.pathsep}{os.environ['PATH']}")

    def killed(self) -> list[str]:
        marker = self._bin / "killed"
        return marker.read_text().split() if marker.exists() else []


_ANSWER_S = 0.5
# The budget test keeps the production cleanup budget, which is below the stall
# of the recorded-worker probes, so it needs answers quick enough to fit it.
_QUICK_ANSWER_S = 0.05
_STALL_S = 10.0
# What the production per-command limit must leave above a half-second answer.
_MARGIN_S = 0.1
# Time a loaded runner may spend starting the fake tmux (fork, exec, the
# interpreter) before it reaches its sleep. The limits are measured against
# wall time, so the tests add this on top of the production values instead of
# racing the scheduler for the 0.18 s the production limit leaves.
_STARTUP_ALLOWANCE_S = 10.0


@pytest.fixture
def wide_command_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Widen the per-command limit by what starting a process can cost under load.

    Production keeps its limits: a real tmux answers in 143 ms at p99 under
    load 86, and only this Python fake pays interpreter start-up.
    """
    monkeypatch.setattr(
        startup_probes, "_COMMAND_S", StartupProbes.COMMAND_S + _STARTUP_ALLOWANCE_S
    )


@pytest.fixture
def loaded_runner_limits(
    wide_command_limit: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also give every cleanup command its full widened share of the budget."""
    steps = round(StartupProbes.CLEANUP_BUDGET_S / StartupProbes.COMMAND_S)
    monkeypatch.setattr(
        StartupProbes,
        "CLEANUP_BUDGET_S",
        steps * (StartupProbes.COMMAND_S + _STARTUP_ALLOWANCE_S),
    )


def test_production_command_limit_admits_a_half_second_answer() -> None:
    limit = StartupProbes.run(
        lambda: StartupProbes.timeout(WorkerDeadlines.PROVIDER_START),
        StartupProbes.CLEANUP_BUDGET_S,
    )
    assert limit >= _ANSWER_S + _MARGIN_S


@pytest.mark.usefixtures("loaded_runner_limits")
def test_orphan_is_reaped_when_every_tmux_answer_takes_half_a_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    worker = str(uuid4())
    handle = f"vox-worker-{worker}"
    tmux = _SlowTmux(
        tmp_path,
        delay_s=_ANSWER_S,
        handle=handle,
        owner=f"VOX_WORKER_OWNER={records.namespace}:{worker}",
    )
    tmux.on_path(monkeypatch)

    started = WorkerStartup.run(records, HookContextStore(), TmuxWorkerProvider())

    assert tmux.killed() == [f"={handle}"]
    assert started.cleanup.finished()


@pytest.mark.usefixtures("wide_command_limit")
def test_probing_recorded_workers_cannot_use_up_the_cleanup_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert StartupProbes.CLEANUP_BUDGET_S < _STALL_S
    registry = _registry(tmp_path, FakeWorkerProvider())
    records = WorkerRecords(tmp_path / "workers")
    for task in ("one", "two"):
        worker = registry.start(
            WorkerStart(task, str(tmp_path), provider="fake", harness="test")
        )
        records.save(replace(worker, provider="tmux"))
    orphan = str(uuid4())
    handle = f"vox-worker-{orphan}"
    tmux = _SlowTmux(
        tmp_path / "fake",
        delay_s=_QUICK_ANSWER_S,
        handle=handle,
        owner=f"VOX_WORKER_OWNER={records.namespace}:{orphan}",
    )
    tmux.on_path(monkeypatch)
    release = threading.Event()

    def stalled(_handle: str) -> bool:
        release.wait(_STALL_S)
        return False

    with patch.object(TmuxWorkerProvider, "status", side_effect=stalled):
        try:
            started = WorkerStartup.run(
                records, HookContextStore(), TmuxWorkerProvider()
            )
        finally:
            release.set()

    assert tmux.killed() == [f"={handle}"]
    assert started.cleanup.finished()
