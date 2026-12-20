"""Tests for the steering request and the receipt it reports."""

from __future__ import annotations

import pytest

from punt_vox.daemon.workers.steer_request import SteerRequest


def test_plain_text_request_defaults_to_ordinary_follow_up() -> None:
    request = SteerRequest("w1", "Continue.")

    assert request.urgent is False
    assert request.choice is None
    assert request.prompt_epoch is None
    assert request.prompt_seq is None


def test_receipt_reports_a_heard_input_with_its_sequence() -> None:
    request = SteerRequest("w1", "Yes", urgent=True, choice="approve", prompt_seq=3)

    assert request.receipt(7) == {
        "worker_id": "w1",
        "heard": True,
        "receipt_seq": 7,
        "urgent": True,
        "choice": "approve",
    }


def test_receipt_without_a_sequence_reports_not_heard() -> None:
    receipt = SteerRequest("w1", "words").receipt(None)

    assert receipt["heard"] is False
    assert receipt["receipt_seq"] is None


def test_requests_compare_by_value() -> None:
    assert SteerRequest("w1", "a", prompt_epoch=2) == SteerRequest(
        "w1", "a", prompt_epoch=2
    )
    assert SteerRequest("w1", "a") != SteerRequest("w1", "a", urgent=True)


def test_from_wire_reads_every_field() -> None:
    request = SteerRequest.from_wire(
        {
            "worker_id": "w1",
            "words": "Yes",
            "urgent": True,
            "choice": "approve",
            "prompt_epoch": 2,
            "prompt_seq": 3,
        }
    )

    assert request == SteerRequest("w1", "Yes", True, "approve", 2, 3)


def test_from_wire_defaults_to_ordinary_text() -> None:
    assert SteerRequest.from_wire({"worker_id": "w1", "words": "go"}) == (
        SteerRequest("w1", "go")
    )


@pytest.mark.parametrize(
    ("frame", "message"),
    [
        ({"worker_id": "w1", "words": "go", "urgent": "yes"}, "urgent must be a bool"),
        (
            {"worker_id": "w1", "words": "go", "choice": "maybe"},
            "choice must be approve or deny",
        ),
    ],
)
def test_from_wire_rejects_a_malformed_frame(
    frame: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        SteerRequest.from_wire(frame)
