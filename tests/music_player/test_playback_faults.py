"""A playback fault reaches the window through the real service, and leaves again.

The service, its loop, the control channel, the player and the view are real. Only
the audio process is a stand-in: a missing ``mpv`` binary, or a scripted engine.
"""

from __future__ import annotations

import asyncio
import shutil
from typing import TYPE_CHECKING, Self, final

import pytest
from programs.conftest import FakeSleeper, seed_album

from punt_vox.core.types.programs.mpv_event import EndFileReason
from punt_vox.core.types.programs.playback_fault import (
    PlaybackFault,
    PlaybackFaultKind,
)
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.service import ProgramService

from .live_window import ScriptedEngine, Window, playing, settled, until

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _track(place: int, of: int) -> tuple[str, str]:
    """Return the two lines of the window for a track of Night Drive."""
    line = f"Night Drive  \N{MIDDLE DOT}  {place} of {of}"
    return f"### Track {place}", line


async def test_a_missing_mpv_is_never_shown_as_playing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _no_binary(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError("mpv")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _no_binary)
    engine = MpvEngine(tmp_path / "mpv.sock", FakeSleeper())

    async with playing(tmp_path, engine) as (window, service):
        # Nothing but the supervisor giving up causes this last repaint.
        await until(lambda: window.status == "⚠ stopped: mpv could not be started")

        await until(lambda: window.heading == _track(1, 3))
        assert window.controls == []
        seen: list[object] = []
        service.changes.subscribe(_Recorder(window, seen))

    # The end of the daemon takes the fault away, but starts no sound.
    assert service.status().playback_error is None
    assert seen == []


async def test_a_crash_shows_until_mpv_is_back(tmp_path: Path) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, _service):
        await until(
            lambda: window.controls == ["prev", "back", "pause", "forward", "next"]
        )

        engine.faults.stand(
            PlaybackFault.process_level(
                "mpv crashed; restarting", PlaybackFaultKind.PLAYER_CRASH
            )
        )
        during = window.status, window.controls

        engine.faults.stand(None)
        after = window.status, window.controls
        # A skip has no mpv to move; the others say what it does once it is back.
        works = ["prev", "pause", "next"]
        assert during == ("⚠ stopped: mpv crashed; restarting", works)
        assert after == ("", ["prev", "back", "pause", "forward", "next"])


def _crash(engine: ScriptedEngine) -> None:
    """Take mpv away as a crash does: the track ends, and none can be loaded."""
    engine.speaker.become_not_ready()
    engine.faults.stand_process(
        "mpv crashed; restarting", PlaybackFaultKind.PLAYER_CRASH
    )
    engine.speaker.handles[-1].crash()


def _come_back(engine: ScriptedEngine) -> None:
    engine.speaker.become_ready()
    engine.faults.stand(None)


