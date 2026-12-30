"""Tests for ``MpvEngine`` -- the program service's engine over one mpv process."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, cast, final

from punt_vox.core.types.programs.mpv_event import MpvResponse
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.mpv.mpv_program_player import MpvProgramPlayer
from punt_vox.daemon.programs.mpv.mpv_supervisor import MpvSupervisor
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.part_location import PartLocation

from .conftest import FakeSleeper

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest

    from punt_vox.core.types.programs.mpv_event import EndFileReason, MpvCommand
    from punt_vox.daemon.programs.player_directory import PlayerDirectory


def test_an_unstarted_engine_is_healthy(tmp_path: Path) -> None:
    assert MpvEngine(tmp_path / "mpv.sock", FakeSleeper()).fault is None


def test_the_player_drives_the_engine_process(tmp_path: Path) -> None:
    directory = cast("PlayerDirectory", object())
    player = MpvEngine(tmp_path / "mpv.sock", FakeSleeper()).player(directory)
    assert isinstance(player, MpvProgramPlayer)


async def test_run_supervises_the_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[MpvSupervisor] = []

    async def supervise(supervisor: MpvSupervisor) -> None:
        ran.append(supervisor)

    monkeypatch.setattr(MpvSupervisor, "run", supervise)
    await MpvEngine(tmp_path / "mpv.sock", FakeSleeper()).run()
    assert len(ran) == 1


@final
class _Heard(asyncio.Event):
    """Set when the change signal fires."""

    def notify_changed(self) -> None:
        self.set()


@final
class _Album:
    """A directory that locates every part in one album."""

    __slots__ = ("_root",)
    _root: Path

    def __new__(cls, root: Path) -> Self:
        self = super().__new__(cls)
        self._root = root
        return self

    def locate(self, part: Part) -> PartLocation:
        return PartLocation(self._root, part.identity)


@final
class _PlayingMpv:
    """A connection whose mpv plays, one second in, whatever it is given."""

    __slots__ = ()

    is_ready = True

    def watch(self, on_motion: Callable[[], None]) -> None: ...

    def write_command(self, command: MpvCommand) -> None: ...

    def arm_ended(self) -> asyncio.Future[EndFileReason]:
        return asyncio.get_running_loop().create_future()

    async def request(self, command: MpvCommand) -> MpvResponse:
        idle = command.args[1] == "core-idle"
        playing = command.args[1] == "playlist-playing-pos"
        return MpvResponse(1, "success", False if idle else 0 if playing else 1.0)


async def test_a_measured_position_fires_the_change_signal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def park(supervisor: MpvSupervisor) -> None:
        await asyncio.Event().wait()

    def connected(supervisor: MpvSupervisor) -> _PlayingMpv:
        return _PlayingMpv()

    monkeypatch.setattr(MpvSupervisor, "run", park)
    monkeypatch.setattr(MpvSupervisor, "current_client", connected)
    album = tmp_path / "album"
    album.mkdir()
    (album / "1.mp3").write_bytes(b"audio")
    part = Part("1.mp3", 1)
    engine = MpvEngine(tmp_path / "mpv.sock", FakeSleeper())
    heard = _Heard()
    changes = ChangeSignal()
    changes.subscribe(heard)
    engine.attach_change_signal(changes)
    task = asyncio.create_task(engine.run())
    await engine.player(_Album(album)).play(part, paused=False, speed=1.0)
    try:
        await asyncio.wait_for(heard.wait(), 2)
        position = engine.position_for(part)
        assert position is not None
        assert position.elapsed_ms == 1_000
    finally:
        task.cancel()
        await asyncio.wait({task})


def test_repr_names_the_supervisor(tmp_path: Path) -> None:
    assert repr(MpvEngine(tmp_path / "mpv.sock", FakeSleeper())).startswith(
        "MpvEngine("
    )


def test_the_production_engine_starts_healthy(tmp_path: Path) -> None:
    assert MpvEngine.production(tmp_path / "mpv.sock").fault is None
