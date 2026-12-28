"""The bar and the controls fit the window at every text size lux can have."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast, final

import pytest
from _lux_display_fake import FakeDisplay
from punt_lux.wire.model.frame_generation import FrameGeneration
from punt_lux.wire.operations import Ok, OpError, RenderRequest, SceneShown

from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.controls_place import ControlsPlace
from punt_vox.daemon.music_player.lux_scene_publisher import LuxScenePublisher
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.music_player.transport_row import TransportRow
from punt_vox.daemon.music_player.window_size import WindowSize
from punt_vox.daemon.programs.album_id import AlbumId

from . import design

if TYPE_CHECKING:
    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import UpdateRequest
    from punt_lux.wire.operations.inspect_scope import InspectScope
    from punt_lux.wire.operations.query_inspection import SceneInspection

_SOURCE = PlayingSource("night-drive", "Night Drive", AlbumId("aa11bb"))
_PLAYING = PlayerView(PlayerMode.PLAYING, _SOURCE, NowPlaying(index=2, of=3))
_COVERED = replace(_PLAYING, source=replace(_SOURCE, cover=Path("/covers/a.png")))
_PLACES = {"wide": (_PLAYING, design.WIDE), "covered": (_COVERED, design.BESIDE_COVER)}

# Text sizes with the width of the table and of the column beside a cover, as measured
# in lux: its default, two others, and the one of the design.
_ROOM = {
    1.0: (662, 325),
    12.5 / 10.5: (658, 322),
    design.ENLARGED: (650, 316),
    20 / 10.5: (638, 308),
}


def _bar_width(arrangement: str, scale: float) -> int:
    """Return how wide the bar is to be: in the design it ends 4 short of a column."""
    table, column = _ROOM[scale]
    return table if arrangement == "wide" else column - 4


def _across(box: tuple[float, ...], shift: float) -> tuple[float, ...]:
    """Return ``box`` moved to the right by ``shift``."""
    left, top, right, bottom = box
    return left + shift, top, right + shift, bottom


@pytest.mark.parametrize("scale", _ROOM)
@pytest.mark.parametrize("arrangement", _PLACES)
class TestEveryTextSize:
    """What a drawing measures on the screen is its own size times the text's."""

    def test_the_bar_fills_the_width(self, arrangement: str, scale: float) -> None:
        view, place = _PLACES[arrangement]
        drawing = ProgressBar(ControlsPlace.of(view, WindowSize(scale))).to_dict()
        bar, *times = design.commands(drawing)

        width = _bar_width(arrangement, scale)
        left, top, _, bottom = place.bar
        assert design.box([bar], enlarged=scale) == pytest.approx(
            (left, top, width, bottom), abs=0.5
        )
        _, right = (design.corner(time, enlarged=scale)[0] for time in times)
        # "0:00" is 37 pixels wide at the size of the design.
        end = right + 37 * scale / design.ENLARGED
        assert width - end == pytest.approx(place.bar[2] - place.times[1], abs=0.5)
        assert width <= cast("int", drawing["width"]) * scale < width + scale

    def test_the_controls_keep_their_size_and_height_and_spread_over_the_width(
        self, arrangement: str, scale: float
    ) -> None:
        view, place = _PLACES[arrangement]
        bar = ProgressBar(ControlsPlace.of(view, WindowSize(scale))).to_dict()
        top = cast("int", bar["height"]) + design.GAP
        row = design.commands(TransportRow(view, WindowSize(scale)).to_dict())
        shapes = [c for c in row if c["cmd"] != "text"]

        wider = _bar_width(arrangement, scale) - place.bar[2]
        # Across the window the three stay together; beside a cover they reach its ends.
        outer = (wider / 2, wider / 2) if arrangement == "wide" else (0, wider)
        for drawn, designed, shift in (
            (shapes[:2], place.previous, outer[0]),
            (shapes[2:-2], place.play, wider / 2),
            (shapes[-2:], place.following, outer[1]),
        ):
            assert design.box(drawn, top, enlarged=scale) == pytest.approx(
                _across(designed, shift), abs=0.5
            )

    def test_the_times_end_above_the_controls(
        self, arrangement: str, scale: float
    ) -> None:
        view, place = _PLACES[arrangement]
        bar = ProgressBar(ControlsPlace.of(view, WindowSize(scale))).to_dict()
        *_, time = design.commands(bar)
        line = 14 * scale  # a line of text at the default size is 14 pixels high

        assert design.corner(time, enlarged=scale)[1] + line <= place.play[1]
        assert (cast("int", bar["height"]) + design.GAP) * scale <= place.play[1]


