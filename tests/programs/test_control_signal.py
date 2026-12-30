"""Tests for the transport and lifecycle control signals against a playing source."""

from __future__ import annotations

from pathlib import Path

from punt_vox.daemon.programs import Part
from punt_vox.daemon.programs.active_context import ActiveContext, ActiveSelection
from punt_vox.daemon.programs.control_channel import ControlChannel
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.lifecycle_signal import TurnOff
from punt_vox.daemon.programs.playback_signal import Rotate, StepBack, StepForward
from punt_vox.daemon.programs.playback_source import Cue
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.suspension import PlaybackSuspension

from ._mpv_fakes import FakePlayer


def _selection() -> Selection:
    return Selection.from_albums(
        [("album-a", tuple(Part(f"{i:03d}.mp3", i) for i in (1, 2, 3)))]
    )


def _playing() -> SelectionPlayback:
    return SelectionPlayback(_selection())


def _suspension() -> PlaybackSuspension:
    return PlaybackSuspension(FakePlayer())


def _off() -> TurnOff:
    context = ActiveContext(Path("/music"))
    return TurnOff(ControlChannel(IdlePlayback()), context, IdlePlayback())


class TestTurnOff:
    def test_retargets_the_channel_to_idle(self) -> None:
        playback = _playing()
        channel = ControlChannel(playback)
        context = ActiveContext(Path("/music"))
        context.switch(ActiveSelection(_selection(), "radio"))
        idle = IdlePlayback()

        TurnOff(channel, context, idle).apply(playback)

        assert (channel.source, context.current) == (idle, None)


class TestTransport:
    def test_rotate_moves_off_the_playing_part(self) -> None:
        source = _playing()
        before = source.cue
        assert before is not None
        assert Rotate(before, _suspension(), _off()).apply(source) is True
        assert source.playing != before.part

    def test_rotate_for_a_replaced_start_changes_nothing(self) -> None:
        source = _playing()
        ended = source.cue
        assert ended is not None
        source.step_back()  # the same part, started again
        restarted = source.cue
        assert Rotate(ended, _suspension(), _off()).apply(source) is False
        assert source.cue is restarted

    def test_rotate_while_paused_changes_nothing(self) -> None:
        source = _playing()
        ended = source.cue
        assert ended is not None
        suspension = _suspension()
        suspension.pause()
        assert Rotate(ended, suspension, _off()).apply(source) is False
        assert source.cue is ended

    def test_step_forward_moves_to_the_next_part(self) -> None:
        source = _playing()
        assert StepForward().apply(source) is True

    def test_step_back_at_the_first_part_takes_effect(self) -> None:
        assert StepBack().apply(_playing()) is True

    def test_steps_on_the_idle_source_are_no_ops(self) -> None:
        idle = IdlePlayback()
        assert (StepForward().apply(idle), StepBack().apply(idle)) == (False, False)


class TestInterrupts:
    def test_every_transport_command_interrupts(self) -> None:
        channel = ControlChannel(IdlePlayback())
        off = TurnOff(channel, ActiveContext(Path("/music")), IdlePlayback())
        commands = (
            Rotate(Cue(Part("001.mp3", 1)), _suspension(), _off()),
            StepForward(),
            StepBack(),
            off,
        )
        assert all(command.interrupts for command in commands)
