"""Tests for ``LookReader`` -- alone, and through the publisher that draws for it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import replace
from typing import TYPE_CHECKING, cast, final

import pytest
from _lux_display_fake import FakeDisplay
from _waiting import until
from punt_lux.wire.model.frame_generation import FrameGeneration
from punt_lux.wire.operations import Ok, OpError, RenderRequest, SceneShown

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player import look_reader
from punt_vox.daemon.music_player.look_reader import LookReader
from punt_vox.daemon.music_player.lux_scene_publisher import LuxScenePublisher
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.music_player.window_look import PALETTES, WindowLook
from punt_vox.daemon.music_player.window_size import WindowSize
from punt_vox.daemon.programs.album_id import AlbumId

from . import design

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import UpdateRequest
    from punt_lux.wire.operations.inspect_scope import InspectScope
    from punt_lux.wire.operations.query_inspection import SceneInspection

_SOURCE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_PLAYING = PlayerView(PlayerMode.PLAYING, _SOURCE, NowPlaying(index=2, of=3))
_CLICK_WAITS = look_reader._CLICK_WAITS_SECONDS


@pytest.fixture(autouse=True)
def _patient(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a click wait for the answer of lux, however slow the machine is."""
    monkeypatch.setattr(look_reader, "_CLICK_WAITS_SECONDS", 30)


@pytest.fixture
def gives_up(monkeypatch: pytest.MonkeyPatch, _patient: None) -> None:
    """Let a click wait only as long as it does for the user."""
    monkeypatch.setattr(look_reader, "_CLICK_WAITS_SECONDS", _CLICK_WAITS)


@final
class _Window:
    """A lux with the user's text size, which records what is drawn in it."""

    def __init__(self, font_scale: float) -> None:
        self.scene = self.frame = self
        self.display = FakeDisplay(font_scale)
        self.widths: list[object] = []
        self.colors: list[object] = []
        self.pushes = 0
        self.is_behind = False
        self.publisher = LuxScenePublisher(lambda: cast("LuxClient", self))

    async def show(self, request: RenderRequest) -> SceneShown:
        self.pushes += 1
        self._draw(design.find(request.elements, ProgressBar.ELEMENT_ID))
        return SceneShown(scene_id=request.scene_id)

    async def update(self, scene_id: str, request: UpdateRequest) -> SceneShown:
        self.pushes += 1
        for patch in request.to_wire():
            if patch["id"] == ProgressBar.ELEMENT_ID:
                self._draw(cast("dict[str, object]", patch["set"]))
        return SceneShown(scene_id=scene_id)

    def _draw(self, bar: dict[str, object]) -> None:
        """Keep what is new of the bar: its width, its colour or both."""
        if "width" in bar:
            self.widths.append(bar["width"])
        if "commands" in bar:
            self.colors.append(design.commands(bar)[0]["color"])

    async def inspect(
        self, scene_id: str, facts: InspectScope
    ) -> SceneInspection | OpError:
        """Return what is painted, or once what was before the last push."""
        if not self.widths:
            return OpError(code="not_found", reason="nothing is shown")
        widths = self.widths[-2:] if self.is_behind else self.widths[-1:]
        self.is_behind = False
        painted = self.display.paint(
            scene_id, [{"id": ProgressBar.ELEMENT_ID, "width": widths[0]}]
        )
        painted.elements[0].resolved_props["width"] = widths[-1]
        return painted

    async def remove(self, frame_id: str) -> Ok:
        return Ok()

    async def close(self) -> None:
        """Close the window as the user does, who waits for nothing."""
        generation = FrameGeneration(boot="b", serial=1)
        async with asyncio.timeout(1):
            await self.publisher.end(AlbumListScene.FRAME_ID, generation)

    async def deliver(self, done: Callable[[], bool] | None = None) -> None:
        """Run the publisher until ``done()``, or a while to see that nothing comes."""
        task = asyncio.create_task(self.publisher.run())
        await (until(done) if done else asyncio.sleep(0.3))
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def open(self) -> None:
        """Click the menu entry and wait for the first scene."""
        self.publisher.reinstall(AlbumListScene((), _PLAYING).render_request)
        await self.deliver(lambda: self.pushes > 0)

    async def change(self, done: Callable[[], bool] | None = None) -> None:
        """Report that something changed, and deliver what comes of it."""
        self.publisher.submit(AlbumListScene((), _PLAYING).render_request)
        await self.deliver(done)


