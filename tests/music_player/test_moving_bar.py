"""The bar moves each second in an open window, and nothing else is sent for it.

These run the real player and publisher against a fake lux that keeps what it was sent.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, cast, final

import pytest
from _lux_display_fake import FakeDisplay, NothingPainted
from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.model.frame_generation import FrameGeneration
from punt_lux.wire.operations import Ok, OpError, SceneShown

from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.daemon.music_player import lux_scene_publisher
from punt_vox.daemon.music_player.lux_scene_publisher import LuxScenePublisher
from punt_vox.daemon.music_player.player import MusicPlayer

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import RenderRequest, UpdateRequest

    from punt_vox.core.types.programs.status import ProgramStatus
    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]
    type PlayingFactory = Callable[[Album, int, int], ProgramStatus]


@final
class _Lux(NothingPainted):
    """The scene and frame verbs of a lux client, and what they were called with."""

    def __init__(self) -> None:
        self.shown = 0
        self.has_tracks = False
        self.patched: list[set[str]] = []
        self.is_away = False
        self.refuses = False
        self.attempts = 0
        self.calls: list[tuple[str, float]] = []  # each verb, and when it came
        self.display = FakeDisplay()

    @property
    def scene(self) -> _Lux:
        return self

    @property
    def frame(self) -> _Lux:
        return self

    async def show(self, request: RenderRequest) -> SceneShown | OpError:
        self._reach("show")
        if self.refuses:
            return OpError(code="fault", reason="an unexpected error")
        self.shown += 1
        self.has_tracks = "Reading the tracks" not in str(request.elements)
        return SceneShown(scene_id=request.scene_id)

    async def update(self, scene_id: str, request: UpdateRequest) -> Ok | OpError:
        self._reach("update")
        if self.refuses:
            return OpError(code="fault", reason="an unexpected error")
        wire = cast("list[dict[str, object]]", request.model_dump()["patches"])
        self.patched.append({str(patch["id"]) for patch in wire})
        self.has_tracks |= "music.playing" in self.patched[-1]
        return Ok()

    async def remove(self, frame_id: str) -> Ok | OpError:
        return Ok()

    def _reach(self, verb: str) -> None:
        self.attempts += 1
        self.calls.append((verb, time.monotonic()))
        if self.is_away:
            msg = "lux is away"
            raise HubUnavailableError(msg)


@final
class _Service:
    """A player service whose status the test moves, counting the catalog reads."""

    def __init__(self, status: ProgramStatus, albums: tuple[Album, ...]) -> None:
        self.playing = status
        self.catalog_reads = 0
        self._albums = albums

    def status(self, *, user_pause_only: bool) -> ProgramStatus:
        return self.playing

    def catalog_albums(self) -> tuple[Album, ...]:
        self.catalog_reads += 1
        return self._albums


@final
class _Window:
    """An open window over a track that is being played."""

    def __init__(self, service: _Service) -> None:
        self.lux = _Lux()
        self.service = service
        self.publisher = LuxScenePublisher(lambda: cast("LuxClient", self.lux))
        self.player = MusicPlayer(service, self.publisher)

    async def until(self, is_so: Callable[[], bool]) -> None:
        """Wait for something that has to happen, however slow the machine is."""
        async with asyncio.timeout(30):
            while not is_so():
                await asyncio.sleep(0.01)

    async def settle(self) -> None:
        """Let the read of the tracks reach the window, then forget what was sent."""
        await self.until(lambda: self.lux.has_tracks)
        self.forget()

    def forget(self) -> None:
        """Forget what was sent up to now."""
        self.lux.patched.clear()
        self.lux.attempts = 0

    async def is_quiet(self) -> bool:
        """Return whether nothing is sent for longer than a second."""
        self.forget()
        await asyncio.sleep(1.3)
        return self.lux.attempts == 0


@pytest.fixture
def playing(album_of: AlbumFactory, playing_of: PlayingFactory) -> _Service:
    """Return a service that plays track 2."""
    album = album_of("aa11bb", name="Night Drive")
    return _Service(playing_of(album, 2, 3), (album,))


@asynccontextmanager
async def _open(service: _Service) -> AsyncGenerator[_Window]:
    """Open the window half a second into the track."""
    window = _Window(service)
    start = PlaybackPosition(500, 195_000, True, time.monotonic())
    service.playing = replace(service.playing, position=start)
    pushing = asyncio.create_task(window.publisher.run())
    await window.player.install()
    await window.settle()
    try:
        yield window
    finally:
        window.player.close()
        pushing.cancel()
        await asyncio.wait({pushing})


async def test_each_second_sends_the_bar_and_nothing_else(playing: _Service) -> None:
    async with _open(playing) as window:
        reads = playing.catalog_reads
        await window.until(lambda: len(window.lux.patched) == 3)
        assert window.lux.patched == [{"music.progress"}] * 3
        assert window.lux.shown == 1
        assert playing.catalog_reads == reads


async def test_a_second_is_not_a_line_in_the_log(
    playing: _Service, caplog: pytest.LogCaptureFixture
) -> None:
    async with _open(playing) as window:
        caplog.clear()
        with caplog.at_level("INFO"):
            await window.until(lambda: len(window.lux.patched) == 2)
        assert caplog.messages == []


async def test_a_new_reading_of_the_player_is_used_at_the_next_second(
    playing: _Service,
) -> None:
    async with _open(playing) as window:
        stalled = PlaybackPosition(60_000, 195_000, False, time.monotonic())
        playing.playing = replace(playing.playing, position=stalled)
        await window.until(lambda: {"music.progress"} in window.lux.patched)
        assert await window.is_quiet()


async def test_a_pause_sends_the_pause_and_then_nothing(playing: _Service) -> None:
    async with _open(playing) as window:
        held = PlaybackPosition(900, 195_000, False, time.monotonic())
        playing.playing = replace(playing.playing, paused=True, position=held)
        window.player.notify_changed()
        await window.until(
            lambda: any("music.transport" in ids for ids in window.lux.patched)
        )
        assert await window.is_quiet()


async def test_a_closed_window_is_sent_nothing(playing: _Service) -> None:
    async with _open(playing) as window:
        await window.publisher.end("vox.music", FrameGeneration(boot="b", serial=1))
        assert await window.is_quiet()


async def test_a_window_reopened_while_playing_moves_again(playing: _Service) -> None:
    async with _open(playing) as window:
        await window.publisher.end("vox.music", FrameGeneration(boot="b", serial=1))
        await window.player.install()
        await window.until(lambda: window.lux.shown == 2)
        window.forget()
        await window.until(lambda: {"music.progress"} in window.lux.patched)


async def test_the_bar_waits_while_lux_is_away_and_moves_when_it_is_back(
    playing: _Service,
) -> None:
    async with _open(playing) as window:
        window.lux.is_away = True
        await window.until(lambda: window.lux.attempts > 0)
        # From here on only the retries call lux, later each time.
        await window.until(lambda: not window.publisher.is_watched)
        window.lux.is_away = False
        await window.until(lambda: window.publisher.is_watched)
        window.forget()
        await window.until(lambda: {"music.progress"} in window.lux.patched)


async def test_the_bar_goes_on_by_itself_once_lux_takes_pushes_again(
    playing: _Service,
) -> None:
    async with _open(playing) as window:
        window.lux.refuses = True
        await window.until(lambda: not window.publisher.is_watched)
        window.lux.refuses = False
        window.forget()
        await window.until(lambda: {"music.progress"} in window.lux.patched)


async def test_a_scene_lux_goes_on_refusing_is_sent_later_each_time(
    playing: _Service, caplog: pytest.LogCaptureFixture
) -> None:
    async with _open(playing) as window:
        window.lux.refuses = True
        await window.until(lambda: not window.publisher.is_watched)
        calls, refused = window.lux.calls, len(window.lux.calls) - 1
        caplog.clear()
        with caplog.at_level("INFO"):
            await window.until(lambda: len(calls) >= refused + 5)
        assert caplog.messages == []
    # Two calls for each retry: the check and the scene.
    verbs, times = zip(*calls[refused : refused + 5], strict=True)
    assert verbs[1:] == ("update", "show") * 2
    # A busy machine makes a wait longer, never shorter. The bar, which moves each
    # second, would make the second one shorter if it sent anything.
    assert times[1] - times[0] >= lux_scene_publisher._RETRY_SECONDS == 1
    assert times[3] - times[2] >= 2
