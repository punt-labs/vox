"""Tests for ``PlaybackPosition``: a reading of mpv, and where it is by now."""

from __future__ import annotations

import time
from dataclasses import replace

import pytest

from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.core.types.programs.wire import JsonObject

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


def test_a_held_position_stays_where_it_had_got_to() -> None:
    held = _reading().held(_MEASURED + 10)

    assert (held.at(_MEASURED + 10), held.at(_MEASURED + 99)) == (70_000, 70_000)


@pytest.mark.parametrize(
    ("elapsed_ms", "duration_ms", "clock"),
    [
        (72_000, 195_000, "1:12 of 3:15"),
        (72_999, 194_600, "1:12 of 3:15"),
        (0, 9_000, "0:00 of 0:09"),
        (3_725_000, 7_200_000, "1:02:05 of 2:00:00"),
        (72_000, None, "1:12"),
    ],
)
def test_the_clock_reads_as_people_write_it(
    elapsed_ms: int, duration_ms: int | None, clock: str
) -> None:
    assert _reading(elapsed_ms, duration_ms).clock(_MEASURED) == clock


def test_a_reading_that_only_moved_on_runs_like_the_last_one() -> None:
    assert _reading(1_000).runs_like(_reading(9_000))
    assert not _reading().runs_like(_reading(advancing=False))
    assert not _reading().runs_like(_reading(duration_ms=None))


def test_the_wire_carries_the_position_of_now_and_not_the_clock() -> None:
    """Another host has another monotonic clock."""
    minute_ago = replace(_reading(), measured_at=time.monotonic() - 60)
    record = minute_ago.to_dict()

    elapsed = record["elapsed_ms"]
    assert isinstance(elapsed, int)
    assert 120_000 <= elapsed < 121_000
    assert (record["duration_ms"], record["advancing"]) == (195_000, True)
    assert "measured_at" not in record


@pytest.mark.parametrize("duration_ms", [195_000, None])
def test_a_position_off_the_wire_runs_on_from_its_arrival(
    duration_ms: int | None,
) -> None:
    held = _reading(duration_ms=duration_ms, advancing=False)

    arrived = PlaybackPosition.from_wire(JsonObject(held.to_dict(), "position"))

    assert replace(arrived, measured_at=_MEASURED) == held
    assert abs(arrived.measured_at - time.monotonic()) < 1


def test_a_faster_reading_moves_on_faster() -> None:
    """The position is time in the recording, not time on the clock."""
    assert replace(_reading(), speed=1.5).at(_MEASURED + 10) == 75_000


def test_a_reading_at_another_speed_runs_unlike_the_last_one() -> None:
    assert not _reading().runs_like(replace(_reading(), speed=1.25))


def test_the_speed_crosses_the_wire() -> None:
    fast = replace(_reading(advancing=False), speed=1.25)

    arrived = PlaybackPosition.from_wire(JsonObject(fast.to_dict(), "position"))

    assert arrived.speed == 1.25