@contextlib.asynccontextmanager
async def _reader(window: _Window, told: list[str]) -> AsyncGenerator[LookReader]:
    """Run a reader of ``window`` that adds to ``told`` when the size is new."""
    reader = LookReader(
        lambda: cast("LuxClient", window), lambda: told.append("new"), lambda: True
    )
    task = asyncio.create_task(reader.run())
    yield reader
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


class TestTheReaderAlone:
    """It answers with what it read last, and tells once of a size that is new."""

    async def test_a_new_size_is_told_once(self) -> None:
        told: list[str] = []
        async with _reader(_Window(font_scale=2.0), told) as reader:
            assert reader.look == WindowLook()
            await reader.settle()
            await reader.settle()
            assert (reader.look, told) == (WindowLook(WindowSize(2.0)), ["new"])

    @pytest.mark.usefixtures("gives_up")
    async def test_a_display_that_does_not_answer_holds_no_click_up(self) -> None:
        told: list[str] = []
        window = _Window(font_scale=2.0)
        window.display.answers.clear()
        async with _reader(window, told) as reader, asyncio.timeout(5):
            await reader.settle()
            assert (reader.look, told) == (WindowLook(), [])


class TestTheWindowTakesTheUsersTextSize:
    """The publisher asks lux for the size and draws the scene for it."""

    async def test_the_first_scene_is_already_drawn_for_it(self) -> None:
        window = _Window(font_scale=2.0)
        await window.open()
        assert window.widths == [151]

    async def test_a_size_the_user_changes_reaches_the_open_window(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        window.display.font_scale = 2.0
        await window.change(lambda: len(window.widths) == 2)
        assert window.widths == [321, 151]

    async def test_a_closed_window_asks_for_nothing(self) -> None:
        window = _Window(font_scale=2.0)
        await window.change()
        assert (window.display.asked, window.widths) == (0, [])

    @pytest.mark.parametrize("away", [False, True])
    async def test_the_last_size_stays_when_lux_does_not_say(
        self, away: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        window = _Window(font_scale=2.0)
        await window.open()
        window.display.down = away
        window.display.refusal = OpError(code="timeout", reason="no answer")
        with caplog.at_level(logging.WARNING):
            await window.change(lambda: bool(caplog.records))
            await window.change()
        assert window.widths == [151]
        # Said once, however often it is asked while the bar moves.
        assert [r.getMessage().count("text size") for r in caplog.records] == [1]


class TestADisplayThatIsSlowToSayItsTextSize:
    """Only the size waits for it: not a push, a close or, for long, a click."""

    async def test_a_push_goes_out_before_the_answer(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        window.display.answers.clear()
        before = window.display.asked
        task = asyncio.create_task(window.publisher.run())
        third, first = (
            AlbumListScene(
                (), replace(_PLAYING, now_playing=NowPlaying(index=index, of=3))
            ).render_request
            for index in (3, 1)
        )
        window.publisher.submit(third)
        await until(lambda: window.pushes == 2 and window.display.asked > before)
        window.publisher.submit(first)
        await until(lambda: window.pushes == 3)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_a_close_does_not_wait(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        window.display.answers.clear()
        before = window.display.asked
        task = asyncio.create_task(window.publisher.run())
        view = replace(_PLAYING, now_playing=NowPlaying(index=3, of=3))
        window.publisher.submit(AlbumListScene((), view).render_request)
        await until(lambda: window.display.asked > before)
        await window.close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    @pytest.mark.usefixtures("gives_up")
    async def test_a_click_opens_the_window_all_the_same(self) -> None:
        window = _Window(font_scale=2.0)
        window.display.answers.clear()
        task = asyncio.create_task(window.publisher.run())
        window.publisher.reinstall(AlbumListScene((), _PLAYING).render_request)
        await until(lambda: len(window.widths) == 1)
        assert window.widths == [321]
        window.display.answers.set()
        await until(lambda: len(window.widths) == 2)
        assert window.widths == [321, 151]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_a_window_closed_before_the_answer_stays_closed(self) -> None:
        window = _Window(font_scale=1.0)
        window.display.answers.clear()
        task = asyncio.create_task(window.publisher.run())
        window.publisher.reinstall(AlbumListScene((), _PLAYING).render_request)
        await until(lambda: window.display.asked == 1)
        await window.close()
        window.display.answers.set()
        await asyncio.sleep(0.02)
        assert window.widths == []
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class TestTheRoomTheWindowReallyHas:
    """The painted window says how wide it is and what the desktop enlarges."""

    async def test_a_window_the_user_made_narrower_gets_a_narrower_drawing(
        self,
    ) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        window.display.frame_width = 400
        await window.change(lambda: len(window.widths) == 2)
        assert window.widths == [321, 177]

    async def test_the_scale_of_the_desktop_counts(self) -> None:
        window = _Window(font_scale=1.0)
        window.display.desktop_scale = 2.0
        await window.open()
        await window.change(lambda: len(window.widths) == 2)
        assert window.widths == [321, 151]

    async def test_a_picture_not_painted_yet_moves_nothing(self) -> None:
        window = _Window(font_scale=1.0)
        window.display.desktop_scale = 2.0
        await window.open()
        await window.change(lambda: len(window.widths) == 2)
        window.is_behind = True
        await window.change()
        assert window.widths == [321, 151]


class TestAnOpenWindowThatStandsStill:
    """Nothing is pushed while paused, so lux is asked every so often."""

    _DARK = PALETTES["dark"].rest
    _LIGHT = PALETTES["light"].rest

    @pytest.fixture(autouse=True)
    def _often(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(look_reader, "_EVERY_SECONDS", 0.02)

    async def test_the_first_scene_has_the_colours_of_the_theme(self) -> None:
        window = _Window(font_scale=1.0)
        window.display.theme = "light"
        await window.open()
        assert window.colors == [self._LIGHT]

    async def test_a_theme_the_user_changes_reaches_it(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        window.display.theme = "light"
        await window.deliver(lambda: len(window.colors) == 2)
        assert window.colors == [self._DARK, self._LIGHT]

    async def test_a_width_the_user_changes_reaches_it(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        window.display.frame_width = 400
        await window.deliver(lambda: len(window.widths) == 2)
        assert window.widths == [321, 177]

    async def test_nothing_is_pushed_when_nothing_changed(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        before = window.display.asked
        await window.deliver(lambda: window.display.asked > before + 2)
        assert window.pushes == 1

    @pytest.mark.parametrize("away", [False, True])
    async def test_a_failed_read_keeps_the_theme(self, away: bool) -> None:
        window = _Window(font_scale=1.0)
        window.display.theme = "light"
        await window.open()
        window.display.down = away
        window.display.refusal = OpError(code="timeout", reason="no answer")
        await window.deliver()
        assert (window.colors, window.pushes) == ([self._LIGHT], 1)

    async def test_a_closed_window_is_asked_nothing(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        await window.close()
        before = window.display.asked
        await window.deliver()
        assert window.display.asked == before


def test_two_seconds_pass_between_two_questions() -> None:
    assert look_reader._EVERY_SECONDS == 2


def test_a_click_waits_longer_than_lux_takes_to_answer() -> None:
    # Lux answers in 60 to 190 ms.
    assert _CLICK_WAITS > 0.19
