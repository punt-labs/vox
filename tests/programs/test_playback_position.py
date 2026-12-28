"""Tests for ``PlaybackPosition``: a reading of mpv, and where it is by now."""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.playback_position import PlaybackPosition

_MEASURED = 100.0


def _reading(
    elapsed_ms: int = 60_000,
    duration_ms: int | None = 195_000,
    *,
    advancing: bool = True,
) -> PlaybackPosition:
    return PlaybackPosition(elapsed_ms, duration_ms, advancing, _MEASURED)


def test_a_reading_is_itself_at_the_moment_it_was_measured() -> None:
    assert _reading().at(_MEASURED) == 60_000


def test_an_advancing_reading_moves_with_the_clock() -> None:
    assert _reading().at(_MEASURED + 7.25) == 67_250


def test_a_held_reading_stays_where_it_was() -> None:
    assert _reading(advancing=False).at(_MEASURED + 3600) == 60_000


@pytest.mark.parametrize("advancing", [True, False])
def test_a_reading_never_passes_the_length(advancing: bool) -> None:
    beyond = _reading(195_040, advancing=advancing)

    assert beyond.at(_MEASURED + 1) == 195_000


def test_a_reading_of_unknown_length_moves_without_a_limit() -> None:
    assert _reading(duration_ms=None).at(_MEASURED + 1000) == 1_060_000


@pytest.mark.parametrize("advancing", [True, False])
def test_a_reading_is_never_negative(advancing: bool) -> None:
    assert _reading(-40, advancing=advancing).at(_MEASURED) == 0


def test_a_clock_read_before_the_measurement_does_not_move_it_back() -> None:
    assert _reading().at(_MEASURED - 5) == 60_000
