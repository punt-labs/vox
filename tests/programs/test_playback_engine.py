"""Tests for ``PlaybackEngine`` -- the contract the program service plays through."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self

from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.part_location import PartLocation
from punt_vox.daemon.programs.playback_engine import PlaybackEngine
from punt_vox.daemon.programs.service import ProgramService

from .conftest import FakeSleeper, QuietProducer, make_creations, seed_album

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.core.types.programs.playback_position import PlaybackPosition
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.player_directory import PlayerDirectory


class _RecordingEngine:
    """An engine that hands out a real mpv player and records what it was asked."""

    __slots__ = ("_inner", "directories", "runs", "stops")
    _inner: MpvEngine
    directories: list[PlayerDirectory]
    runs: int
    stops: int

    def __new__(cls, socket: Path) -> Self:
        self = super().__new__(cls)
        self._inner = MpvEngine(socket, FakeSleeper())
        self.directories = []
        self.runs = 0
        self.stops = 0
        return self

    def player(self, directory: PlayerDirectory) -> Player:
        self.directories.append(directory)
        return self._inner.player(directory)

    # None is the documented "healthy" contract.
    @property
    def fault(self) -> PlaybackFault | None:
        return None

    # None is the documented "nothing is known" contract.
    def position_for(self, part: Part | None) -> PlaybackPosition | None:
        return self._inner.position_for(part)

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        self._inner.attach_change_signal(changes)

    async def run(self) -> None:
        self.runs += 1

    def begin_stop(self) -> None:
        self.stops += 1


def _service(root: Path, engine: PlaybackEngine) -> ProgramService:
    return ProgramService(
        make_creations(QuietProducer()),
        FilesystemProgramStore(root),
        root,
        FakeSleeper(),
        engine,
    )


def test_the_production_engine_meets_the_contract(tmp_path: Path) -> None:
    engine: PlaybackEngine = MpvEngine.production(tmp_path / "mpv.sock")
    assert engine.fault is None
    assert engine.position_for(None) is None


async def test_the_engine_finds_the_parts_of_what_plays(tmp_path: Path) -> None:
    engine = _RecordingEngine(tmp_path / "mpv.sock")
    locator = seed_album(tmp_path, 1, album_id="a3f1c9")
    service = _service(tmp_path, engine)
    service.replay_album(AlbumId("a3f1c9"))
    await service.run_once()

    (directory,) = engine.directories

    located = directory.locate(Part("a3f1c9/001.mp3", 1))
    assert located == PartLocation(tmp_path / locator, "001.mp3")


async def test_the_service_runs_the_engine_for_its_lifetime(tmp_path: Path) -> None:
    engine = _RecordingEngine(tmp_path / "mpv.sock")
    jobs = _service(tmp_path, engine).lifetime_jobs()
    assert engine.run in jobs
    await engine.run()
    assert engine.runs == 1


def test_the_engine_is_told_that_the_daemon_is_stopping(tmp_path: Path) -> None:
    engine = _RecordingEngine(tmp_path / "mpv.sock")
    _service(tmp_path, engine).begin_stop()
    assert engine.stops == 1
