"""A playback fault reaches the window through the real service, and leaves again.

The service, its loop, the control channel, the player and the view are real. Only
the audio process is a stand-in: a missing ``mpv`` binary, or a scripted engine.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
from typing import TYPE_CHECKING, Self, cast, final

import pytest
from programs._mpv_fakes import FakePlayer
from programs.conftest import (
    FakeSleeper,
    QuietProducer,
    make_creations,
    seed_album,
)

from punt_vox.core.types.programs.mpv_event import EndFileReason
from punt_vox.core.types.programs.playback_fault import (
    PlaybackFault,
    PlaybackFaultKind,
)
from punt_vox.daemon.music_player.player import MusicPlayer
from punt_vox.daemon.music_player.window_look import WindowLook
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.playback_health import FaultSlot
from punt_vox.daemon.programs.service import ProgramService

from . import design

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from pathlib import Path

    from punt_lux.wire.operations import RenderRequest

    from punt_vox.daemon.music_player.ports import SceneWithLook
    from punt_vox.daemon.music_player.wire import MusicTab
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.playback_engine import PlaybackEngine
    from punt_vox.daemon.programs.player import Player
    from punt_vox.daemon.programs.player_directory import PlayerDirectory


def _track(place: int, of: int) -> tuple[str, str]:
    """Return the two lines of the window for a track of Night Drive."""
    line = f"Night Drive  \N{MIDDLE DOT}  {place} of {of}"
    return f"### Track {place}", line


@final
class _Window:
    """What the user would see: the last scene that was handed to Lux."""

    __slots__ = ("_scene",)
    _scene: RenderRequest | None  # None until the first render

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._scene = None
        return self

    def submit(self, scene: SceneWithLook) -> None:
        self._scene = scene(WindowLook())

    def reinstall(self, scene: SceneWithLook) -> None:
        self._scene = scene(WindowLook())

    def select_tab(self, tab: MusicTab) -> None: ...

    @property
    def is_watched(self) -> bool:
        return True

    def reconnected(self) -> None: ...

    @property
    def status(self) -> object:
        """Return the words on the line under the tabs."""
        return self._element("music.status").get("content")

    @property
    def heading(self) -> tuple[object, object]:
        """Return the two lines at the top."""
        title = self._element("music.now.album").get("content")
        return title, self._element("music.now.position").get("content")

    @property
    def controls(self) -> list[object]:
        """Return the controls that a click works on, from left to right."""
        if self._scene is None:
            return []
        drawing = self._element("music.transport")
        return [r["id"] for r in cast("list[dict[str, object]]", drawing["regions"])]

    def _element(self, element_id: str) -> dict[str, object]:
        if self._scene is None:
            return {}
        return design.find(self._scene.elements, element_id)


@final
class _ScriptedEngine:
    """An engine whose player and process fault the test drives."""

    __slots__ = ("faults", "speaker")
    faults: FaultSlot
    speaker: FakePlayer

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.faults = FaultSlot()
        self.speaker = FakePlayer()
        return self

    def player(self, directory: PlayerDirectory) -> Player:
        del directory
        return self.speaker

    @property
    def fault(self) -> PlaybackFault | None:
        return self.faults.fault

    # None: this engine never says where it is.
    def position_for(self, part: Part | None) -> None:
        return None

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        self.faults.attach_change_signal(changes)

    async def run(self) -> None:
        await asyncio.Event().wait()

    def begin_stop(self) -> None: ...


async def _until(predicate: Callable[[], bool]) -> None:
    for _ in range(5000):
        if predicate():
            return
        await asyncio.sleep(0.001)
    pytest.fail("the window never got there")


@contextlib.asynccontextmanager
async def _playing(
    root: Path, engine: PlaybackEngine
) -> AsyncGenerator[tuple[_Window, ProgramService]]:
    """Run a daemon's playback of a three-track album, with the window over it."""
    seed_album(root, 1, 2, 3, name="Night Drive")
    service = ProgramService(
        make_creations(QuietProducer()),
        FilesystemProgramStore(root),
        root,
        FakeSleeper(),
        engine,
    )
    service.catalog.follow(FilesystemProgramStore(root))
    window = _Window()
    player = MusicPlayer(service, window)
    service.changes.subscribe(player)
    jobs = [asyncio.ensure_future(job()) for job in service.lifetime_jobs()]
    try:
        service.replay_album(service.catalog_albums()[0].id)
        yield window, service
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        player.close()


