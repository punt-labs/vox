"""Tests for :class:`PartialReason`: what keeps a handoff from being complete."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.call_outcome import CallEnd, CallOutcome
from punt_vox.voxd.voice_call.partial_reason import PartialReason


def _text(
    outcome: CallOutcome,
    unanswered: list[str] | None = None,
    *,
    has_unconfirmed: bool = False,
) -> str | None:
    return PartialReason(
        outcome, unanswered or [], has_unconfirmed=has_unconfirmed
    ).text()


def test_a_failed_call_names_its_error() -> None:
    assert _text(CallOutcome("failed", "no audio", 0, None)) == (
        "the call failed: no audio"
    )


@pytest.mark.parametrize("who", [CallEnd.PEER, CallEnd.CALLER])
def test_a_call_the_agent_did_not_end_is_a_hang_up(who: CallEnd) -> None:
    assert _text(CallOutcome("ended", None, 0, who)) == (
        "the caller hung up before the agent closed the call"
    )


def test_unanswered_questions_are_named_in_order() -> None:
    outcome = CallOutcome("ended", None, 0, CallEnd.AGENT)
    assert _text(outcome, ["db", "retry"]) == "questions not answered: db, retry"


def test_an_unconfirmed_note_alone_makes_it_partial() -> None:
    outcome = CallOutcome("ended", None, 0, CallEnd.AGENT)
    assert _text(outcome, has_unconfirmed=True) == (
        "a note was not confirmed before the call ended"
    )


def test_an_agent_ended_call_with_nothing_unsettled_has_no_reason() -> None:
    assert _text(CallOutcome("ended", None, 0, CallEnd.AGENT)) is None


def test_a_handoff_that_could_not_be_written_is_partial_when_all_else_is_settled() -> (
    None
):
    outcome = CallOutcome("ended", None, 0, CallEnd.AGENT)
    reason = PartialReason(outcome, [], has_unconfirmed=False, is_stored=False).text()
    assert reason == "the handoff file could not be written, so its notes may be lost"
