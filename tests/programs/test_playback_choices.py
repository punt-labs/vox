"""Tests for ``PlaybackChoices`` -- the settings of every kind of program."""

from __future__ import annotations

from typing import Self, final

from punt_vox.core.types.programs import Format
from punt_vox.core.types.programs.playback_settings import (
    PlaybackSettings,
    SettingsRequest,
)
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.playback_choices import PlaybackChoices


@final
class _Listener:
    """Count the changes announced."""

    __slots__ = ("heard",)
    heard: int

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.heard = 0
        return self

    def notify_changed(self) -> None:
        self.heard += 1


def _heard_choices() -> tuple[PlaybackChoices, _Listener]:
    listener = _Listener()
    changes = ChangeSignal()
    changes.subscribe(listener)
    choices = PlaybackChoices()
    choices.attach_change_signal(changes)
    return choices, listener


def test_every_kind_starts_with_the_defaults() -> None:
    choices = PlaybackChoices()

    assert {choices.of(kind) for kind in Format} == {PlaybackSettings()}


def test_a_change_to_one_kind_leaves_the_others() -> None:
    choices = PlaybackChoices()

    change = choices.change(SettingsRequest(Format.PLAYLIST, shuffle=True))

    assert change.settings == PlaybackSettings(shuffle=True)
    assert choices.of(Format.PLAYLIST) == change.settings
    assert choices.of(Format.AUDIOBOOK) == PlaybackSettings()


def test_a_change_is_announced_and_a_report_is_not() -> None:
    choices, listener = _heard_choices()

    choices.change(SettingsRequest(Format.PLAYLIST))
    choices.change(SettingsRequest(Format.PLAYLIST, repeat=False))
    assert listener.heard == 0

    choices.change(SettingsRequest(Format.PLAYLIST, repeat=True))
    assert listener.heard == 1
