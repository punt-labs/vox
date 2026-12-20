"""Tests for the idle source -- what the daemon holds when nothing plays."""

from __future__ import annotations

from punt_vox.daemon.programs.control_channel import ControlChannel
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.playback_signal import StepBack, StepForward
from punt_vox.daemon.programs.playback_source import PlaybackSource


def test_satisfies_the_playback_source_protocol() -> None:
    assert isinstance(IdlePlayback(), PlaybackSource)


def test_nothing_plays() -> None:
    assert IdlePlayback().playing is None


def test_is_the_off_source() -> None:
    assert IdlePlayback().is_off is True


def test_never_advances_on_a_track_end() -> None:
    assert IdlePlayback().advances_on_end is False


def test_rotate_leaves_nothing_playing() -> None:
    idle = IdlePlayback()
    idle.rotate()
    assert idle.playing is None


def test_refuses_both_steps() -> None:
    idle = IdlePlayback()
    assert (idle.step_forward(), idle.step_back()) == (False, False)


def test_the_channel_refuses_a_user_step_while_idle() -> None:
    channel = ControlChannel(IdlePlayback())
    assert (channel.post(StepForward()), channel.post(StepBack())) == (False, False)


def test_repr_names_the_class() -> None:
    assert repr(IdlePlayback()) == "IdlePlayback()"
