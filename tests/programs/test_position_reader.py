"""Tests for ``PositionReader``, named after P1--P5 of the transport model.

The model is ``docs/vox-music-player-transport.tex``. A stand-in for the mpv
connection answers each question when the test lets it, so every order of an answer
and a load, a pause or a crash can be played.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING, Self, cast, final

import pytest

from punt_vox.core.types.programs.mpv_event import MpvResponse
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.mpv import position_reader
from punt_vox.daemon.programs.mpv.position_reader import PositionReader
from punt_vox.daemon.programs.part import Part

from ._held_clock import run_ready_tasks as _settle

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from punt_vox.core.types.programs.mpv_event import MpvCommand
    from punt_vox.core.types.programs.playback_position import PlaybackPosition
    from punt_vox.daemon.programs.mpv.mpv_client import MpvClient

    from ._held_clock import HeldClock

_FIRST = Part("001.mp3", 1)
_SECOND = Part("002.mp3", 2)
_UNAVAILABLE = "property unavailable"


@final
class _Mpv:
    """One mpv connection whose properties, silence and death the test decides."""

    __slots__ = (
        "_answering",
        "_on_motion",
        "_silent_on",
        "alive",
        "asked",
        "error",
        "properties",
    )
    properties: dict[str, object]
    asked: list[str]
    alive: bool
    error: OSError | None  # None: every question gets its answer
    _answering: asyncio.Event
    _silent_on: str
    _on_motion: Callable[[], None]

    def __new__(cls, elapsed: float = 60.0) -> Self:
        self = super().__new__(cls)
        self.properties = {
            "playlist-playing-pos": 0,
            "duration": 195.0,
            "core-idle": False,
            "time-pos": elapsed,
            "speed": 1.0,
        }
        self.asked = []
        self.alive = True
        self.error = None
        self._answering = asyncio.Event()
        self._answering.set()
        self._silent_on = ""
        self._on_motion = lambda: None
        return self

    @property
    def is_ready(self) -> bool:
        return self.alive

    def watch(self, on_motion: Callable[[], None]) -> None:
        self._on_motion = on_motion

    async def request(self, command: MpvCommand) -> MpvResponse:
        """Answer with the property as it was when the question was asked."""
        name = str(command.args[1])
        self.asked.append(name)
        value = self.properties.get(name)
        if name.startswith(self._silent_on):
            await self._answering.wait()
        if self.error is not None:
            raise self.error
        return MpvResponse(1, "success" if value is not None else _UNAVAILABLE, value)

    def change(self, **properties: object) -> None:
        """Change properties as mpv does by itself, and say so."""
        for name, value in properties.items():
            self.properties[name.replace("_", "-")] = value
        self._on_motion()

    def fall_silent(self, on: str = "") -> None:
        """Answer nothing from now on, or only not the question about *on*."""
        self._silent_on = on
        self._answering.clear()

    def answer(self) -> None:
        self._answering.set()


@final
class _Listener:
    """Counts how often the reader said that what it shows has changed."""

    __slots__ = ("count",)
    count: int

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.count = 0
        return self

    def notify_changed(self) -> None:
        self.count += 1


@pytest.fixture
async def reader(clock: HeldClock) -> AsyncIterator[PositionReader]:
    """Yield a running reader that asks again by itself only after a minute."""
    assert time.monotonic() == clock.now  # the reader lives by the test's clock
    reader = PositionReader(60.0)
    task = asyncio.create_task(reader.run())
    yield reader
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def _follow(reader: PositionReader, part: Part, mpv: _Mpv) -> None:
    reader.follow(part, cast("MpvClient", mpv))


def _shown(reader: PositionReader, part: Part = _FIRST) -> PlaybackPosition:
    position = reader.position_for(part)
    assert position is not None
    return position


class TestP1OnlyOfALoadedPart:
    async def test_a_loaded_part_is_measured_at_once(
        self, reader: PositionReader, clock: HeldClock
    ) -> None:
        _follow(reader, _FIRST, _Mpv(elapsed=72.5))
        await _settle()
        shown = _shown(reader)
        assert (shown.elapsed_ms, shown.duration_ms) == (72_500, 195_000)
        assert shown.advancing
        assert shown.measured_at == clock.now

    async def test_nothing_is_shown_before_a_part_is_loaded(
        self, reader: PositionReader
    ) -> None:
        await _settle()
        assert reader.position_for(_FIRST) is None
        assert reader.position_for(None) is None

    async def test_another_part_has_no_position(self, reader: PositionReader) -> None:
        _follow(reader, _FIRST, _Mpv())
        await _settle()
        assert reader.position_for(_SECOND) is None

    async def test_nothing_is_shown_while_mpv_opens_the_file(
        self, reader: PositionReader
    ) -> None:
        mpv = _Mpv()
        del mpv.properties["time-pos"]
        _follow(reader, _FIRST, mpv)
        await _settle()
        assert reader.position_for(_FIRST) is None
        mpv.change(time_pos=0.1)
        await _settle()
        assert _shown(reader).elapsed_ms == 100

    async def test_nothing_is_shown_of_a_file_mpv_is_about_to_replace(
        self, reader: PositionReader
    ) -> None:
        mpv = _Mpv()
        mpv.properties["playlist-playing-pos"] = -1
        _follow(reader, _FIRST, mpv)
        await _settle()
        assert reader.position_for(_FIRST) is None

    async def test_a_dead_mpv_has_no_position(self, reader: PositionReader) -> None:
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        mpv.alive = False
        assert reader.position_for(_FIRST) is None

    async def test_a_part_that_ended_with_an_error_has_no_position(
        self, reader: PositionReader
    ) -> None:
        """mpv has let go of the file, and the next is loaded only after a wait."""
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        listener = _Listener()
        changes = ChangeSignal()
        changes.subscribe(listener)
        reader.attach_change_signal(changes)
        del mpv.properties["time-pos"], mpv.properties["duration"]
        mpv.change(playlist_playing_pos=-1, core_idle=True)
        await _settle()
        assert reader.position_for(_FIRST) is None
        assert listener.count == 1

    async def test_an_unloaded_part_has_no_position(
        self, reader: PositionReader
    ) -> None:
        _follow(reader, _FIRST, _Mpv())
        await _settle()
        reader.forget()
        assert reader.position_for(_FIRST) is None

    async def test_an_unknown_length_is_none(self, reader: PositionReader) -> None:
        mpv = _Mpv()
        del mpv.properties["duration"]
        _follow(reader, _FIRST, mpv)
        await _settle()
        assert _shown(reader).duration_ms is None


class TestP2APausedPositionStandsStill:
    async def test_a_pause_stops_the_position_without_an_answer(
        self, reader: PositionReader
    ) -> None:
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        mpv.fall_silent()
        reader.hold()
        shown = _shown(reader)
        assert not shown.advancing
        assert shown.at(shown.measured_at + 60) == shown.elapsed_ms

    async def test_an_answer_from_before_the_pause_is_dropped(
        self, reader: PositionReader
    ) -> None:
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        mpv.fall_silent("time-pos")
        mpv.change()  # a question asked while it plays
        await _settle()
        reader.hold()
        mpv.properties["core-idle"] = True
        listener = _Listener()
        changes = ChangeSignal()
        changes.subscribe(listener)
        reader.attach_change_signal(changes)
        mpv.answer()
        await _settle()
        assert not _shown(reader).advancing
        assert listener.count == 0  # at no time did it move again

    async def test_an_empty_buffer_stops_the_position(
        self, reader: PositionReader
    ) -> None:
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        mpv.change(core_idle=True)
        await _settle()
        assert not _shown(reader).advancing

    async def test_a_resume_moves_it_again(self, reader: PositionReader) -> None:
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        reader.hold()
        mpv.change(core_idle=True)
        await _settle()
        mpv.change(core_idle=False)
        await _settle()
        assert _shown(reader).advancing

    async def test_a_resume_moves_it_when_mpv_says_nothing(
        self, reader: PositionReader
    ) -> None:
        """A resume right after the pause: mpv sees no change to report."""
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        reader.hold()
        mpv.properties["core-idle"] = True
        await _settle()
        mpv.properties["core-idle"] = False
        reader.release()
        await _settle()
        assert _shown(reader).advancing

    async def test_an_idle_answer_from_before_the_resume_is_dropped(
        self, reader: PositionReader
    ) -> None:
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        mpv.fall_silent("time-pos")
        mpv.properties["core-idle"] = True
        reader.hold()
        await _settle()  # the question has been told "idle" and waits for the time
        mpv.properties.update({"core-idle": False, "time-pos": 61.0})
        listener = _Listener()
        changes = ChangeSignal()
        changes.subscribe(listener)
        reader.attach_change_signal(changes)
        reader.release()
        mpv.answer()
        await _settle()
        shown = _shown(reader)
        assert (shown.advancing, shown.elapsed_ms) == (True, 61_000)
        assert listener.count == 1

    async def test_a_resume_is_measured_again_soon(
        self, reader: PositionReader, clock: HeldClock
    ) -> None:
        """mpv may still call itself idle when the resume has just reached it."""
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await clock.advance(2)
        mpv.properties["core-idle"] = True
        reader.hold()
        await clock.advance(2)
        reader.release()
        await _settle()
        mpv.properties["core-idle"] = False  # mpv does not say so
        assert not _shown(reader).advancing
        await clock.advance(1)
        assert _shown(reader).advancing

    async def test_a_late_idle_answer_to_a_resume_is_checked_soon(
        self, reader: PositionReader, clock: HeldClock
    ) -> None:
        """It tells how mpv was just after the resume, however late it arrives."""
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await clock.advance(2)
        mpv.properties["core-idle"] = True
        reader.hold()
        await clock.advance(2)
        mpv.fall_silent("core-idle")
        reader.release()
        await _settle()
        mpv.properties["core-idle"] = False  # mpv does not say so
        await clock.advance(1.5)
        mpv.answer()
        await _settle()
        assert not _shown(reader).advancing
        await clock.advance(1)
        assert _shown(reader).advancing

    async def test_a_pause_with_nothing_loaded_is_harmless(
        self, reader: PositionReader
    ) -> None:
        reader.hold()
        reader.release()
        await _settle()
        assert reader.position_for(_FIRST) is None


class TestP3ALateAnswerIsDropped:
    @pytest.mark.parametrize("after", [_SECOND, _FIRST])
    async def test_an_answer_for_the_last_load_is_not_shown_for_the_next(
        self, reader: PositionReader, after: Part
    ) -> None:
        """Also when the same part is started again."""
        mpv = _Mpv(elapsed=180.0)
        mpv.fall_silent("time-pos")
        _follow(reader, _FIRST, mpv)
        await _settle()
        assert mpv.asked[-1] == "time-pos"  # its answer is on its way
        reader.forget()
        del mpv.properties["time-pos"]  # the next file is not open yet
        _follow(reader, after, mpv)
        mpv.answer()
        await _settle()
        assert reader.position_for(after) is None

    async def test_an_answer_that_took_too_long_is_not_shown(
        self, reader: PositionReader, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Nobody knows at which moment of the wait mpv measured."""
        monkeypatch.setattr(position_reader, "_SLOW_ANSWER_SECONDS", -1.0)
        _follow(reader, _FIRST, _Mpv())
        await _settle()
        assert reader.position_for(_FIRST) is None


