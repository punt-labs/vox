"""Tests for the skips and the per-kind settings of ``ProgramService``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.programs.album_tags import TagQuery
from punt_vox.daemon.programs.settings_file import SettingsFile

from ._live_service import QuickSleeper, live_service, settle
from .conftest import make_service, seed_album

if TYPE_CHECKING:
    from pathlib import Path


def test_the_settings_change_with_nothing_playing_and_show_when_idle(
    tmp_path: Path,
) -> None:
    service = make_service(tmp_path)

    service.set_shuffle(Format.PLAYLIST, on=True)
    service.set_repeat(Format.PLAYLIST, on=True)
    change = service.set_speed(Format.PLAYLIST, 1.25)

    assert change.settings == PlaybackSettings(shuffle=True, repeat=True, speed=1.25)
    assert service.status().settings == change.settings


async def test_the_status_holds_the_settings_of_the_kind_that_plays(
    tmp_path: Path,
) -> None:
    seed_album(tmp_path, 1, 2)
    service = make_service(tmp_path)
    service.set_repeat(Format.PLAYLIST, on=True)
    service.set_shuffle(Format.AUDIOBOOK, on=True)
    service.replay(TagQuery(style="techno"))
    await service.run_once()

    status = service.status()

    assert status.settings == PlaybackSettings(repeat=True)
    assert status.has_next


def test_nothing_playing_has_no_next_and_refuses_a_skip(tmp_path: Path) -> None:
    service = make_service(tmp_path)

    assert (service.skip_back(), service.skip_forward()) == (False, False)
    assert not service.status().has_next


async def test_a_skip_is_taken_while_something_plays(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2)
    async with live_service(tmp_path, QuickSleeper()) as (service, player):
        service.replay(TagQuery(style="techno"))
        await settle()

        assert (service.skip_back(), service.skip_forward()) == (True, True)
        assert player.skips == [-10, 10]


async def test_the_status_warns_until_the_settings_are_saved(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, 2)
    folder = tmp_path / "settings"
    folder.write_text("")  # a file where the folder has to be, so no save works
    service = make_service(tmp_path)
    choices = service.transport.choices
    choices.keep_in(SettingsFile(folder / "playback-settings.json"), QuickSleeper())
    change = service.set_shuffle(Format.PLAYLIST, on=True)
    assert change.warning is not None
    assert service.status().settings_warning == change.warning

    service.replay(TagQuery(style="techno"))
    await service.run_once()
    assert service.status().settings_warning == change.warning

    folder.unlink()
    service.set_repeat(Format.PLAYLIST, on=True)
    assert service.status().settings_warning is None
