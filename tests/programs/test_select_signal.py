"""Tests for ``SwitchSelection``: a switch retargets the channel to a selection."""

from __future__ import annotations

from pathlib import Path

from punt_vox.daemon.programs import Part
from punt_vox.daemon.programs.active_context import ActiveContext, ActiveSelection
from punt_vox.daemon.programs.control_channel import ControlChannel
from punt_vox.daemon.programs.idle_playback import IdlePlayback
from punt_vox.daemon.programs.rotate_policy import RotatePolicy
from punt_vox.daemon.programs.select_signal import SwitchSelection
from punt_vox.daemon.programs.selection import Selection
from punt_vox.daemon.programs.selection_playback import SelectionPlayback
from punt_vox.daemon.programs.source_projection import SourceProjection


def _selection() -> Selection:
    return Selection.from_albums(
        [("album-a", (Part("001.mp3", 1), Part("002.mp3", 2)))]
    )


def _idle_channel() -> ControlChannel:
    return ControlChannel(IdlePlayback())


def _replay() -> SelectionPlayback:
    return SelectionPlayback(_selection(), RotatePolicy())


class TestSwitchSelection:
    def test_interrupts(self) -> None:
        signal = SwitchSelection(
            _idle_channel(),
            ActiveContext(),
            _replay(),
            ActiveSelection(Path("/music"), _selection(), "radio"),
        )
        assert signal.interrupts is True

    def test_retargets_the_channel_to_the_replay(self) -> None:
        channel = _idle_channel()
        context = ActiveContext()
        playback = _replay()
        active = ActiveSelection(Path("/music"), _selection(), "radio")
        signal = SwitchSelection(channel, context, playback, active)

        signal.apply(channel.source)

        assert channel.source is playback
        assert context.current is active
        assert channel.source.playing is not None  # begins at the first track

    def test_projection_spans_the_selected_albums(self) -> None:
        projection = SwitchSelection(
            _idle_channel(),
            ActiveContext(),
            _replay(),
            ActiveSelection(Path("/music"), _selection(), "radio"),
        ).projection
        assert projection == SourceProjection(
            is_active=True, locators=frozenset({"album-a"})
        )

    def test_switch_leaves_the_idle_source(self) -> None:
        channel = _idle_channel()
        playback = _replay()
        SwitchSelection(
            channel,
            ActiveContext(),
            playback,
            ActiveSelection(Path("/music"), _selection(), "radio"),
        ).apply(channel.source)
        assert channel.source.is_off is False