class TestP4AQuestionDelaysNothing:
    async def test_controls_work_while_mpv_does_not_answer(
        self, reader: PositionReader
    ) -> None:
        mpv = _Mpv()
        mpv.fall_silent()
        _follow(reader, _FIRST, mpv)
        await _settle()
        reader.hold()
        reader.forget()
        fresh = _Mpv(elapsed=5.0)
        _follow(reader, _SECOND, fresh)
        mpv.error = ConnectionError("mpv connection lost")
        mpv.answer()
        await _settle()
        assert _shown(reader, _SECOND).elapsed_ms == 5_000

    @pytest.mark.parametrize("error", [TimeoutError(), ConnectionError("lost")])
    async def test_a_failed_question_leaves_the_last_reading(
        self, reader: PositionReader, error: OSError
    ) -> None:
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        before = _shown(reader)
        mpv.error = error
        mpv.change(time_pos=99.0)
        await _settle()
        assert _shown(reader) == before

    async def test_a_nonsense_answer_leaves_the_last_reading(
        self, reader: PositionReader
    ) -> None:
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        before = _shown(reader)
        mpv.change(time_pos="soon")
        await _settle()
        assert _shown(reader) == before

    async def test_a_defect_in_one_reading_does_not_end_the_reader(
        self, reader: PositionReader, caplog: pytest.LogCaptureFixture
    ) -> None:
        broken = cast("MpvClient", object())
        reader.follow(_FIRST, broken)
        await _settle()
        assert "position" in caplog.text
        _follow(reader, _SECOND, _Mpv())
        await _settle()
        assert _shown(reader, _SECOND).elapsed_ms == 60_000


