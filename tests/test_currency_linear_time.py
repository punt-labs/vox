"""Trailing-sign handling scales linearly, with no em dash and with many."""

from __future__ import annotations

import time

import pytest

from punt_vox.daemon.speech.normalize import SpeechText

_MARK = "́"
# Four times the input takes about four times as long when linear and about
# sixteen times as long when quadratic; the margin absorbs timer noise.
_MAX_GROWTH = 8.0
# Below this a timing is noise.
_NOISE_FLOOR = 0.02
# The ratio alone would pass an input that is slow at both sizes.
_MAX_SECONDS = 60.0
_SMALL = 2500


def _best_cpu_seconds(small: str, large: str) -> tuple[float, float]:
    """Return the least CPU time of three runs of each text.

    CPU time leaves out the wait for a busy machine. The texts take turns, so
    that what still slows a run, such as a shared cache, meets both sizes.
    """
    runs = [(_cpu_seconds(small), _cpu_seconds(large)) for _ in range(3)]
    return min(run[0] for run in runs), min(run[1] for run in runs)


def _cpu_seconds(text: str) -> float:
    """Return the CPU time this thread spends on ``text``."""
    start = time.thread_time()
    SpeechText(text).for_synthesis(expressive=False)
    return time.thread_time() - start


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
    small, large = _best_cpu_seconds(
        head + unit * _SMALL + tail, head + unit * 4 * _SMALL + tail
    )
    assert large < _MAX_SECONDS
    assert large < _MAX_GROWTH * max(small, _NOISE_FLOOR)