@final
class _Window:
    """A lux with the user's text size, which records what is drawn in it."""

    def __init__(self, font_scale: float) -> None:
        self.scene = self.frame = self
        self.display = FakeDisplay(font_scale)
        self.widths: list[object] = []
        self.pushes = 0
        self.is_behind = False
        self.publisher = LuxScenePublisher(lambda: cast("LuxClient", self))

    async def show(self, request: RenderRequest) -> SceneShown:
        self.pushes += 1
        bar = next(e for e in request.elements if e["id"] == ProgressBar.ELEMENT_ID)
        self.widths.append(bar["width"])
        return SceneShown(scene_id=request.scene_id)

    async def update(self, scene_id: str, request: UpdateRequest) -> SceneShown:
        self.pushes += 1
        for patch in request.to_wire():
            if patch["id"] == ProgressBar.ELEMENT_ID:
                self.widths.append(cast("dict[str, object]", patch["set"])["width"])
        return SceneShown(scene_id=scene_id)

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

    async def deliver(self, seconds: float = 0.02) -> None:
        """Let the publisher send what it holds."""
        task = asyncio.create_task(self.publisher.run())
        await asyncio.sleep(seconds)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def open(self) -> None:
        """Click the menu entry."""
        self.publisher.reinstall(AlbumListScene((), _PLAYING).render_request)
        await self.deliver()

    async def change(self) -> None:
        """Report that something changed, and let a new size be read twice."""
        self.publisher.submit(AlbumListScene((), _PLAYING).render_request)
        await self.deliver(0.3)


class TestTheWindowTakesTheUsersTextSize:
    """The publisher asks lux for the size and draws the scene for it."""

    async def test_the_first_scene_is_already_drawn_for_it(self) -> None:
        window = _Window(font_scale=2.0)
        await window.open()
        assert window.widths == [318]

    async def test_a_size_the_user_changes_reaches_the_open_window(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        window.display.font_scale = 2.0
        await window.change()
        assert window.widths == [662, 318]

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
            await window.change()
            await window.change()
        assert window.widths == [318]
        # Said once, however often it is asked while the bar moves.
        assert [r.getMessage().count("text size") for r in caplog.records] == [1]


class TestADisplayThatIsSlowToSayItsTextSize:
    """Only the size waits for it: not a push, a close or, for long, a click."""

    async def test_a_push_goes_out_before_the_answer(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        window.display.answers.clear()
        task = asyncio.create_task(window.publisher.run())
        await asyncio.sleep(0.02)
        for index in (3, 1):
            view = replace(_PLAYING, now_playing=NowPlaying(index=index, of=3))
            window.publisher.submit(AlbumListScene((), view).render_request)
            await asyncio.sleep(0.02)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert window.pushes == 3

    async def test_a_close_does_not_wait(self) -> None:
        window = _Window(font_scale=1.0)
        await window.open()
        window.display.answers.clear()
        task = asyncio.create_task(window.publisher.run())
        view = replace(_PLAYING, now_playing=NowPlaying(index=3, of=3))
        window.publisher.submit(AlbumListScene((), view).render_request)
        await asyncio.sleep(0.02)
        await window.close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_a_click_opens_the_window_all_the_same(self) -> None:
        window = _Window(font_scale=2.0)
        window.display.answers.clear()
        task = asyncio.create_task(window.publisher.run())
        window.publisher.reinstall(AlbumListScene((), _PLAYING).render_request)
        await asyncio.sleep(0.6)
        assert window.widths == [662]
        window.display.answers.set()
        await asyncio.sleep(0.3)
        assert window.widths == [662, 318]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_a_window_closed_before_the_answer_stays_closed(self) -> None:
        window = _Window(font_scale=1.0)
        window.display.answers.clear()
        task = asyncio.create_task(window.publisher.run())
        window.publisher.reinstall(AlbumListScene((), _PLAYING).render_request)
        await asyncio.sleep(0.02)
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
        await window.change()
        assert window.widths == [662, 374]

    async def test_the_scale_of_the_desktop_counts(self) -> None:
        window = _Window(font_scale=1.0)
        window.display.desktop_scale = 2.0
        await window.open()
        await window.change()
        assert window.widths == [662, 318]

    async def test_a_picture_not_painted_yet_moves_nothing(self) -> None:
        window = _Window(font_scale=1.0)
        window.display.desktop_scale = 2.0
        await window.open()
        await window.change()
        window.is_behind = True
        await window.change()
        assert window.widths == [662, 318]
