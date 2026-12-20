"""Tests for ``MpvEngine`` -- the program service's engine over one mpv process."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.mpv.mpv_program_player import MpvProgramPlayer
from punt_vox.daemon.programs.mpv.mpv_supervisor import MpvSupervisor

from .conftest import FakeSleeper

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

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


def test_repr_names_the_supervisor(tmp_path: Path) -> None:
    assert repr(MpvEngine(tmp_path / "mpv.sock", FakeSleeper())).startswith(
        "MpvEngine("
    )


def test_the_production_engine_starts_healthy(tmp_path: Path) -> None:
    assert MpvEngine.production(tmp_path / "mpv.sock").fault is None
