"""Trailing-sign handling stays linear on long inputs, with no em dash and with many."""

from __future__ import annotations

import time

import pytest

from punt_vox.normalize import SpeechText

# A quadratic scan takes tens of seconds at these sizes; a linear one well under one.
_BUDGET_SECONDS = 5.0
_MARK = "́"


def _seconds(text: str) -> float:
    start = time.perf_counter()
    SpeechText.for_synthesis(text, expressive=False)
    return time.perf_counter() - start


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("5€/m" + _MARK * 40000, id="rate-then-combining-marks"),
        pytest.param("€5/m" + _MARK * 40000, id="moved-rate-then-combining-marks"),
        pytest.param("price 5€, " * 40000, id="prices-with-no-em-dash"),
        pytest.param("5€ " * 40000 + "—x", id="prices-then-one-em-dash"),
    ],
)
def test_long_input_is_handled_in_linear_time(text: str) -> None:
    assert _seconds(text) < _BUDGET_SECONDS
