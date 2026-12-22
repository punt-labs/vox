"""Safe delivery distinguishes permission choices from literal task input."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from punt_vox.daemon.workers.contracts import WorkerInput, WorkerProvider
from punt_vox.daemon.workers.model import WorkerRecord
from punt_vox.daemon.workers.steer_delivery import SteerDelivery
from punt_vox.daemon.workers.steer_request import SteerRequest
from punt_vox.daemon.workers.steering_types import DecisionChoice


@pytest.mark.parametrize("choice", ["approve", "deny"])
def test_explicit_choice_never_uses_literal_input(
    choice: DecisionChoice, harness_profile: MagicMock
) -> None:
    profile = harness_profile
    profile.last_input.return_value = WorkerInput(3, "", decision=True)
    provider = MagicMock(spec=WorkerProvider)
    record = MagicMock(spec=WorkerRecord, id="worker", session="session")
    assert (
        SteerDelivery(profile, provider).send(
            record, SteerRequest("worker", "person's answer", choice=choice)
        )
        == 3
    )
    provider.decide.assert_called_once_with("session", choice, profile=profile)
    provider.steer.assert_not_called()


def test_empty_input_history_uses_ordinary_delivery_and_zero_baseline(
    harness_profile: MagicMock,
) -> None:
    profile = harness_profile
    profile.last_input.return_value = None
    provider = MagicMock(spec=WorkerProvider)
    record = MagicMock(spec=WorkerRecord, id="worker", session="session")
    assert (
        SteerDelivery(profile, provider).send(
            record, SteerRequest("worker", "words", urgent=True)
        )
        == 0
    )
    provider.steer.assert_called_once_with(
        "session", "words", urgent=True, profile=profile
    )
    provider.decide.assert_not_called()


def test_delivery_failure_does_not_return_a_receipt_baseline(
    harness_profile: MagicMock,
) -> None:
    profile = harness_profile
    profile.last_input.return_value = WorkerInput(3, "", decision=True)
    provider = MagicMock(spec=WorkerProvider)
    provider.decide.side_effect = OSError("closed")
    with pytest.raises(OSError, match="closed"):
        SteerDelivery(profile, provider).send(
            MagicMock(spec=WorkerRecord), SteerRequest("worker", "no", choice="deny")
        )


def test_words_over_the_profile_limit_never_reach_the_provider(
    harness_profile: MagicMock,
) -> None:
    harness_profile.input_limit = 8
    harness_profile.last_input.return_value = None
    provider = MagicMock(spec=WorkerProvider)
    record = MagicMock(spec=WorkerRecord, id="worker", session="session")
    delivery = SteerDelivery(harness_profile, provider)
    with pytest.raises(ValueError, match=r"receipt limit.*8"):
        delivery.send(record, SteerRequest("worker", "123456789"))
    provider.steer.assert_not_called()
    assert delivery.send(record, SteerRequest("worker", "12345678")) == 0
    provider.steer.assert_called_once_with(
        "session", "12345678", urgent=False, profile=harness_profile
    )