async def test_a_pause_while_mpv_is_down_holds_the_track_when_it_is_back(
    tmp_path: Path,
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        _crash(engine)
        await settled()

        service.pause()
        assert window.controls == ["prev", "resume", "next"]
        assert window.status == "⚠ stopped: mpv crashed; restarting"

        _come_back(engine)
        await engine.speaker.wait_for(2)
        assert engine.speaker.parts[1] == engine.speaker.parts[0]
        assert engine.speaker.paused_flags == [False, True]


async def test_a_resume_while_mpv_is_down_plays_the_track_when_it_is_back(
    tmp_path: Path,
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        service.pause()
        _crash(engine)
        await settled()

        service.resume()
        assert window.controls == ["prev", "pause", "next"]

        _come_back(engine)
        await engine.speaker.wait_for(2)
        assert engine.speaker.parts[1] == engine.speaker.parts[0]
        assert engine.speaker.paused_flags == [False, False]


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize(
    ("step", "place"), [(ProgramService.advance, 3), (ProgramService.prev, 1)]
)
async def test_a_step_while_mpv_is_down_loads_only_the_new_track(
    tmp_path: Path,
    step: Callable[[ProgramService], bool],
    place: int,
    *,
    paused: bool,
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        service.advance()
        await engine.speaker.wait_for(2)
        if paused:
            service.pause()
        _crash(engine)
        await settled()

        step(service)
        await settled()
        await until(lambda: window.heading == _track(place, 3))

        _come_back(engine)
        await engine.speaker.wait_for(3)
        await settled()
        loaded = [part.identity[-7:] for part in engine.speaker.parts[2:]]
        assert loaded == [f"{place:03}.mp3"]
        assert engine.speaker.paused_flags[2:] == [paused]


async def test_a_stop_while_mpv_is_down_loads_nothing_when_it_is_back(
    tmp_path: Path,
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (_window, service):
        await engine.speaker.wait_for(1)
        _crash(engine)
        await settled()

        service.stop()
        await settled()
        _come_back(engine)
        await settled()

        assert len(engine.speaker.parts) == 1


async def test_the_status_command_says_what_the_window_says(tmp_path: Path) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        healthy = service.status().summary().splitlines()[0]

        engine.faults.stand_process(
            "mpv crashed; restarting", PlaybackFaultKind.PLAYER_CRASH
        )

        assert healthy == "Night Drive [music] — playing 1 of 3"
        said = service.status().summary().splitlines()[0]
        assert said == "Night Drive [music] — stopped: mpv crashed; restarting"
        assert window.heading[0] == "### Night Drive"
        assert window.status == "⚠ stopped: mpv crashed; restarting"


async def test_a_track_mpv_cannot_play_is_named_as_the_reason(tmp_path: Path) -> None:
    engine = ScriptedEngine()
    engine.speaker.fail_next_load(ValueError("outside the album"))
    async with playing(tmp_path, engine) as (window, service):
        seen: list[object] = []
        service.changes.subscribe(_Recorder(window, seen))
        await engine.speaker.wait_for(1)
        # The next track of the album plays instead.
        await until(lambda: window.heading != _track(1, 3) and window.status == "")

        assert "⚠ outside the album" in seen
        assert window.controls[:3] == ["prev", "back", "pause"]


async def test_a_deleted_album_says_why_it_stopped(tmp_path: Path) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        shutil.rmtree(tmp_path / service.catalog_albums()[0].locator)

        engine.speaker.handles[0].finish(EndFileReason.EOF)

        await until(lambda: window.heading[0] == "### No albums yet")
        said = service.status().playback_error
        assert said is not None
        assert window.status == f"⚠ stopped: {said.reason}"
        assert window.controls == []


def _delete(root: Path, service: ProgramService) -> None:
    """Delete the album's files; the next change makes the window look again."""
    shutil.rmtree(root / service.catalog_albums()[0].locator)
    service.changes.emit()


def _drop_first_track(root: Path, service: ProgramService) -> None:
    """Leave the album without its first track, the one that is loaded."""
    shutil.rmtree(root / service.catalog_albums()[0].locator)
    seed_album(root, 2, 3, name="Night Drive")
    service.changes.emit()


@pytest.mark.parametrize(
    ("lose", "following"), [(_delete, []), (_drop_first_track, ["next"])]
)
async def test_a_paused_track_that_left_its_album_can_be_resumed(
    tmp_path: Path, lose: Callable[[Path, ProgramService], None], following: list[str]
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        service.pause()
        lose(tmp_path, service)

        assert window.heading == ("### Night Drive", "A track no longer in the album")
        assert window.controls == ["prev", "back", "resume", "forward", *following]
        service.resume()
        assert window.controls == ["prev", "back", "pause", "forward", *following]
        assert engine.speaker.resumes == 1


async def test_the_window_agrees_with_the_status_command_in_a_call(
    tmp_path: Path,
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        with service.hold_music_for_call():
            _drop_first_track(tmp_path, service)

            assert window.heading[1] == "A track no longer in the album"
            said = service.status().summary().splitlines()[0]
            assert said.endswith("paused on a track no longer in the album")


@pytest.mark.parametrize("step", [ProgramService.advance, ProgramService.prev])
async def test_a_step_from_outside_the_album_starts_its_first_track(
    tmp_path: Path, step: Callable[[ProgramService], bool]
) -> None:
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        service.pause()
        _drop_first_track(tmp_path, service)

        step(service)
        await engine.speaker.wait_for(2)

        assert engine.speaker.parts[1].identity.endswith("002.mp3")
        assert engine.speaker.paused_flags == [False, True]
        # The file has no title, so it is named by the number in its file name.
        line = _track(1, 2)[1]
        await until(lambda: window.heading == ("### Track 2", line))
        assert window.controls == ["prev", "back", "resume", "forward", "next"]


async def test_an_album_out_of_tracks_while_mpv_is_down_is_not_shown(
    tmp_path: Path,
) -> None:
    # The fault of mpv outranks the one that says no track is left.
    engine = ScriptedEngine()
    async with playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        _delete(tmp_path, service)
        engine.speaker.handles[0].finish(EndFileReason.EOF)
        await until(lambda: service.status().now_playing is None)
        await until(lambda: not service.status().unlisted)

        engine.faults.stand_process(
            "mpv crashed; restarting", PlaybackFaultKind.PLAYER_CRASH
        )

        assert window.heading[0] == "### No albums yet"
        assert window.status == "⚠ stopped: mpv crashed; restarting"
        assert window.controls == []


@final
class _Recorder:
    """Keep every status line the window went through."""

    __slots__ = ("_seen", "_window")
    _seen: list[object]
    _window: Window

    def __new__(cls, window: Window, seen: list[object]) -> Self:
        self = super().__new__(cls)
        self._window = window
        self._seen = seen
        return self

    def notify_changed(self) -> None:
        self._seen.append(self._window.status)
