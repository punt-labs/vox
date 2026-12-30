"""A click on a skip or a setting changes playback, and the window shows it.

The service and the window are real; only the audio process is a stand-in.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from programs.conftest import FakeSleeper

from punt_vox.core.types.programs import (
    Format,
    PlaybackSettings,
    ProgramStatus,
    SettingChange,
)
from punt_vox.daemon.music_player.command_ports import ProgramSeam
from punt_vox.daemon.music_player.music_event_receiver import MusicEventReceiver
from punt_vox.daemon.music_player.presenter_ports import ScenePresenter
from punt_vox.daemon.music_player.wire import TransportControl
from punt_vox.daemon.programs.settings_file import SettingsFile

from .live_window import ScriptedEngine, playing, settled, until

if TYPE_CHECKING:
    from pathlib import Path

_NEW_USER = ["shuffle_on", "repeat_on", "normal_speed", "faster"]


async def test_each_setting_is_changed_by_a_click_and_shown_at_once(
    tmp_path: Path,
) -> None:
    async with playing(tmp_path, ScriptedEngine()) as (window, service):
        await settled()
        assert (window.switches, window.speed()) == (_NEW_USER, "1.0x")

        window.press("shuffle_on")
        window.press("repeat_on")
        window.press("faster")
        window.press("faster")

        kept = service.playback_settings(Format.PLAYLIST)
        assert kept == PlaybackSettings(shuffle=True, repeat=True, speed=1.1)
        both_signs = ["slower", "normal_speed", "faster"]
        assert window.switches == ["shuffle_off", "repeat_off", *both_signs]
        assert window.speed() == "1.1x"

        window.press("shuffle_off")
        window.press("repeat_off")
        window.press("slower")
        assert window.speed() == "1.05x"
        window.press("normal_speed")

        assert service.playback_settings(Format.PLAYLIST) == PlaybackSettings()
        assert (window.switches, window.speed()) == (_NEW_USER, "1.0x")


async def test_the_settings_work_with_nothing_playing(tmp_path: Path) -> None:
    async with playing(tmp_path, ScriptedEngine()) as (window, service):
        await settled()
        service.stop()
        await settled()
        assert window.controls == []

        window.press("shuffle_on")
        window.press("faster")

        assert window.switches[0] == "shuffle_off"
        assert window.speed() == "1.05x"
        assert window.controls == []


async def test_a_change_made_elsewhere_shows_straight_away(tmp_path: Path) -> None:
    async with playing(tmp_path, ScriptedEngine()) as (window, service):
        await settled()

        service.set_speed(Format.PLAYLIST, 1.5)
        service.set_repeat(Format.PLAYLIST, on=True)

        assert window.speed() == "1.5x"
        assert window.switches == ["shuffle_on", "repeat_off", "slower", "normal_speed"]


async def test_the_warning_goes_once_a_later_try_has_saved_the_setting(
    tmp_path: Path,
) -> None:
    albums, folder = tmp_path / "albums", tmp_path / "settings"
    albums.mkdir()
    folder.write_text("")  # a file where the folder has to be, so no save works
    store = SettingsFile(folder / "playback-settings.json")
    async with playing(albums, ScriptedEngine()) as (window, service):
        await settled()
        try_again = service.transport.choices.keep_in(store, FakeSleeper())

        window.press("shuffle_on")
        unsaved = "⚠ Settings not saved; a restart may undo the change."
        assert (window.status, window.switches[0]) == (unsaved, "shuffle_off")

        folder.unlink()
        retries = asyncio.ensure_future(try_again())
        try:
            await until(lambda: window.status == "")
        finally:
            retries.cancel()
        assert window.switches[0] == "shuffle_off"
    assert store.load()[Format.PLAYLIST].shuffle


@pytest.fixture
def service() -> Mock:
    """Return a service that plays a book at 1.25."""
    seam = Mock(spec=ProgramSeam)
    idle = ProgramStatus.idle()
    seam.status.return_value = ProgramStatus(Format.AUDIOBOOK, idle.mode)
    seam.playback_settings.return_value = PlaybackSettings(speed=1.25)
    seam.catalog_albums.return_value = ()
    return seam


@pytest.fixture
def presenter() -> Mock:
    return Mock(spec=ScenePresenter)


@pytest.mark.parametrize(
    ("control", "method", "args", "kwargs"),
    [
        ("shuffle_on", "set_shuffle", (), {"on": True}),
        ("shuffle_off", "set_shuffle", (), {"on": False}),
        ("repeat_on", "set_repeat", (), {"on": True}),
        ("repeat_off", "set_repeat", (), {"on": False}),
        ("slower", "set_speed", (1.2,), {}),
        ("normal_speed", "set_speed", (1.0,), {}),
        ("faster", "set_speed", (1.3,), {}),
    ],
)
class TestEverySetting:
    """A click changes the setting of the kind that is shown, and says what failed."""

    def test_it_changes_the_kind_that_plays(
        self,
        service: Mock,
        presenter: Mock,
        control: str,
        method: str,
        args: tuple[float, ...],
        kwargs: dict[str, bool],
    ) -> None:
        change = getattr(service, method)
        change.return_value = SettingChange(PlaybackSettings())

        MusicEventReceiver(service, presenter).receive(
            "music.control", {"value": control}
        )

        change.assert_called_once_with(Format.AUDIOBOOK, *args, **kwargs)
        assert presenter.mock_calls == []  # the service's own signal repaints

    def test_a_change_that_was_not_saved_is_told(
        self,
        service: Mock,
        presenter: Mock,
        control: str,
        method: str,
        args: tuple[float, ...],
        kwargs: dict[str, bool],
    ) -> None:
        del args, kwargs
        told = "A restart may undo this."
        getattr(service, method).return_value = SettingChange(PlaybackSettings(), told)

        MusicEventReceiver(service, presenter).receive(
            "music.control", {"value": control}
        )

        presenter.present_unsaved_setting.assert_called_once_with(told)

    def test_a_change_that_failed_is_told(
        self,
        service: Mock,
        presenter: Mock,
        control: str,
        method: str,
        args: tuple[float, ...],
        kwargs: dict[str, bool],
    ) -> None:
        del args, kwargs
        getattr(service, method).side_effect = OSError("disk")

        MusicEventReceiver(service, presenter).receive(
            "music.control", {"value": control}
        )

        presenter.present_transport_failure.assert_called_once_with(
            TransportControl(control)
        )


@pytest.mark.parametrize(
    ("control", "method"), [("back", "skip_back"), ("forward", "skip_forward")]
)
class TestSkips:
    """A skip moves in the track, does nothing when idle, and says when it failed."""

    def test_it_skips_once(
        self, service: Mock, presenter: Mock, control: str, method: str
    ) -> None:
        MusicEventReceiver(service, presenter).receive(
            "music.control", {"value": control}
        )
        getattr(service, method).assert_called_once_with()
        presenter.present_transport_failure.assert_not_called()

    def test_with_nothing_playing_it_only_repaints(
        self, service: Mock, presenter: Mock, control: str, method: str
    ) -> None:
        getattr(service, method).return_value = False
        MusicEventReceiver(service, presenter).receive(
            "music.control", {"value": control}
        )
        presenter.notify_changed.assert_called_once_with()
        presenter.present_transport_failure.assert_not_called()

    def test_a_skip_that_failed_is_told(
        self, service: Mock, presenter: Mock, control: str, method: str
    ) -> None:
        getattr(service, method).side_effect = OSError("mpv")
        MusicEventReceiver(service, presenter).receive(
            "music.control", {"value": control}
        )
        presenter.present_transport_failure.assert_called_once_with(
            TransportControl(control)
        )
