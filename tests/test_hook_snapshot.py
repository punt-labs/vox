"""Durable hook ordering validation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import pytest

from punt_vox.daemon.hook_session_context import SessionContext
from punt_vox.daemon.hook_snapshot import require_checkpoint_order

if TYPE_CHECKING:
    from punt_vox.daemon.hook_snapshot import WorkerHookCheckpoint

type SequenceField = Literal[
    "worker_seq", "prompt_epoch", "result_seq", "goal_seq", "prompt_seq"
]

_FIELDS: tuple[SequenceField, ...] = (
    "worker_seq",
    "prompt_epoch",
    "result_seq",
    "goal_seq",
    "prompt_seq",
)


def _checkpoint() -> WorkerHookCheckpoint:
    return SessionContext().checkpoint()


def test_a_fresh_checkpoint_is_in_order() -> None:
    require_checkpoint_order(_checkpoint())


@pytest.mark.parametrize("field", _FIELDS)
@pytest.mark.parametrize("offset", [1, -1])
def test_a_sequence_outside_the_observed_range_is_refused(
    field: SequenceField, offset: int
) -> None:
    checkpoint = _checkpoint()
    checkpoint[field] = checkpoint["gaps"]["highest_seen"] + offset
    with pytest.raises(ValueError, match="Invalid worker hook checkpoint ordering"):
        require_checkpoint_order(checkpoint)


@pytest.mark.parametrize("field", _FIELDS)
def test_a_sequence_that_is_not_a_plain_integer_is_refused(
    field: SequenceField,
) -> None:
    """JSON ``false`` equals 0, so only a type check keeps it out."""
    checkpoint = _checkpoint()
    checkpoint[field] = False
    with pytest.raises(ValueError, match="Invalid worker hook checkpoint ordering"):
        require_checkpoint_order(checkpoint)
