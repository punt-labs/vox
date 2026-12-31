"""Tests for the ``PlaybackSource`` structural protocol.

The protocol is the source union the loop and channel animate. These tests pin
its structural surface -- a conforming source satisfies ``isinstance`` and a
missing member fails it -- so ``SelectionPlayback`` and ``IdlePlayback`` are
checked against a stable contract.
"""

from __future__ import annotations

from typing import final

from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.playback_source import Cue, PlaybackSource


@final
class _ConformingSource:
    """A minimal source with every ``PlaybackSource`` member."""

    __slots__ = ("_playing",)
    _playing: Part | None

    def __new__(cls, playing: Part | None) -> _ConformingSource:
        self = super().__new__(cls)
        self._playing = playing
        return self

    @property
    def playing(self) -> Part | None:
        return self._playing

    @property
    def cue(self) -> Cue | None:
        return None if self._playing is None else Cue(self._playing)

    @property
    def has_next(self) -> bool:
        return False

    def rotate(self) -> bool:
        return False

    def step_forward(self) -> bool:
        return False

    def step_back(self) -> bool:
        return False

    @property
    def is_off(self) -> bool:
        return False


@final
class _MissingMembers:
    """A source missing the ``cue``, step and ``is_off`` members."""

    __slots__ = ()

    @property
    def playing(self) -> Part | None:
        return None

    def rotate(self) -> bool:
        return False


class TestProtocolConformance:
    def test_conforming_source_is_instance(self) -> None:
        source = _ConformingSource(Part("001.mp3", 1))
        assert isinstance(source, PlaybackSource)

    def test_source_missing_members_is_not_instance(self) -> None:
        assert not isinstance(_MissingMembers(), PlaybackSource)


class TestCue:
    def test_two_starts_of_one_part_are_not_equal(self) -> None:
        part = Part("001.mp3", 1)
        first, second = Cue(part), Cue(part)
        assert first != second
