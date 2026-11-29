"""Tests for :mod:`punt_vox.voxd.voice_call.handoff`: the notes of a briefed call."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.voxd.voice_call.brief import CallBrief
from punt_vox.voxd.voice_call.call_outcome import CallEnd, CallOutcome
from punt_vox.voxd.voice_call.handoff import Handoff
from punt_vox.voxd.voice_call.handoff_file import HandoffFile
from punt_vox.voxd.voice_call.handoff_note import NoteFields, NoteKind

if TYPE_CHECKING:
    from pathlib import Path

_BRIEF = CallBrief.from_wire(
    {
        "topic": "which database the importer should use",
        "questions": [
            {
                "id": "db",
                "ask": "Which database for the importer?",
                "options": [
                    {"id": "A", "text": "Postgres"},
                    {"id": "B", "text": "SQLite"},
                ],
            },
            {"id": "retry", "ask": "How many times should a failed import retry?"},
        ],
    }
)
_ENDED_BY_AGENT = CallOutcome("ended", None, 0, CallEnd.AGENT)


def _handoff(tmp_path: Path, brief: CallBrief = _BRIEF) -> Handoff:
    handoff = Handoff(brief, "c" * 32, HandoffFile(tmp_path, "c" * 32))
    handoff.go_live()
    return handoff


def _note(
    kind: NoteKind,
    text: str = "Postgres, for sure",
    *,
    question: str | None = None,
    choice: str | None = None,
    supersedes: int | None = None,
) -> NoteFields:
    return NoteFields(kind, text, question, choice, supersedes)


def _list(handoff: Handoff, field: str) -> list[dict[str, object]]:
    return cast("list[dict[str, object]]", handoff.wire()[field])


def _answer(handoff: Handoff, question: str, choice: str | None = None) -> None:
    handoff.record(
        _note(NoteKind.ANSWER, "an answer", question=question, choice=choice)
    )


def test_a_briefed_call_starts_collecting_with_every_question_asked(
    tmp_path: Path,
) -> None:
    wire = _handoff(tmp_path).wire()
    assert wire["status"] == "collecting"
    assert wire["answers"] == []
    assert wire["partial_reason"] is None


def test_a_note_before_the_call_is_live_is_refused(tmp_path: Path) -> None:
    handoff = Handoff(_BRIEF, "c" * 32, HandoffFile(tmp_path, "c" * 32))
    with pytest.raises(ValueError, match="the call is not live"):
        handoff.record(_note(NoteKind.DECISION))


def test_a_note_after_the_seal_is_refused(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    handoff.seal(_ENDED_BY_AGENT)
    with pytest.raises(ValueError, match="the call has ended"):
        handoff.record(_note(NoteKind.DECISION))


def test_a_note_for_an_unknown_question_is_refused_with_the_valid_ones(
    tmp_path: Path,
) -> None:
    with pytest.raises(
        ValueError, match="no question nope; the questions are: db, retry"
    ):
        _handoff(tmp_path).record(_note(NoteKind.ANSWER, question="nope"))


def test_a_choice_the_brief_did_not_offer_is_refused_with_the_offered_ones(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="db offers the choices A, B; not C"):
        _handoff(tmp_path).record(_note(NoteKind.ANSWER, question="db", choice="C"))


def test_a_choice_for_a_question_with_no_options_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="retry offers no choices"):
        _handoff(tmp_path).record(_note(NoteKind.ANSWER, question="retry", choice="A"))


def test_an_answer_names_its_question(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="an answer names its question"):
        _handoff(tmp_path).record(_note(NoteKind.ANSWER))


def test_a_decision_is_not_tied_to_a_question(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not tied to a question"):
        _handoff(tmp_path).record(_note(NoteKind.DECISION, question="db"))


def test_a_second_answer_needs_the_note_it_changes(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    with pytest.raises(ValueError, match="db is already answered by note 1"):
        _answer(handoff, "db", "B")


def test_a_changed_mind_supersedes_the_earlier_note(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    handoff.record(
        _note(NoteKind.ANSWER, "SQLite", question="db", choice="B", supersedes=1)
    )
    assert [a["choice"] for a in _list(handoff, "answers")] == ["B"]


def test_a_note_cannot_supersede_one_that_does_not_exist(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="there is no note 4 to change"):
        _handoff(tmp_path).record(_note(NoteKind.DECISION, supersedes=4))


def test_a_note_cannot_supersede_one_of_another_kind(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    handoff.record(_note(NoteKind.DECISION, "nightly"))
    with pytest.raises(ValueError, match="note 1 is a decision, not an instruction"):
        handoff.record(_note(NoteKind.INSTRUCTION, "x", supersedes=1))


def test_the_answer_copies_the_ask_and_options_from_the_brief(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    handoff.record(
        _note(NoteKind.ANSWER, "Postgres, for sure", question="db", choice="A")
    )
    (answer,) = _list(handoff, "answers")
    assert answer == {
        "question": "db",
        "ask": "Which database for the importer?",
        "options": [{"id": "A", "text": "Postgres"}, {"id": "B", "text": "SQLite"}],
        "choice": "A",
        "said": "Postgres, for sure",
    }


def test_complete_needs_the_agent_to_end_the_call_and_every_question_resolved(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    handoff.record(_note(NoteKind.OPEN, "ask about retries", question="retry"))
    handoff.record(_note(NoteKind.DECISION, "Run nightly"))
    handoff.record(_note(NoteKind.INSTRUCTION, "Keep the CSV reader"))
    handoff.seal(_ENDED_BY_AGENT)
    wire = handoff.wire()
    assert wire["status"] == "complete"
    assert wire["decisions"] == ["Run nightly"]
    assert wire["instructions"] == ["Keep the CSV reader"]
    assert wire["unresolved"] == [
        {
            "question": "retry",
            "ask": "How many times should a failed import retry?",
            "why": "deferred",
        }
    ]


def test_a_point_noted_open_is_listed_as_open(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.record(_note(NoteKind.OPEN, "who owns the cutover?"))
    handoff.seal(_ENDED_BY_AGENT)
    assert handoff.wire()["unresolved"] == [
        {"why": "open", "text": "who owns the cutover?"}
    ]


def test_a_brief_with_no_questions_is_complete_when_the_agent_ends_the_call(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "thinking aloud"}))
    handoff.seal(_ENDED_BY_AGENT)
    assert handoff.wire()["status"] == "complete"


def test_a_question_nobody_discussed_makes_the_handoff_partial(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    handoff.seal(_ENDED_BY_AGENT)
    wire = handoff.wire()
    assert wire["status"] == "partial"
    assert wire["partial_reason"] == "questions not answered: retry"
    assert wire["unresolved"] == [
        {
            "question": "retry",
            "ask": "How many times should a failed import retry?",
            "why": "not discussed",
        }
    ]


@pytest.mark.parametrize("who", [CallEnd.CALLER, CallEnd.PEER])
def test_a_caller_stop_after_every_answer_is_partial(
    tmp_path: Path, who: CallEnd
) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    _answer(handoff, "retry")
    handoff.seal(CallOutcome("ended", None, 2, who))
    wire = handoff.wire()
    assert wire["status"] == "partial"
    assert (
        wire["partial_reason"] == "the caller hung up before the agent closed the call"
    )


def test_a_failed_call_is_never_complete(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    _answer(handoff, "retry")
    handoff.seal(CallOutcome("failed", "the stream broke", 2))
    wire = handoff.wire()
    assert wire["status"] == "partial"
    assert wire["partial_reason"] == "the call failed: the stream broke"


def test_seal_keeps_every_note_made_while_live(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    handoff.record(_note(NoteKind.DECISION, "Run nightly"))
    handoff.seal(CallOutcome("failed", "boom", 2))
    wire = handoff.wire()
    assert len(_list(handoff, "answers")) == 1
    assert wire["decisions"] == ["Run nightly"]


def test_a_note_received_but_not_recorded_when_the_call_ends_is_unconfirmed_and_partial(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.receive("k1", {"kind": "decision", "text": "Run nightly"})
    handoff.seal(_ENDED_BY_AGENT)
    wire = handoff.wire()
    assert wire["status"] == "partial"
    assert wire["unresolved"] == [
        {
            "why": "unconfirmed",
            "kind": "decision",
            "text": "Run nightly",
            "question": None,
        }
    ]


def test_a_note_held_for_a_yes_when_the_call_ends_is_unconfirmed_not_undiscussed(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    handoff.receive("k1", {"kind": "answer", "text": "Postgres", "question": "db"})
    handoff.settle("k1", held=True)
    _answer(handoff, "retry")
    handoff.seal(_ENDED_BY_AGENT)
    assert handoff.wire()["unresolved"] == [
        {"why": "unconfirmed", "kind": "answer", "text": "Postgres", "question": "db"}
    ]


def test_a_note_that_settled_is_no_longer_pending(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.receive("k1", {"kind": "decision", "text": "x"})
    handoff.settle("k1", held=False)
    handoff.seal(_ENDED_BY_AGENT)
    assert handoff.wire()["status"] == "complete"


def test_declining_a_held_note_drops_it(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.receive("k1", {"kind": "decision", "text": "x"})
    handoff.settle("k1", held=True)
    handoff.decline("k1")
    handoff.seal(_ENDED_BY_AGENT)
    assert handoff.wire()["status"] == "complete"


def test_declining_a_note_that_was_not_held_changes_nothing(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.receive("k1", {"kind": "decision", "text": "x"})
    handoff.decline("other")
    handoff.seal(_ENDED_BY_AGENT)
    assert handoff.wire()["status"] == "partial"


def test_sealing_a_call_that_has_not_ended_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="the call has not ended"):
        _handoff(tmp_path).seal(CallOutcome("live", None, 0))


def test_a_sealed_handoff_does_not_change_until_the_next_start(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    handoff.seal(_ENDED_BY_AGENT)
    sealed = handoff.wire()
    handoff.seal(CallOutcome("failed", "later", 0))
    handoff.receive("k1", {"kind": "decision", "text": "x"})
    assert handoff.wire() == sealed


def test_each_note_rewrites_a_private_file_beside_the_trace(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    path = tmp_path / f"call-{'c' * 32}.handoff.json"
    assert json.loads(path.read_text())["answers"][0]["choice"] == "A"
    assert path.stat().st_mode & 0o777 == 0o600


def test_a_file_that_cannot_be_written_does_not_lose_the_note(tmp_path: Path) -> None:
    store = HandoffFile(tmp_path / "missing" / "deeper" / "x", "c" * 32)
    (tmp_path / "missing").write_text("a file where a directory should be")
    handoff = Handoff(_BRIEF, "c" * 32, store)
    handoff.go_live()
    _answer(handoff, "db", "A")
    assert len(_list(handoff, "answers")) == 1


def test_going_live_writes_a_collecting_file_before_any_note(tmp_path: Path) -> None:
    _handoff(tmp_path)
    document = HandoffFile.read(tmp_path, "c" * 32)
    assert document["status"] == "partial"
    assert "voxd stopped before the call ended" in str(document["partial_reason"])


def test_the_file_of_a_call_that_has_not_gone_live_is_not_written(
    tmp_path: Path,
) -> None:
    Handoff(_BRIEF, "c" * 32, HandoffFile(tmp_path, "c" * 32))
    assert list(tmp_path.iterdir()) == []


def test_a_crash_before_the_first_note_leaves_every_question_not_recorded(
    tmp_path: Path,
) -> None:
    _handoff(tmp_path)
    unresolved = HandoffFile.read(tmp_path, "c" * 32)["unresolved"]
    assert [u["why"] for u in cast("list[dict[str, object]]", unresolved)] == [
        "not recorded",
        "not recorded",
    ]


def _unwritable(tmp_path: Path) -> Handoff:
    """Return a live handoff whose file can no longer be written."""
    handoff = _handoff(tmp_path)
    tmp_path.chmod(0o500)
    return handoff


def test_a_failed_write_is_reported_in_the_wire(tmp_path: Path) -> None:
    handoff = _unwritable(tmp_path)
    try:
        _answer(handoff, "db", "A")
        assert handoff.wire()["stored"] is False
    finally:
        tmp_path.chmod(0o700)


def test_a_handoff_that_could_not_be_stored_is_partial_naming_the_write(
    tmp_path: Path,
) -> None:
    handoff = _unwritable(tmp_path)
    try:
        _answer(handoff, "db", "A")
        _answer(handoff, "retry")
        handoff.seal(_ENDED_BY_AGENT)
    finally:
        tmp_path.chmod(0o700)
    wire = handoff.wire()
    assert wire["status"] == "partial"
    assert "could not be written" in str(wire["partial_reason"])
    assert wire["stored"] is False


def test_a_failed_write_warning_names_the_call(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    handoff = _unwritable(tmp_path)
    try:
        _answer(handoff, "db", "A")
    finally:
        tmp_path.chmod(0o700)
    assert f"call {'c' * 32}" in caplog.text


def test_a_write_that_works_again_reports_stored(tmp_path: Path) -> None:
    handoff = _unwritable(tmp_path)
    _answer(handoff, "db", "A")
    tmp_path.chmod(0o700)
    _answer(handoff, "retry")
    assert handoff.wire()["stored"] is True


def test_a_seal_write_that_works_after_a_failed_one_writes_the_final_status(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    tmp_path.chmod(0o500)
    handoff.record(_note(NoteKind.DECISION, "Run nightly"))  # This write fails.
    tmp_path.chmod(0o700)
    handoff.seal(_ENDED_BY_AGENT)
    on_file = HandoffFile.read(tmp_path, "c" * 32)
    assert handoff.wire()["status"] == "complete"
    assert on_file["status"] == "complete"
    assert on_file["decisions"] == ["Run nightly"]
    assert on_file["stored"] is True


def test_a_note_that_arrived_before_a_crash_is_on_file_as_unconfirmed(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    handoff.receive("k1", {"kind": "answer", "text": "Postgres", "question": "db"})
    on_file = HandoffFile.read(tmp_path, "c" * 32)
    unresolved = cast("list[dict[str, object]]", on_file["unresolved"])
    assert {
        "why": "unconfirmed",
        "kind": "answer",
        "text": "Postgres",
        "question": "db",
    } in unresolved
    assert "db" not in [u["question"] for u in unresolved if u["why"] != "unconfirmed"]


def test_a_note_settled_after_arriving_leaves_the_file_without_it(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.receive("k1", {"kind": "decision", "text": "x"})
    handoff.settle("k1", held=False)
    handoff.record(_note(NoteKind.DECISION, "x"))
    on_file = HandoffFile.read(tmp_path, "c" * 32)
    assert on_file["unresolved"] == []


def test_the_live_wire_does_not_list_a_pending_note_as_unconfirmed(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    handoff.receive("k1", {"kind": "answer", "text": "Postgres", "question": "db"})
    assert "unconfirmed" not in [u["why"] for u in _list(handoff, "unresolved")]


def test_a_note_too_long_to_record_is_not_held_as_pending(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.receive("k", {"kind": "decision", "text": "x" * 5_000})
    handoff.seal(_ENDED_BY_AGENT)
    assert handoff.wire()["status"] == "complete"
    assert "x" * 100 not in json.dumps(HandoffFile.read(tmp_path, "c" * 32))


def test_a_note_with_an_oversized_question_id_is_not_held_as_pending(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    handoff.receive("k", {"kind": "open", "text": "later", "question": "q" * 5_000})
    handoff.seal(_ENDED_BY_AGENT)
    assert "q" * 100 not in json.dumps(handoff.wire())


def test_only_a_bounded_number_of_notes_wait_at_once(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    for n in range(Handoff.MAX_PENDING + 8):
        handoff.receive(f"k{n}", {"kind": "decision", "text": f"note {n}"})
    handoff.seal(_ENDED_BY_AGENT)
    unconfirmed = [u for u in _list(handoff, "unresolved") if u["why"] == "unconfirmed"]
    assert len(unconfirmed) == Handoff.MAX_PENDING


def test_a_note_beyond_the_pending_cap_is_refused_with_a_plain_reason(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    for n in range(Handoff.MAX_PENDING):
        handoff.receive(f"k{n}", {"kind": "decision", "text": f"note {n}"})
    handoff.receive("extra", {"kind": "decision", "text": "one too many"})
    with pytest.raises(ValueError, match="too many notes are waiting"):
        handoff.refuse_if_crowded("extra")
    handoff.refuse_if_crowded("k0")  # A note already waiting is never refused.


def test_a_settled_note_frees_a_pending_place(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    for n in range(Handoff.MAX_PENDING):
        handoff.receive(f"k{n}", {"kind": "decision", "text": f"note {n}"})
    handoff.settle("k0", held=False)
    handoff.receive("extra", {"kind": "decision", "text": "now there is room"})
    handoff.refuse_if_crowded("extra")


def _on_file(tmp_path: Path) -> dict[str, object]:
    return HandoffFile.read(tmp_path, "c" * 32)


def test_a_recorded_and_settled_note_is_not_unconfirmed_after_a_crash(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    fields: dict[str, object] = {"kind": "answer", "text": "Postgres", "question": "db"}
    handoff.receive("k1", fields)
    handoff.record(_note(NoteKind.ANSWER, "Postgres", question="db"))
    handoff.settle("k1", held=False)
    on_file = _on_file(tmp_path)  # What a crash right now would leave.
    assert [a["said"] for a in cast("list[dict[str, str]]", on_file["answers"])] == [
        "Postgres"
    ]
    assert "unconfirmed" not in [
        u["why"] for u in cast("list[dict[str, str]]", on_file["unresolved"])
    ]


def test_a_declined_held_note_is_not_unconfirmed_after_a_crash(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.receive("k1", {"kind": "decision", "text": "x"})
    handoff.settle("k1", held=True)
    handoff.decline("k1")
    assert _on_file(tmp_path)["unresolved"] == []


def test_a_note_still_held_stays_on_file_as_unconfirmed(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.receive("k1", {"kind": "decision", "text": "x"})
    handoff.settle("k1", held=True)
    unresolved = cast("list[dict[str, str]]", _on_file(tmp_path)["unresolved"])
    assert [u["why"] for u in unresolved] == ["unconfirmed"]


def test_settling_after_the_seal_does_not_rewrite_the_sealed_file(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.seal(_ENDED_BY_AGENT)
    before = (tmp_path / f"call-{'c' * 32}.handoff.json").read_text()
    handoff.settle("late", held=False)
    handoff.decline("late")
    assert (tmp_path / f"call-{'c' * 32}.handoff.json").read_text() == before


def test_a_failed_write_on_settle_is_reported_as_not_stored(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    handoff.receive("k1", {"kind": "decision", "text": "x"})
    tmp_path.chmod(0o500)
    try:
        handoff.settle("k1", held=False)
        assert handoff.wire()["stored"] is False
    finally:
        tmp_path.chmod(0o700)


def test_an_answer_cannot_supersede_the_answer_to_another_question(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    first = handoff.record(
        _note(NoteKind.ANSWER, "Postgres", question="db", choice="A")
    )
    with pytest.raises(ValueError, match="note 1 is about db, not retry"):
        handoff.record(
            _note(NoteKind.ANSWER, "Three", question="retry", supersedes=first.number)
        )
    answers = _list(handoff, "answers")
    assert [a["question"] for a in answers] == ["db"]


def test_the_refused_cross_question_supersede_leaves_the_first_answer_standing(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    first = handoff.record(
        _note(NoteKind.ANSWER, "Postgres", question="db", choice="A")
    )
    with pytest.raises(ValueError):
        handoff.record(
            _note(NoteKind.ANSWER, "Three", question="retry", supersedes=first.number)
        )
    handoff.seal(_ENDED_BY_AGENT)
    unanswered = [
        u["question"]
        for u in _list(handoff, "unresolved")
        if u["why"] == "not discussed"
    ]
    assert unanswered == ["retry"]  # db is still answered.


def test_an_answer_can_supersede_the_earlier_answer_to_its_own_question(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    first = handoff.record(
        _note(NoteKind.ANSWER, "Postgres", question="db", choice="A")
    )
    handoff.record(
        _note(
            NoteKind.ANSWER,
            "SQLite",
            question="db",
            choice="B",
            supersedes=first.number,
        )
    )
    assert [a["choice"] for a in _list(handoff, "answers")] == ["B"]


def test_a_stale_collecting_file_is_an_incomplete_snapshot_not_a_stored_one(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)  # The first write works: a collecting file.
    tmp_path.chmod(0o500)
    try:
        handoff.record(_note(NoteKind.ANSWER, "Postgres", question="db", choice="A"))
        handoff.seal(_ENDED_BY_AGENT)  # The seal write fails too.
    finally:
        tmp_path.chmod(0o700)
    assert handoff.wire()["stored"] is False
    # Another call has since replaced this one; its old id is read from disk.
    recovered = HandoffFile.read(tmp_path, "c" * 32)
    assert recovered["status"] == "partial"
    assert recovered["snapshot"] is True
    assert "stored" not in recovered
    assert "may be missing" in str(recovered["partial_reason"])
    unresolved = cast("list[dict[str, str]]", recovered["unresolved"])
    assert "not discussed" not in [u["why"] for u in unresolved]
    assert [u["why"] for u in unresolved] == ["not recorded", "not recorded"]


def test_a_failed_seal_write_after_a_hang_up_keeps_the_hang_up_and_reports_not_stored(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path, CallBrief.from_wire({"topic": "t"}))
    tmp_path.chmod(0o500)
    try:
        handoff.seal(CallOutcome("ended", None, 0, CallEnd.CALLER))
    finally:
        tmp_path.chmod(0o700)
    wire = handoff.wire()
    assert "hung up" in str(wire["partial_reason"])
    assert wire["stored"] is False


def test_a_confirmed_answer_retires_the_earlier_deferral_of_the_same_question(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    handoff.record(_note(NoteKind.OPEN, "later", question="retry"))
    _answer(handoff, "retry")
    _answer(handoff, "db", "A")
    handoff.seal(_ENDED_BY_AGENT)
    wire = handoff.wire()
    assert wire["status"] == "complete"
    assert [a["question"] for a in _list(handoff, "answers")] == ["retry", "db"]
    assert _list(handoff, "unresolved") == []
    stored = HandoffFile.read(tmp_path, "c" * 32)
    assert stored["unresolved"] == []


def test_a_deferral_of_a_question_nobody_answered_still_stands(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    handoff.record(_note(NoteKind.OPEN, "later", question="retry"))
    _answer(handoff, "db", "A")
    handoff.seal(_ENDED_BY_AGENT)
    assert [u["why"] for u in _list(handoff, "unresolved")] == ["deferred"]


def _latest_wins(tmp_path: Path, first: NoteKind, then: NoteKind) -> Handoff:
    handoff = _handoff(tmp_path)
    for kind in (first, then):
        if kind is NoteKind.ANSWER:
            _answer(handoff, "retry")
        else:
            handoff.record(_note(NoteKind.OPEN, "later", question="retry"))
    _answer(handoff, "db", "A")
    handoff.seal(_ENDED_BY_AGENT)
    return handoff


def test_a_deferral_after_an_answer_reports_the_deferral_not_the_answer(
    tmp_path: Path,
) -> None:
    handoff = _latest_wins(tmp_path, NoteKind.ANSWER, NoteKind.OPEN)
    for wire in (handoff.wire(), HandoffFile.read(tmp_path, "c" * 32)):
        answers = cast("list[dict[str, str]]", wire["answers"])
        unresolved = cast("list[dict[str, str]]", wire["unresolved"])
        assert [a["question"] for a in answers] == ["db"]
        assert [(u["question"], u["why"]) for u in unresolved] == [
            ("retry", "deferred")
        ]


def test_an_answer_after_a_deferral_reports_the_answer_and_no_deferral(
    tmp_path: Path,
) -> None:
    handoff = _latest_wins(tmp_path, NoteKind.OPEN, NoteKind.ANSWER)
    for wire in (handoff.wire(), HandoffFile.read(tmp_path, "c" * 32)):
        answers = cast("list[dict[str, str]]", wire["answers"])
        assert [a["question"] for a in answers] == ["retry", "db"]
        assert wire["unresolved"] == []


def test_an_answer_after_a_deferral_needs_no_supersedes(tmp_path: Path) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    handoff.record(_note(NoteKind.OPEN, "postpone", question="db"))
    _answer(handoff, "db", "B")  # The person's new word: no supersedes needed.
    assert [a["choice"] for a in _list(handoff, "answers")] == ["B"]


def test_a_second_answer_with_no_deferral_between_still_needs_supersedes(
    tmp_path: Path,
) -> None:
    handoff = _handoff(tmp_path)
    _answer(handoff, "db", "A")
    with pytest.raises(ValueError, match="already answered by note 1"):
        _answer(handoff, "db", "B")
