"""Tests for :class:`HandoffView`: the unresolved lines the session acts on."""

from __future__ import annotations

from punt_vox.commands.voice_call_handoff import HandoffView


def _lines(*unresolved: dict[str, object]) -> list[str]:
    wire: dict[str, object] = {
        "status": "partial",
        "partial_reason": "a note was not confirmed before the call ended",
        "answers": [],
        "decisions": [],
        "instructions": [],
        "unresolved": list(unresolved),
    }
    return HandoffView(wire).lines("abc", running=False)[1:]


def test_an_unconfirmed_answer_prints_its_question_kind_and_the_persons_words() -> None:
    item: dict[str, object] = {
        "why": "unconfirmed",
        "kind": "answer",
        "text": "Postgres, for sure",
        "question": "db",
    }
    assert _lines(item) == [
        "handoff unresolved db (unconfirmed answer): Postgres, for sure"
    ]


def test_an_unconfirmed_decision_has_no_question_and_keeps_its_words() -> None:
    item: dict[str, object] = {
        "why": "unconfirmed",
        "kind": "decision",
        "text": "Run the importer nightly",
        "question": None,
    }
    assert _lines(item) == [
        "handoff unresolved (unconfirmed decision): Run the importer nightly"
    ]


def test_a_deferred_question_still_prints_what_was_asked() -> None:
    item: dict[str, object] = {
        "question": "retry",
        "ask": "How many?",
        "why": "deferred",
    }
    assert _lines(item) == ["handoff unresolved retry (deferred): How many?"]
