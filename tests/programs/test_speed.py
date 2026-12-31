"""The speed a program is loaded and played at, and what a change of it reaches."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.settings_file import SettingsFile

from ._held_clock import run_ready_tasks as _settle
from ._live_service import QuickSleeper, live_service, settle
from .conftest import seed_album
from .test_position_reader import _FIRST, _follow, _Mpv, _shown, reader

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.mpv.position_reader import PositionReader

__all__ = ["reader"]

_ALBUM = AlbumId("a3f1c9")
_BOOK = AlbumId("b00c01")


async def test_a_change_reaches_what_plays_and_every_later_part(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2)
    async with live_service(tmp_path, QuickSleeper()) as (service, player):
        service.replay_album(_ALBUM)
        await settle()
        service.set_speed(Format.PLAYLIST, 1.25)
        player.handles[-1].finish()
        await settle()
        assert player.speeds == [1.0, 1.25, 1.25]


async def test_each_kind_plays_at_its_own_speed(tmp_path: Path) -> None:
    seed_album(tmp_path, 1)
    seed_album(tmp_path, 1, album_id=_BOOK.value, fmt=Format.AUDIOBOOK)
    async with live_service(tmp_path, QuickSleeper()) as (service, player):
        service.set_speed(Format.AUDIOBOOK, 1.5)
        service.replay_album(_ALBUM)
        await settle()
        service.replay_album(_BOOK)
        await settle()
        assert player.speeds == [1.0, 1.5]


async def test_another_kind_or_setting_leaves_the_player_alone(tmp_path: Path) -> None:
    seed_album(tmp_path, 1)
    async with live_service(tmp_path, QuickSleeper()) as (service, player):
        service.replay_album(_ALBUM)
        await settle()
        service.set_speed(Format.AUDIOBOOK, 1.5)
        service.set_shuffle(Format.PLAYLIST, on=True)
        assert player.speeds == [1.0]


async def test_a_change_while_mpv_restarts_is_in_the_next_load(tmp_path: Path) -> None:
    seed_album(tmp_path, 1)
    async with live_service(tmp_path, QuickSleeper()) as (service, player):
        service.replay_album(_ALBUM)
        await settle()
        player.become_not_ready()
        player.handles[-1].crash()
        await settle()
        service.set_speed(Format.PLAYLIST, 1.1)
        player.become_ready()
        await settle()
        assert player.speeds[-1] == 1.1
        assert len(player.parts) == 2


async def test_a_change_that_brings_the_saved_speed_plays_at_it_at_once(
    tmp_path: Path,
) -> None:
    """The settings cannot be read at the start, and can at the first change."""
    seed_album(tmp_path, 1)
    path = tmp_path / "settings" / "playback-settings.json"
    SettingsFile(path).save({Format.PLAYLIST: PlaybackSettings(speed=1.25)})
    path.chmod(0)
    async with live_service(tmp_path, QuickSleeper()) as (service, player):
        service.transport.choices.keep_in(SettingsFile(path), QuickSleeper())
        path.chmod(0o600)
        service.replay_album(_ALBUM)
        await settle()
        change = service.set_repeat(Format.PLAYLIST, on=True)
        assert change.settings == PlaybackSettings(repeat=True, speed=1.25)
        assert player.speeds == [1.0, 1.25]


async def test_a_saved_speed_read_late_reaches_what_plays_by_itself(
    tmp_path: Path,
) -> None:
    seed_album(tmp_path, 1)
    path = tmp_path / "settings" / "playback-settings.json"
    SettingsFile(path).save({Format.PLAYLIST: PlaybackSettings(speed=1.25)})
    path.chmod(0)
    async with live_service(tmp_path, QuickSleeper()) as (service, player):
        read_again = service.transport.choices.keep_in(
            SettingsFile(path), QuickSleeper()
        )
        service.replay_album(_ALBUM)
        await settle()
        path.chmod(0o600)
        async with asyncio.TaskGroup() as jobs:
            retrying = jobs.create_task(read_again())
            await settle()
            retrying.cancel()
        assert player.speeds == [1.0, 1.25]


async def test_a_running_position_goes_on_at_the_new_speed(
    reader: PositionReader,
) -> None:
    mpv = _Mpv(elapsed=60.0)
    _follow(reader, _FIRST, mpv)
    await _settle()
    mpv.fall_silent()
    reader.set_speed(1.5)
    shown = _shown(reader)
    assert shown.at(shown.measured_at + 10) == shown.elapsed_ms + 15_000


async def test_the_speed_is_read_from_mpv(reader: PositionReader) -> None:
    mpv = _Mpv()
    mpv.properties["speed"] = 1.35
    _follow(reader, _FIRST, mpv)
    await _settle()
    assert _shown(reader).speed == 1.35
