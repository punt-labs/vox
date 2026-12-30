"""Shuffle, repeat and speed outlast voxd, and what happens when they cannot be saved.

Each test builds the daemon's own Programs subsystem, whose settings file is in the
test's private home. Building it again is a restart.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import stat
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.playback_settings import PlaybackSettings
from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.wiring import ProgramSubsystem

from .conftest import QuietProducer

if TYPE_CHECKING:
    from starlette.websockets import WebSocket


class _Socket:
    """Keep the replies a handler sends."""

    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []

    async def send_json(self, data: dict[str, object]) -> None:
        self.sent.append(data)


def _voxd(root: Path) -> ProgramSubsystem:
    engine = MpvEngine.production(root / "mpv.sock")
    return ProgramSubsystem(root, QuietProducer(), engine, DaemonSettings)


def _file() -> Path:
    return Path.home() / ".punt-labs" / "vox" / "playback-settings.json"


def _block_saving() -> None:
    """Put a folder where the file goes, so that no save can land."""
    _file().mkdir(parents=True)


def test_every_setting_survives_a_restart_on_and_off(tmp_path: Path) -> None:
    service = _voxd(tmp_path).service
    service.set_shuffle(Format.PLAYLIST, on=True)
    service.set_repeat(Format.PLAYLIST, on=True)
    service.set_speed(Format.PLAYLIST, 1.25)

    service = _voxd(tmp_path).service
    assert service.playback_settings(Format.PLAYLIST) == PlaybackSettings(
        shuffle=True, repeat=True, speed=1.25
    )
    service.set_shuffle(Format.PLAYLIST, on=False)
    service.set_repeat(Format.PLAYLIST, on=False)
    service.set_speed(Format.PLAYLIST, 1.0)

    service = _voxd(tmp_path).service
    assert service.playback_settings(Format.PLAYLIST) == PlaybackSettings()


def test_each_kind_keeps_its_own(tmp_path: Path) -> None:
    service = _voxd(tmp_path).service
    service.set_shuffle(Format.PLAYLIST, on=True)
    service.set_speed(Format.AUDIOBOOK, 1.5)

    service = _voxd(tmp_path).service
    kept = {kind: service.playback_settings(kind) for kind in Format}
    assert kept.pop(Format.PLAYLIST) == PlaybackSettings(shuffle=True)
    assert kept.pop(Format.AUDIOBOOK) == PlaybackSettings(speed=1.5)
    assert set(kept.values()) == {PlaybackSettings()}


def test_the_file_is_private(tmp_path: Path) -> None:
    _voxd(tmp_path).service.set_repeat(Format.PLAYLIST, on=True)
    assert stat.S_IMODE(_file().stat().st_mode) == 0o600


def test_a_change_that_cannot_be_saved_takes_effect_and_says_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _block_saving()
    service = _voxd(tmp_path).service
    with caplog.at_level(logging.WARNING):
        change = service.set_shuffle(Format.PLAYLIST, on=True)

    assert change.settings.shuffle
    assert service.playback_settings(Format.PLAYLIST).shuffle
    assert change.warning is not None
    assert "restart may undo" in change.warning
    assert "playback settings" in caplog.text


def test_the_warning_fits_on_one_line_of_the_player_window(tmp_path: Path) -> None:
    _block_saving()
    change = _voxd(tmp_path).service.set_shuffle(Format.PLAYLIST, on=True)
    assert change.warning is not None
    assert len(change.warning) <= 60


def test_the_warning_ends_once_a_save_lands(tmp_path: Path) -> None:
    _block_saving()
    service = _voxd(tmp_path).service
    service.set_shuffle(Format.PLAYLIST, on=True)
    _file().rmdir()

    assert service.set_repeat(Format.PLAYLIST, on=True).warning is None
    kept = _voxd(tmp_path).service.playback_settings(Format.PLAYLIST)
    assert kept == PlaybackSettings(shuffle=True, repeat=True)


async def test_the_wire_reply_carries_the_warning_even_to_a_question(
    tmp_path: Path,
) -> None:
    _block_saving()
    voxd, socket = _voxd(tmp_path), _Socket()
    voxd.service.set_shuffle(Format.PLAYLIST, on=True)
    ask: dict[str, object] = {"id": "1", "kind": Format.PLAYLIST.value}
    await voxd.handlers()["program_settings"](ask, cast("WebSocket", socket))
    assert "restart may undo" in str(socket.sent[0]["warning"])


async def test_the_daemon_saves_at_its_stop_what_it_could_not_before(
    tmp_path: Path,
) -> None:
    _block_saving()
    voxd = _voxd(tmp_path)
    jobs = voxd.lifetime_jobs()
    voxd.service.set_shuffle(Format.PLAYLIST, on=True)
    # The last job alone: the others would start mpv and read the albums.
    task = asyncio.create_task(jobs[-1]())
    await asyncio.sleep(0)
    _file().rmdir()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert _voxd(tmp_path).service.playback_settings(Format.PLAYLIST).shuffle


def test_settings_that_could_not_be_read_at_the_start_are_not_overwritten(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    before = _voxd(tmp_path).service
    before.set_shuffle(Format.PLAYLIST, on=True)
    before.set_speed(Format.AUDIOBOOK, 1.5)
    _file().chmod(0)
    with caplog.at_level(logging.WARNING):
        service = _voxd(tmp_path).service
    assert "cannot read the playback settings" in caplog.text
    _file().chmod(0o600)

    assert service.set_repeat(Format.PLAYLIST, on=True).warning is None
    for voxd in (service, _voxd(tmp_path).service):
        assert voxd.playback_settings(Format.PLAYLIST).repeat
        assert voxd.playback_settings(Format.AUDIOBOOK).speed == 1.5


@pytest.mark.parametrize("text", ["", "{", "[]", "\udcff"])
def test_a_damaged_file_leaves_the_defaults_and_can_be_written_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, text: str
) -> None:
    _file().parent.mkdir(parents=True)
    _file().write_bytes(text.encode(errors="surrogateescape"))
    with caplog.at_level(logging.WARNING):
        service = _voxd(tmp_path).service
    assert service.playback_settings(Format.PLAYLIST) == PlaybackSettings()
    assert "playback settings" in caplog.text

    assert service.set_shuffle(Format.PLAYLIST, on=True).warning is None
    assert _voxd(tmp_path).service.playback_settings(Format.PLAYLIST).shuffle


@pytest.mark.parametrize("damage", [{"speed": 9}, {"shuffle": "yes"}, None])
def test_a_damaged_kind_leaves_the_others(tmp_path: Path, damage: object) -> None:
    service = _voxd(tmp_path).service
    service.set_shuffle(Format.PLAYLIST, on=True)
    service.set_speed(Format.AUDIOBOOK, 1.5)
    saved = json.loads(_file().read_text())
    saved[Format.PLAYLIST.value] = damage
    _file().write_text(json.dumps(saved))

    service = _voxd(tmp_path).service
    assert service.playback_settings(Format.PLAYLIST) == PlaybackSettings()
    assert service.playback_settings(Format.AUDIOBOOK).speed == 1.5
