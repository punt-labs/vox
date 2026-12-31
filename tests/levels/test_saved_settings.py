"""Shuffle, repeat and speed through a real voxd: a restart, and a failed save."""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from test_voice_selection_subprocess import running_voxd

from levels.test_position_status import _vox, silent_env
from punt_vox.client.driver import SyncDriver
from punt_vox.client.gateway import ClientProgramGateway
from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.control import SelectionRequest
from punt_vox.core.types.programs.playback_settings import PlaybackSettings

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = ["silent_env"]

pytestmark = pytest.mark.levels

_MUSIC, _BOOK = Format.PLAYLIST, Format.AUDIOBOOK


@contextmanager
def _voxd(env: dict[str, str]) -> Generator[ClientProgramGateway]:
    """Run a real voxd and yield the program controls a client has over it."""
    run = Path(env["HOME"], ".punt-labs", "vox", "run")
    with running_voxd(env):
        port = int((run / "serve.port").read_text())
        token = (run / "serve.token").read_text().strip()
        yield ClientProgramGateway(SyncDriver(port=port, token=token))


def test_the_settings_survive_a_restart_both_on_and_off(
    silent_env: dict[str, str],
) -> None:
    with _voxd(silent_env) as programs:
        assert programs.set_shuffle(_MUSIC, on=True).warning is None
        programs.set_repeat(_MUSIC, on=True)
        programs.set_speed(_BOOK, 1.5)
    with _voxd(silent_env) as programs:
        both = PlaybackSettings(shuffle=True, repeat=True)
        assert programs.playback_settings(_MUSIC).settings == both
        assert programs.playback_settings(_BOOK).settings == PlaybackSettings(speed=1.5)
        programs.set_shuffle(_MUSIC, on=False)
        programs.set_repeat(_MUSIC, on=False)
        programs.set_speed(_BOOK, 1.0)
    with _voxd(silent_env) as programs:
        assert programs.playback_settings(_MUSIC).settings == PlaybackSettings()
        assert programs.playback_settings(_BOOK).settings == PlaybackSettings()


def test_a_saved_speed_is_the_one_the_next_daemon_plays_at(
    silent_env: dict[str, str],
) -> None:
    with _voxd(silent_env) as programs:
        programs.set_speed(_MUSIC, 1.5)
    with _voxd(silent_env) as programs:
        programs.select(SelectionRequest(id="a3f1c9"))
        deadline = time.monotonic() + 20
        while (position := programs.status().position) is None:
            assert time.monotonic() < deadline, "never played"
            time.sleep(0.1)
        assert position.speed == 1.5


def test_a_failed_save_takes_effect_warns_and_is_tried_again(
    silent_env: dict[str, str],
) -> None:
    file = Path(silent_env["HOME"], ".punt-labs", "vox", "playback-settings.json")
    file.mkdir(parents=True)  # a folder in its place: no save can land
    with _voxd(silent_env) as programs:
        change = programs.set_shuffle(_MUSIC, on=True)
        assert change.settings.shuffle
        assert "restart may undo" in (change.warning or "")
        kept = programs.playback_settings(_MUSIC)
        assert kept.settings.shuffle
        assert kept.warning == change.warning
        assert programs.status().settings_warning == change.warning
        assert f"  {change.warning}\n" in _vox(silent_env, "music", "status")

        file.rmdir()
        deadline = time.monotonic() + 30
        while not file.is_file():
            assert time.monotonic() < deadline, "never saved"
            time.sleep(0.1)
        assert programs.status().settings_warning is None
    with _voxd(silent_env) as programs:
        assert programs.playback_settings(_MUSIC).settings.shuffle


def test_settings_not_readable_at_the_start_come_back_by_themselves(
    silent_env: dict[str, str],
) -> None:
    file = Path(silent_env["HOME"], ".punt-labs", "vox", "playback-settings.json")
    with _voxd(silent_env) as programs:
        programs.set_shuffle(_MUSIC, on=True)
        programs.set_speed(_MUSIC, 1.25)
    file.chmod(0)
    with _voxd(silent_env) as programs:
        assert programs.playback_settings(_MUSIC).settings == PlaybackSettings()
        programs.select(SelectionRequest(id="a3f1c9"))
        _wait_for_speed(programs, 1.0)
        unread = "Saved settings could not be read; trying again."
        assert programs.status().settings_warning == unread
        file.chmod(0o600)
        _wait_for_speed(programs, 1.25)
        kept = PlaybackSettings(shuffle=True, speed=1.25)
        assert programs.playback_settings(_MUSIC).settings == kept
        assert programs.status().settings_warning is None


def _wait_for_speed(programs: ClientProgramGateway, speed: float) -> None:
    """Wait until mpv plays at *speed*; the longest wait between tries is a minute."""
    deadline = time.monotonic() + 70
    while (position := programs.status().position) is None or position.speed != speed:
        assert time.monotonic() < deadline, f"never played at {speed}: {position}"
        time.sleep(0.1)