class TestP5APositionCanAlwaysBeHad:
    async def test_it_is_measured_again_after_the_interval(
        self, reader: PositionReader, clock: HeldClock
    ) -> None:
        mpv = _Mpv(elapsed=10.0)
        _follow(reader, _FIRST, mpv)
        await clock.advance(2)
        mpv.properties["time-pos"] = 20.0  # mpv does not say so
        await clock.advance(60)
        assert _shown(reader).elapsed_ms == 20_000

    async def test_a_part_without_a_reading_is_asked_about_sooner(
        self, reader: PositionReader, clock: HeldClock
    ) -> None:
        mpv = _Mpv()
        mpv.error = TimeoutError()
        _follow(reader, _FIRST, mpv)
        await _settle()
        mpv.error = None
        await clock.advance(1)
        assert reader.position_for(_FIRST) is not None

    async def test_a_start_is_measured_again_soon(
        self, reader: PositionReader, clock: HeldClock
    ) -> None:
        """The sound may stall just after it begins; the first reading misses that."""
        mpv = _Mpv(elapsed=0.0)
        _follow(reader, _FIRST, mpv)
        await _settle()
        mpv.change()  # a second reading right after the first settles nothing
        await _settle()
        mpv.properties["time-pos"] = 0.5  # mpv does not say so
        await clock.advance(1)
        assert _shown(reader).elapsed_ms == 500
        asked = len(mpv.asked)
        await clock.advance(30)
        assert len(mpv.asked) == asked  # from here on only at the interval

    async def test_nothing_is_asked_while_nothing_is_loaded(
        self, reader: PositionReader, clock: HeldClock
    ) -> None:
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        reader.forget()
        await _settle()
        mpv.asked.clear()
        await clock.advance(120)
        assert mpv.asked == []


class TestTheWindowIsTold:
    """Only of a change the clock does not explain."""

    async def test_of_a_first_reading_a_stop_and_a_new_load(
        self, reader: PositionReader
    ) -> None:
        listener = _Listener()
        changes = ChangeSignal()
        changes.subscribe(listener)
        reader.attach_change_signal(changes)
        mpv = _Mpv()
        _follow(reader, _FIRST, mpv)
        await _settle()
        assert listener.count == 1
        mpv.change(time_pos=61.0)
        await _settle()
        assert listener.count == 1
        mpv.change(core_idle=True)
        await _settle()
        assert listener.count == 2
        reader.forget()
        assert listener.count == 3
        reader.forget()
        assert listener.count == 3
