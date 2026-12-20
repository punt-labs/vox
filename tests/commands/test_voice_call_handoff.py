"""The handoff block a briefed call prints after its transcript."""

import pytest

from punt_vox.cli.commands.voice_call_handoff import HandoffView
from punt_vox.cli.commands.voice_call_status import CallStatusView
from punt_vox.core.client_errors import VoxdProtocolError

_COMPLETE: dict[str, object] = {
    "call_id": "abc",
    "status": "complete",
    "partial_reason": None,
    "answers": [
        {
            "question": "db",
            "ask": "Which database for the importer?",
            "options": [{"id": "A", "text": "Postgres"}],
            "choice": "A",
            "said": "Postgres, for sure",
        },
        {
            "question": "retry",
            "ask": "How many retries?",
            "options": [],
            "choice": None,
            "said": "three",
        },
    ],
    "decisions": ["Run the importer nightly"],
    "instructions": ["Keep the old CSV reader"],
    "unresolved": [
        {"question": "tz", "ask": "Which time zone?", "why": "deferred"},
        {"why": "open", "text": "Who owns the cutover"},
    ],
}


def test_a_complete_handoff_lists_each_item_on_its_own_line() -> None:
    assert HandoffView(_COMPLETE).lines("abc", running=False) == [
        "handoff: complete",
        "handoff answer db [A] Postgres, for sure",
        "handoff answer retry three",
        "handoff decision: Run the importer nightly",
        "handoff instruction: Keep the old CSV reader",
        "handoff unresolved tz (deferred): Which time zone?",
        "handoff unresolved (open): Who owns the cutover",
    ]


def test_a_partial_handoff_states_its_reason_and_the_unasked_question() -> None:
    wire = {
        "status": "partial",
        "partial_reason": "questions not answered: retry",
        "answers": [],
        "decisions": [],
        "instructions": [],
        "unresolved": [
            {"question": "retry", "ask": "How many?", "why": "not discussed"}
        ],
    }
    assert HandoffView(wire).lines("abc", running=False) == [
        "handoff: partial (questions not answered: retry)",
        "handoff unresolved retry (not discussed): How many?",
    ]


def test_a_collecting_handoff_of_an_ended_call_is_unsealed_with_the_recovery() -> None:
    view = HandoffView({"status": "collecting"})
    assert view.sealed is False
    assert view.lines("abc", running=False) == [
        "handoff: unsealed (recover it with vox call handoff --call-id abc)"
    ]


def test_a_collecting_handoff_of_a_running_call_says_the_call_has_not_ended() -> None:
    assert HandoffView({"status": "collecting"}).lines("abc", running=True) == [
        "handoff: collecting (the call has not ended)"
    ]


@pytest.mark.parametrize("wire", [None, [], {}, {"status": "weird"}])
def test_a_reply_that_is_not_a_handoff_is_a_protocol_error(wire: object) -> None:
    with pytest.raises(VoxdProtocolError, match="handoff"):
        HandoffView(wire)


def test_a_status_with_a_handoff_ends_its_report_with_the_handoff_block() -> None:
    view = CallStatusView(
        {
            "state": "ended",
            "call_id": "abc",
            "trace": "/t/call.jsonl",
            "ended_by": "agent",
            "handoff": _COMPLETE,
        }
    )
    expected = [
        "trace: /t/call.jsonl",
        *HandoffView(_COMPLETE).lines("abc", running=False),
    ]
    assert view.report()[-len(expected) :] == expected


def test_a_status_without_a_handoff_prints_no_handoff_line() -> None:
    view = CallStatusView({"state": "ended", "call_id": "abc"})
    assert not [line for line in view.report() if line.startswith("handoff")]
    assert view.handoff is None


def test_a_status_whose_handoff_is_not_one_is_a_protocol_error() -> None:
    with pytest.raises(VoxdProtocolError, match="handoff"):
        CallStatusView({"state": "ended", "call_id": "abc", "handoff": "nope"})