async def test_a_missing_mpv_is_never_shown_as_playing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _no_binary(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError("mpv")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _no_binary)
    engine = MpvEngine(tmp_path / "mpv.sock", FakeSleeper())

    async with _playing(tmp_path, engine) as (window, service):
        # Nothing but the supervisor giving up causes this last repaint.
        await _until(lambda: window.status == "⚠ stopped: mpv could not be started")

        await _until(lambda: window.heading == _track(1, 3))
        assert window.controls == []
        seen: list[object] = []
        service.changes.subscribe(_Recorder(window, seen))

    # The end of the daemon takes the fault away, but starts no sound.
    assert service.status().playback_error is None
    assert seen == []


async def test_a_crash_shows_until_mpv_is_back(tmp_path: Path) -> None:
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, _service):
        await _until(lambda: window.controls == ["prev", "pause", "next"])

        engine.faults.stand(
            PlaybackFault.process_level(
                "mpv crashed; restarting", PlaybackFaultKind.PLAYER_CRASH
            )
        )
        during = window.status, window.controls

        engine.faults.stand(None)
        after = window.status, window.controls
        works = ["prev", "pause", "next"]
        assert during == ("⚠ stopped: mpv crashed; restarting", works)
        assert after == ("", ["prev", "pause", "next"])


def _crash(engine: _ScriptedEngine) -> None:
    """Take mpv away as a crash does: the track ends, and none can be loaded."""
    engine.speaker.become_not_ready()
    engine.faults.stand_process(
        "mpv crashed; restarting", PlaybackFaultKind.PLAYER_CRASH
    )
    engine.speaker.handles[-1].crash()


def _come_back(engine: _ScriptedEngine) -> None:
    engine.speaker.become_ready()
    engine.faults.stand(None)


async def _settled() -> None:
    """Let the loop reach its wait for mpv, or the end of what it was told."""
    for _ in range(50):
        await asyncio.sleep(0)


async def test_a_pause_while_mpv_is_down_holds_the_track_when_it_is_back(
    tmp_path: Path,
) -> None:
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        _crash(engine)
        await _settled()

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
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        service.pause()
        _crash(engine)
        await _settled()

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
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        service.advance()
        await engine.speaker.wait_for(2)
        if paused:
            service.pause()
        _crash(engine)
        await _settled()

        step(service)
        await _settled()
        await _until(lambda: window.heading == _track(place, 3))

        _come_back(engine)
        await engine.speaker.wait_for(3)
        await _settled()
        loaded = [part.identity[-7:] for part in engine.speaker.parts[2:]]
        assert loaded == [f"{place:03}.mp3"]
        assert engine.speaker.paused_flags[2:] == [paused]


async def test_a_stop_while_mpv_is_down_loads_nothing_when_it_is_back(
    tmp_path: Path,
) -> None:
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (_window, service):
        await engine.speaker.wait_for(1)
        _crash(engine)
        await _settled()

        service.stop()
        await _settled()
        _come_back(engine)
        await _settled()

        assert len(engine.speaker.parts) == 1


async def test_the_status_command_says_what_the_window_says(tmp_path: Path) -> None:
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        healthy = service.status().summary()

        engine.faults.stand_process(
            "mpv crashed; restarting", PlaybackFaultKind.PLAYER_CRASH
        )

        assert healthy == "Night Drive [music] — playing 1 of 3"
        said = service.status().summary()
        assert said == "Night Drive [music] — stopped: mpv crashed; restarting"
        assert window.heading[0] == "### Night Drive"
        assert window.status == "⚠ stopped: mpv crashed; restarting"


