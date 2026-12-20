"""Trailing-sign handling scales linearly, with no em dash and with many."""

from __future__ import annotations

import time

import pytest

from punt_vox.daemon.speech.normalize import SpeechText

_MARK = "́"
# Four times the input takes about four times as long when linear and about
# sixteen times as long when quadratic; the margin absorbs timer noise.
_MAX_GROWTH = 8.0
# Below this a timing is noise; a hang is caught by the backstop.
_NOISE_FLOOR = 0.02
_HANG_SECONDS = 60.0
_SMALL = 2500


def _best_seconds(text: str) -> float:
    """Return the fastest of three runs, so a scheduling stall cannot decide."""
    runs: list[float] = []
    for _ in range(3):
        start = time.perf_counter()
        SpeechText.for_synthesis(text, expressive=False)
        runs.append(time.perf_counter() - start)
    return min(runs)


@pytest.mark.parametrize(
    ("head", "unit", "tail"),
    [
        pytest.param("5€/m", _MARK, "", id="rate-then-combining-marks"),
        pytest.param("€5/m", _MARK, "", id="moved-rate-then-marks"),
        pytest.param("", "price 5€, ", "", id="prices-with-no-em-dash"),
        pytest.param("", "5€ ", "—x", id="prices-then-one-em-dash"),
        pytest.param("", "5€—x ", "", id="dashed-words"),
    ],
)
def test_four_times_the_input_takes_about_four_times_as_long(
    head: str, unit: str, tail: str
) -> None:
    small = _best_seconds(head + unit * _SMALL + tail)
    large = _best_seconds(head + unit * 4 * _SMALL + tail)
    assert large < _HANG_SECONDS
    assert large < _MAX_GROWTH * max(small, _NOISE_FLOOR)
