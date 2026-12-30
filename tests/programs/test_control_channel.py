"""Tests for the single-writer control channel over the playback source."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

import pytest

from punt_vox.daemon.programs import Part
from punt_vox.daemon.programs.active_context import ActiveContext, ActiveSelection
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.control_channel import ControlChannel
from punt_vox.daemon.programs.guard import GuardViolationError
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.playback_signal import Rotate, StepBack, StepForward
from punt_vox.daemon.programs.select_signal import SwitchSelection
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.suspension import PlaybackSuspension

from ._mpv_fakes import FakePlayer

if TYPE_CHECKING:
    from punt_vox.daemon.programs.playback_source import PlaybackSource


@final
class _ChangeRecorder:
    """A ChangeListener that counts change notifications."""

    __slots__ = ("count",)
    count: int

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.count = 0
        return self

    def notify_changed(self) -> None:
        self.count += 1


def _switch_to(channel: ControlChannel, playback: SelectionPlayback) -> SwitchSelection:
    """Build the switch the service posts on ``play``."""
    active = ActiveSelection(playback.selection, "radio")
    return SwitchSelection(channel, ActiveContext(Path("/music")), playback, active)


def _advance(playback: SelectionPlayback) -> Rotate:
    """Return the advance the loop posts when the playing part ends."""
    assert playback.cue is not None
    channel = ControlChannel(IdlePlayback())
    off = TurnOff(channel, ActiveContext(Path("/music")), IdlePlayback())
    return Rotate(playback.cue, PlaybackSuspension(FakePlayer()), off)


class TestSingleWriter:
    async def test_applies_a_command(self, rotating: SelectionPlayback) -> None:
        channel = ControlChannel(IdlePlayback())
        channel.post(_switch_to(channel, rotating))
        await channel.apply_next()
        assert channel.source is rotating

    async def test_changed_event_set_after_apply(
        self, rotating: SelectionPlayback
    ) -> None:
        channel = ControlChannel(rotating)
        channel.post(_advance(rotating))
        await channel.apply_next()
        assert channel.changed.is_set()

    async def test_change_signal_fires_after_an_applied_command(
        self, rotating: SelectionPlayback
    ) -> None:
        # The scene re-push rides the single writer: after a command is applied
        # (serialized with the state it reports), the change signal fires once.
        channel = ControlChannel(rotating)
        signal = ChangeSignal()
        recorder = _ChangeRecorder()
        signal.subscribe(recorder)
        channel.attach_change_signal(signal)
        channel.post(_advance(rotating))
        await channel.apply_next()
        assert recorder.count == 1

    async def test_stop_goes_idle(self, rotating: SelectionPlayback) -> None:
        channel = ControlChannel(rotating)
        channel.post(TurnOff(channel, ActiveContext(Path("/music")), IdlePlayback()))
        await channel.apply_next()
        assert channel.source.is_off

    async def test_steps_after_a_queued_stop_are_refused(
        self, rotating: SelectionPlayback
    ) -> None:
        channel = ControlChannel(rotating)
        channel.post(TurnOff(channel, ActiveContext(Path("/music")), IdlePlayback()))
        assert channel.post(StepForward()) is False


class TestAppliedInterrupt:
    async def test_an_applied_skip_fires_the_interrupt(
        self, rotating: SelectionPlayback
    ) -> None:
        channel = ControlChannel(rotating)
        channel.interrupt.clear()
        channel.post(_advance(rotating))
        await channel.apply_next()
        assert channel.interrupt.is_set()


class TestBoundaryStepDoesNotInterrupt:
    """A next at the last pool slot is a no-op (T5); a prev at the first is not.

    ``StepForward`` declares ``interrupts``, but at the last slot the cursor does
    not move. If the interrupt fired anyway, the loop would kill and
    reload the current part from the start -- a silent restart of a track the user
    expected to keep playing. ``changed`` still fires so the loop is never blocked.
    """

    @staticmethod
    def _two_track_replay() -> SelectionPlayback:
        selection = Selection.from_albums(
            [("album-a", (Part("001.mp3", 1), Part("002.mp3", 2)))]
        )
        return SelectionPlayback(selection)

    async def test_next_at_last_slot_does_not_interrupt(self) -> None:
        source = self._two_track_replay()
        source.step_forward()  # advance to the last slot (position 2 of 2)
        channel = ControlChannel(source)
        channel.interrupt.clear()
        channel.post(StepForward())
        await channel.apply_next()
        assert not channel.interrupt.is_set()  # the last part keeps playing
        assert channel.changed.is_set()  # but the loop is still woken

    async def test_prev_at_first_slot_interrupts_to_restart_it(self) -> None:
        source = self._two_track_replay()  # begins at the first slot
        channel = ControlChannel(source)
        channel.interrupt.clear()
        channel.post(StepBack())
        await channel.apply_next()
        assert channel.interrupt.is_set()  # the loop loads the first part again
        assert channel.changed.is_set()

    async def test_a_step_that_moves_still_interrupts(self) -> None:
        # Positive control: a next that MOVES the cursor still interrupts.
        source = self._two_track_replay()  # at the first slot; next moves to 2
        channel = ControlChannel(source)
        channel.interrupt.clear()
        channel.post(StepForward())
        await channel.apply_next()
        assert channel.interrupt.is_set()  # a real advance interrupts as before


@final
@dataclass(frozen=True, slots=True)
class _Boom:
    """A control signal whose ``apply`` raises -- a bug, not a lost race."""

    error: Exception

    @property
    def interrupts(self) -> bool:
        return False

    def apply(self, source: PlaybackSource, /) -> bool:
        raise self.error


class TestWriterSurvivesFailures:
    """A non-guard failure surfaces at ERROR, never masquerades as a race,
    and always sets ``changed`` so the playback loop can never block forever."""

    async def test_guard_violation_is_swallowed_and_logs_the_source(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        channel = ControlChannel(IdlePlayback())
        with caplog.at_level(logging.INFO):
            channel.post(_Boom(GuardViolationError("rotate after off")))
            await channel.apply_next()  # a benign race -> does NOT raise
        assert channel.changed.is_set()
        messages = [r.getMessage() for r in caplog.records]
        assert any("lost race" in m and "IdlePlayback" in m for m in messages)

    async def test_plain_valueerror_is_not_swallowed_as_a_race(
        self,
    ) -> None:
        # A corrupt-successor ValueError is a bug, not a race -- it propagates
        # (to the serve guard), and is NOT logged as a lost race.
        channel = ControlChannel(IdlePlayback())
        channel.post(_Boom(ValueError("S13: corrupt successor")))
        with pytest.raises(ValueError, match="corrupt successor"):
            await channel.apply_next()
        assert channel.changed.is_set()  # still woke the loop

    async def test_unexpected_error_sets_changed_and_propagates(self) -> None:
        channel = ControlChannel(IdlePlayback())
        channel.post(_Boom(RuntimeError("kaboom")))
        with pytest.raises(RuntimeError, match="kaboom"):
            await channel.apply_next()
        assert channel.changed.is_set()  # the finally always wakes the loop

    async def test_serve_survives_a_crash_and_applies_the_next_command(
        self, rotating: SelectionPlayback, caplog: pytest.LogCaptureFixture
    ) -> None:
        channel = ControlChannel(IdlePlayback())
        server = asyncio.create_task(channel.serve())
        with caplog.at_level(logging.ERROR):
            channel.post(_Boom(RuntimeError("kaboom")))  # crashes the apply
            channel.post(_switch_to(channel, rotating))  # the writer must get here
            await channel.join()
        server.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await server
        # The sole writer survived the crash and applied the next command.
        assert channel.source is rotating
        assert any(
            "unexpected error" in r.getMessage() and r.levelno == logging.ERROR
            for r in caplog.records
        )