async def test_a_track_mpv_cannot_play_is_named_as_the_reason(tmp_path: Path) -> None:
    engine = _ScriptedEngine()
    engine.speaker.fail_next_load(ValueError("outside the album"))
    async with _playing(tmp_path, engine) as (window, service):
        seen: list[object] = []
        service.changes.subscribe(_Recorder(window, seen))
        await engine.speaker.wait_for(1)
        # The next track is drawn at random, but it is never the same one.
        await _until(lambda: window.heading != _track(1, 3) and window.status == "")

        assert "⚠ outside the album" in seen
        assert window.controls[:2] == ["prev", "pause"]


async def test_a_deleted_album_says_why_it_stopped(tmp_path: Path) -> None:
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        shutil.rmtree(tmp_path / service.catalog_albums()[0].locator)

        engine.speaker.handles[0].finish(EndFileReason.EOF)

        await _until(lambda: window.heading[0] == "### Choose your vibe")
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


@pytest.mark.parametrize("lose", [_delete, _drop_first_track])
async def test_a_paused_track_that_left_its_album_can_be_resumed(
    tmp_path: Path, lose: Callable[[Path, ProgramService], None]
) -> None:
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        service.pause()
        lose(tmp_path, service)

        assert window.heading == ("### Night Drive", "A track no longer in the album")
        assert window.controls == ["prev", "resume", "next"]
        service.resume()
        assert window.controls == ["prev", "pause", "next"]
        assert engine.speaker.resumes == 1


async def test_the_window_agrees_with_the_status_command_in_a_call(
    tmp_path: Path,
) -> None:
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        with service.hold_music_for_call():
            _drop_first_track(tmp_path, service)

            assert window.heading[1] == "A track no longer in the album"
            said = service.status().summary()
            assert said.endswith("paused on a track no longer in the album")


@pytest.mark.parametrize("step", [ProgramService.advance, ProgramService.prev])
async def test_a_step_from_outside_the_album_starts_its_first_track(
    tmp_path: Path, step: Callable[[ProgramService], bool]
) -> None:
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        service.pause()
        _drop_first_track(tmp_path, service)

        step(service)
        await engine.speaker.wait_for(2)

        assert engine.speaker.parts[1].identity.endswith("002.mp3")
        assert engine.speaker.paused_flags == [False, True]
        # The file has no title, so it is named by the number in its file name.
        line = _track(1, 2)[1]
        await _until(lambda: window.heading == ("### Track 2", line))
        assert window.controls == ["prev", "resume", "next"]


async def test_an_album_out_of_tracks_while_mpv_is_down_is_not_shown(
    tmp_path: Path,
) -> None:
    # The fault of mpv outranks the one that says no track is left.
    engine = _ScriptedEngine()
    async with _playing(tmp_path, engine) as (window, service):
        await engine.speaker.wait_for(1)
        _delete(tmp_path, service)
        engine.speaker.handles[0].finish(EndFileReason.EOF)
        await _until(lambda: service.status().now_playing is None)
        await _until(lambda: not service.status().unlisted)

        engine.faults.stand_process(
            "mpv crashed; restarting", PlaybackFaultKind.PLAYER_CRASH
        )

        assert window.heading[0] == "### Choose your vibe"
        assert window.status == "⚠ stopped: mpv crashed; restarting"
        assert window.controls == []


@final
class _Recorder:
    """Keep every status line the window went through."""

    __slots__ = ("_seen", "_window")
    _seen: list[object]
    _window: _Window

    def __new__(cls, window: _Window, seen: list[object]) -> Self:
        self = super().__new__(cls)
        self._window = window
        self._seen = seen
        return self

    def notify_changed(self) -> None:
        self._seen.append(self._window.status)
