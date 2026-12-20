"""Tests for ``DaemonLifetime`` -- the run files and tasks that live with voxd."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, final

from starlette.applications import Starlette

from punt_vox.daemon.daemon_lifetime import DaemonLifetime
from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.port_file import PortFile
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.wiring import ProgramSubsystem
from punt_vox.daemon.system_playback_host import SystemPlaybackHost

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.producer import PartSpec


@final
class _NeverProducer:
    """A producer that never delivers; no test here starts a creation."""

    __slots__ = ()

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        """Block forever."""
        await asyncio.Event().wait()
        raise AssertionError  # unreachable -- the await never returns


def _lifetime(tmp_path: Path) -> DaemonLifetime:
    """Build a lifetime over a scratch run dir, with no workers given."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    programs = ProgramSubsystem(
        tmp_path / "programs",
        _NeverProducer(),
        MpvEngine.production(tmp_path / "mpv.sock"),
        DaemonSettings,
    )
    return DaemonLifetime(
        PlaybackQueue(SystemPlaybackHost()), programs, PortFile(run_dir)
    )


def test_publish_advertises_the_bound_port(tmp_path: Path) -> None:
    """publish() writes the port clients read to find the daemon."""
    _lifetime(tmp_path).publish(43210)

    assert (tmp_path / "run" / "serve.port").read_text().strip() == "43210"


async def test_lifespan_without_workers_unpublishes_on_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no worker stack given, the lifespan still runs and clears the port."""
    removed: list[str] = []

    def record_remove(self: PortFile) -> None:
        removed.append("serve.port")

    monkeypatch.setattr(PortFile, "remove", record_remove)
    lifetime = _lifetime(tmp_path)

    async with lifetime.lifespan(Starlette()):
        await asyncio.sleep(0)

    assert removed == ["serve.port"]
