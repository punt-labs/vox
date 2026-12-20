"""Durable hook ordering validation."""

import pytest

from punt_vox.daemon.hook_session_context import SessionContext
from punt_vox.daemon.hook_snapshot import CheckpointOrdering


def test_checkpoint_rejects_result_beyond_observed_sequences() -> None:
    checkpoint = SessionContext().checkpoint()
    CheckpointOrdering(checkpoint).validate()
    checkpoint["result_seq"] = checkpoint["gaps"]["highest_seen"] + 1
    with pytest.raises(ValueError, match="Invalid worker hook checkpoint ordering"):
        CheckpointOrdering(checkpoint).validate()


def test_ordering_holds_the_fields_it_was_built_from() -> None:
    checkpoint = SessionContext().checkpoint()
    ordering = CheckpointOrdering(checkpoint)
    checkpoint["result_seq"] = checkpoint["gaps"]["highest_seen"] + 1
    ordering.validate()
