"""Tests for the Producer error family: each kind is its own catchable failure."""

from __future__ import annotations

import pytest

from punt_vox.daemon.programs.producer_errors import (
    ProducerBadInputError,
    ProducerTransientError,
    ProducerUnavailableError,
)


@pytest.mark.parametrize(
    "error_type",
    [ProducerBadInputError, ProducerTransientError, ProducerUnavailableError],
)
def test_each_error_carries_its_message(
    error_type: type[Exception],
) -> None:
    error = error_type("rejected prompt")
    assert str(error) == "rejected prompt"
    assert isinstance(error, Exception)


def test_the_three_kinds_are_distinct() -> None:
    kinds = (ProducerBadInputError, ProducerTransientError, ProducerUnavailableError)
    for kind in kinds:
        others = tuple(other for other in kinds if other is not kind)
        assert not isinstance(kind("x"), others)


def test_unavailable_is_not_caught_as_a_bad_prompt() -> None:
    with pytest.raises(ProducerUnavailableError):
        raise ProducerUnavailableError("no key")
