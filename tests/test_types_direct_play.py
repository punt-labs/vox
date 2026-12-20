"""Tests for punt_vox.core.types.direct_play: the runtime direct-play capabilities."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.core.types.direct_play import DirectPlayProvider, DirectPlaySource

if TYPE_CHECKING:
    from punt_vox.core.types.provider_protocols import AudioRequest


class _Player:
    def play_directly(self, request: AudioRequest) -> int:
        return len(request.text)


class _Source:
    def direct_player(self) -> _Player:
        return _Player()


class _FileOnly:
    def synthesize(self) -> None:
        raise AssertionError("not called")


def test_a_player_is_a_direct_play_provider() -> None:
    assert isinstance(_Player(), DirectPlayProvider)
    assert not isinstance(_Player(), DirectPlaySource)


def test_a_source_is_a_direct_play_source() -> None:
    assert isinstance(_Source(), DirectPlaySource)
    assert not isinstance(_Source(), DirectPlayProvider)


def test_a_file_only_provider_has_neither_capability() -> None:
    assert not isinstance(_FileOnly(), DirectPlayProvider)
    assert not isinstance(_FileOnly(), DirectPlaySource)
