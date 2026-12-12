"""The orphan-session cleanup finishes when tmux answers slowly."""

from __future__ import annotations

import os
import stat
import sys
from typing import TYPE_CHECKING, Self, final
from uuid import uuid4

from punt_vox.voxd.hook_context_store import HookContextStore
from punt_vox.voxd.workers.records import WorkerRecords
from punt_vox.voxd.workers.startup import WorkerStartup
from punt_vox.voxd.workers.tmux import TmuxWorkerProvider

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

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
        self._bin.mkdir()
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


def test_orphan_is_reaped_when_every_tmux_answer_takes_a_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = WorkerRecords(tmp_path / "workers")
    worker = str(uuid4())
    handle = f"vox-worker-{worker}"
    tmux = _SlowTmux(
        tmp_path,
        delay_s=1.0,
        handle=handle,
        owner=f"VOX_WORKER_OWNER={records.namespace}:{worker}",
    )
    tmux.on_path(monkeypatch)

    started = WorkerStartup.run(records, HookContextStore(), TmuxWorkerProvider())

    assert tmux.killed() == [f"={handle}"]
    assert started.cleanup.finished()
