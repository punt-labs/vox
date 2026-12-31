"""Direct coverage of the privacy-sensitive event boundary and failure feedback."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from punt_vox.core.types.programs import ProgramStatus
from punt_vox.daemon.music_player.command_ports import ProgramSeam
from punt_vox.daemon.music_player.music_event_receiver import MusicEventReceiver
from punt_vox.daemon.music_player.presenter_ports import ScenePresenter
from punt_vox.daemon.music_player.wire import MusicTab, TransportControl
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.nothing_to_play import (
    AlbumNotPlayableError,
    PlayRefusal,
)

from .live_window import ScriptedEngine, playing, settled

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.daemon.programs.catalog import Album

_PRIVATE = "SYNTHETIC-PRIVATE-ALBUM-34C1"


@pytest.fixture
def service() -> Mock:
    commands = Mock(spec=ProgramSeam)
    commands.catalog_albums.return_value = ()
    return commands


@pytest.fixture
def presenter() -> Mock:
    return Mock(spec=ScenePresenter)


def test_a_control_applies_once_without_logging_payload(
    service: Mock, presenter: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    MusicEventReceiver(service, presenter).receive(
        "music.control", {"value": "pause", "extra": _PRIVATE}
    )
    service.pause.assert_called_once_with()
    presenter.present_transport_failure.assert_not_called()
    assert "received music.control pause; applying" in caplog.text
    assert _PRIVATE not in caplog.text


@pytest.mark.parametrize("payload", [{}, {"anchor": "", "extra": _PRIVATE}])
def test_empty_anchor_is_rejected_without_payload(
    service: Mock,
    presenter: Mock,
    caplog: pytest.LogCaptureFixture,
    payload: dict[str, object],
) -> None:
    caplog.set_level(logging.DEBUG)
    MusicEventReceiver(service, presenter).receive("music.play", payload)
    service.replay_album.assert_not_called()
    presenter.present_resolve_failure.assert_not_called()
    _assert_rejected_at_warning(caplog)
    assert _PRIVATE not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.parametrize("surface_fails", [False, True])
def test_unresolved_anchor_is_surfaced_but_never_logged(
    service: Mock,
    presenter: Mock,
    caplog: pytest.LogCaptureFixture,
    surface_fails: bool,
) -> None:
    caplog.set_level(logging.DEBUG)
    if surface_fails:
        presenter.present_resolve_failure.side_effect = ValueError(_PRIVATE)
    MusicEventReceiver(service, presenter).receive("music.play", {"anchor": _PRIVATE})
    presenter.present_resolve_failure.assert_called_once_with(_PRIVATE)
    service.replay_album.assert_not_called()
    assert "received music.play; applying" in caplog.text
    assert "names no catalogued album; surfacing" in caplog.text
    assert ("could not surface the resolve failure" in caplog.text) == surface_fails
    assert _PRIVATE not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.parametrize("surface_fails", [False, True])
def test_command_refusal_is_surfaced_without_exception_values(
    service: Mock,
    presenter: Mock,
    caplog: pytest.LogCaptureFixture,
    surface_fails: bool,
) -> None:
    caplog.set_level(logging.DEBUG)
    service.pause.side_effect = ValueError(_PRIVATE)
    if surface_fails:
        presenter.present_transport_failure.side_effect = ValueError(_PRIVATE)
    MusicEventReceiver(service, presenter).receive("music.control", {"value": "pause"})
    service.pause.assert_called_once_with()
    presenter.present_transport_failure.assert_called_once_with(TransportControl.PAUSE)
    assert "music operation could not play; showing it in the scene" in caplog.text
    assert ("could not surface the playback failure" in caplog.text) == surface_fails
    assert _PRIVATE not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.parametrize(
    ("command", "method"),
    [("next", "advance"), ("prev", "prev"), ("pause", "pause"), ("resume", "resume")],
)
def test_idle_transport_reprojects_without_a_fault(
    service: Mock,
    presenter: Mock,
    caplog: pytest.LogCaptureFixture,
    command: str,
    method: str,
) -> None:
    caplog.set_level(logging.INFO)
    service.status.return_value = ProgramStatus.idle()
    transport = getattr(service, method)
    transport.return_value = False
    MusicEventReceiver(service, presenter).receive(
        "music.control", {"value": command, "extra": _PRIVATE}
    )
    transport.assert_called_once_with()
    presenter.present_transport_failure.assert_not_called()
    presenter.notify_changed.assert_called_once_with()
    assert f"received music.control {command}; applying" in caplog.text
    assert [
        record.levelno
        for record in caplog.records
        if "ignoring transport control: Nothing playing." in record.getMessage()
    ] == [logging.INFO]
    assert all(record.levelno < logging.WARNING for record in caplog.records)
    assert _PRIVATE not in caplog.text


@pytest.mark.parametrize("paused", [False, True])
async def test_next_after_the_last_track_is_refused_for_that_reason(
    tmp_path: Path,
    presenter: Mock,
    caplog: pytest.LogCaptureFixture,
    *,
    paused: bool,
) -> None:
    caplog.set_level(logging.INFO)
    async with playing(tmp_path, ScriptedEngine()) as (_window, daemon):
        for _ in range(2):
            await settled()
            assert daemon.advance()
        await settled()
        if paused:
            daemon.pause()

        MusicEventReceiver(daemon, presenter).receive(
            "music.control", {"value": "next"}
        )

    assert "ignoring transport control: No next track." in caplog.text
    assert "Nothing playing." not in caplog.text
    presenter.notify_changed.assert_called_once_with()


@pytest.mark.parametrize(
    ("command", "method"), [("back", "skip_back"), ("forward", "skip_forward")]
)
def test_a_skip_the_player_did_not_take_is_logged_for_that_reason(
    service: Mock,
    presenter: Mock,
    caplog: pytest.LogCaptureFixture,
    command: str,
    method: str,
) -> None:
    caplog.set_level(logging.INFO)
    refusal = "This track cannot be played; nothing moved."
    service.status.return_value = Mock(is_playing=True, skip_refusal=refusal)
    getattr(service, method).return_value = False
    MusicEventReceiver(service, presenter).receive("music.control", {"value": command})
    assert f"ignoring transport control: {refusal}" in caplog.text
    assert "No next track." not in caplog.text


def test_unknown_topic_is_sanitized(
    service: Mock, presenter: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    MusicEventReceiver(service, presenter).receive(_PRIVATE, {"anchor": _PRIVATE})
    service.pause.assert_not_called()
    service.replay_album.assert_not_called()
    assert "received unknown; applying" in caplog.text
    _assert_rejected_at_warning(caplog)
    assert _PRIVATE not in caplog.text


def test_unexpected_decode_fault_stays_an_error(
    service: Mock, presenter: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    service.catalog_albums.side_effect = RuntimeError(_PRIVATE)
    MusicEventReceiver(service, presenter).receive("music.play", {"anchor": "x"})
    service.replay_album.assert_not_called()
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert re.fullmatch(
        r"\[lux\] dropping music event: reason=unexpected_error "
        r"\(RuntimeError at music_event_receiver\.py:\d+ in \w+\)",
        errors[0].getMessage(),
    )
    assert _PRIVATE not in caplog.text


def _assert_rejected_at_warning(caplog: pytest.LogCaptureFixture) -> None:
    """Assert an expected rejection logged one WARNING and no ERROR."""
    rejected = [r for r in caplog.records if "reason=invalid_event" in r.getMessage()]
    assert [r.levelno for r in rejected] == [logging.WARNING]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_a_tab_report_reaches_the_scene_and_no_playback_command(
    service: Mock, presenter: Mock
) -> None:
    MusicEventReceiver(service, presenter).receive("music.tab", {"tab_id": "music"})
    presenter.select_tab.assert_called_once_with(MusicTab.MUSIC)
    assert service.mock_calls == []


def test_a_report_of_an_unknown_tab_is_dropped(
    service: Mock, presenter: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    MusicEventReceiver(service, presenter).receive("music.tab", {"tab_id": _PRIVATE})
    assert presenter.mock_calls == []
    assert "reason=invalid_event" in caplog.text
    assert _PRIVATE not in caplog.text


@pytest.mark.parametrize("anchor", ["Night Drive", "Ghost", ""])
def test_finding_3_every_row_click_releases_the_row_played_or_not(
    service: Mock, presenter: Mock, album_of: Callable[..., Album], anchor: str
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    service.catalog_albums.return_value = (album,)

    MusicEventReceiver(service, presenter).receive("music.play", {"anchor": anchor})

    presenter.release_row.assert_called_once_with()
    assert service.replay_album.called == (anchor == "Night Drive")


def test_a_control_releases_no_row(service: Mock, presenter: Mock) -> None:
    MusicEventReceiver(service, presenter).receive("music.control", {"value": "next"})
    presenter.release_row.assert_not_called()


def test_a_fault_in_repainting_the_rows_does_not_lose_the_click(
    service: Mock,
    presenter: Mock,
    album_of: Callable[..., Album],
    caplog: pytest.LogCaptureFixture,
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    service.catalog_albums.return_value = (album,)
    presenter.release_row.side_effect = ValueError(_PRIVATE)

    MusicEventReceiver(service, presenter).receive(
        "music.play", {"anchor": "Night Drive"}
    )

    service.replay_album.assert_called_once_with(album.id)
    presenter.present_play_failure.assert_not_called()
    assert "reason=invalid_event" not in caplog.text
    assert "could not give the rows new keys" in caplog.text
    assert _PRIVATE not in caplog.text


def test_a_fault_in_reading_the_catalog_is_not_called_a_bad_event(
    service: Mock, presenter: Mock, caplog: pytest.LogCaptureFixture
) -> None:
    service.catalog_albums.side_effect = ValueError(_PRIVATE)
    MusicEventReceiver(service, presenter).receive("music.play", {"anchor": "x"})
    assert "reason=invalid_event" not in caplog.text
    assert "reason=unexpected_error" in caplog.text
    presenter.release_row.assert_called_once_with()


def test_a_refused_play_is_surfaced_with_its_reason_and_logged_with_its_cause(
    service: Mock,
    presenter: Mock,
    album_of: Callable[..., Album],
    caplog: pytest.LogCaptureFixture,
) -> None:
    service.catalog_albums.return_value = (album_of("aa11bb", name="Night Drive"),)
    service.replay_album.side_effect = AlbumNotPlayableError(
        AlbumId("aa11bb"), PlayRefusal.UNREADABLE, "could not read album aa11bb"
    )

    MusicEventReceiver(service, presenter).receive(
        "music.play", {"anchor": "Night Drive"}
    )

    presenter.present_play_failure.assert_called_once_with(
        AlbumId("aa11bb"), PlayRefusal.UNREADABLE
    )
    [refused] = [r for r in caplog.records if "could not read album" in r.getMessage()]
    assert refused.levelno == logging.WARNING


def test_a_play_that_fails_for_no_known_reason_claims_none(
    service: Mock,
    presenter: Mock,
    album_of: Callable[..., Album],
    caplog: pytest.LogCaptureFixture,
) -> None:
    service.catalog_albums.return_value = (album_of("aa11bb", name="Night Drive"),)
    service.replay_album.side_effect = ConnectionError(_PRIVATE)

    MusicEventReceiver(service, presenter).receive(
        "music.play", {"anchor": "Night Drive"}
    )

    presenter.present_play_failure.assert_called_once_with(
        AlbumId("aa11bb"), PlayRefusal.FAULT
    )
    assert "showing it in the scene (ConnectionError at " in caplog.text
    assert _PRIVATE not in caplog.text
