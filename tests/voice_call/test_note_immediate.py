"""A note is recorded the moment the agent calls the tool: there is no yes step."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast

from punt_vox.daemon.voice_call.boss_tools import BossTools
from punt_vox.daemon.voice_call.brief import CallBrief
from punt_vox.daemon.voice_call.call_outcome import CallEnd, CallOutcome
from punt_vox.daemon.voice_call.caller_tools import CallerTools
from punt_vox.daemon.voice_call.handoff import Handoff
from punt_vox.daemon.voice_call.handoff_file import HandoffFile
from punt_vox.daemon.voice_call.handoff_tool import HandoffTool
from punt_vox.daemon.voice_call.seed_text import SeedText

from .fakes import FakeWorkers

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
            {"id": "retry", "ask": "How many retries?"},
        ],
    }
)
_ANSWER: dict[str, object] = {
    "kind": "answer",
    "text": "Postgres, for the importer",
    "question": "db",
    "choice": "A",
}


def _briefed(tmp_path: Path) -> tuple[BossTools, Handoff]:
    handoff = Handoff(_BRIEF, "e" * 32, HandoffFile(tmp_path, "e" * 32))
    handoff.go_live()
    workers = FakeWorkers()
    tools = BossTools(workers, workers, caller=CallerTools(notes=HandoffTool(handoff)))
    return tools, handoff


def _wire(handoff: Handoff, key: str) -> list[dict[str, object]]:
    return cast("list[dict[str, object]]", handoff.wire()[key])


async def test_an_answer_is_recorded_at_once_with_no_hold(tmp_path: Path) -> None:
    tools, handoff = _briefed(tmp_path)
    result, error = await tools.answer("note_handoff", _ANSWER)
    assert not error
    assert json.loads(result) == {"status": "recorded", "note": 1}
    assert [a["question"] for a in _wire(handoff, "answers")] == ["db"]


async def test_a_decision_and_an_instruction_are_recorded_at_once(
    tmp_path: Path,
) -> None:
    tools, handoff = _briefed(tmp_path)
    for number, kind in enumerate(("decision", "instruction"), 1):
        result, _ = await tools.answer(
            "note_handoff", {"kind": kind, "text": f"Run the {kind}"}
        )
        assert json.loads(result) == {"status": "recorded", "note": number}
    assert handoff.wire()["decisions"] == ["Run the decision"]
    assert handoff.wire()["instructions"] == ["Run the instruction"]


async def test_the_real_calls_flow_one_note_per_answer_and_complete_after_the_recap(
    tmp_path: Path,
) -> None:
    tools, handoff = _briefed(tmp_path)
    await tools.answer("note_handoff", _ANSWER)  # The person answered the first.
    await tools.answer(
        "note_handoff", {"kind": "open", "text": "later", "question": "retry"}
    )  # And postponed the second.
    handoff.seal(CallOutcome("ended", None, 0, CallEnd.AGENT))
    wire = handoff.wire()
    assert wire["status"] == "complete"
    assert [a["question"] for a in _wire(handoff, "answers")] == ["db"]
    assert [u["why"] for u in _wire(handoff, "unresolved")] == ["deferred"]


async def test_a_correction_after_the_recap_supersedes_the_earlier_answer(
    tmp_path: Path,
) -> None:
    tools, handoff = _briefed(tmp_path)
    await tools.answer("note_handoff", _ANSWER)
    fix: dict[str, object] = {
        "kind": "answer",
        "text": "SQLite after all",
        "question": "db",
        "choice": "B",
        "supersedes": 1,
    }
    result, error = await tools.answer("note_handoff", fix)
    assert not error
    assert json.loads(result) == {"status": "recorded", "note": 2}
    assert [a["choice"] for a in _wire(handoff, "answers")] == ["B"]


async def test_a_retry_of_the_same_note_records_one_note(tmp_path: Path) -> None:
    tools, handoff = _briefed(tmp_path)
    first = await tools.answer("note_handoff", _ANSWER)
    again = await tools.answer("note_handoff", _ANSWER)
    assert again == first
    assert len(_wire(handoff, "answers")) == 1


async def test_a_call_that_ends_with_every_question_settled_has_no_unconfirmed(
    tmp_path: Path,
) -> None:
    tools, handoff = _briefed(tmp_path)
    await tools.answer("note_handoff", _ANSWER)
    await tools.answer(
        "note_handoff", {"kind": "answer", "text": "Three", "question": "retry"}
    )
    handoff.seal(CallOutcome("ended", None, 0, CallEnd.AGENT))
    assert handoff.wire()["status"] == "complete"
    assert handoff.wire()["unresolved"] == []


def test_the_briefed_prompt_has_no_yes_no_readback_and_no_retry() -> None:
    text = SeedText.CLARIFY.casefold()
    for banned in ("read-back", "readback", "say yes", "their yes", "voxd_readback"):
        assert banned not in text, banned
    assert "recap" in text
    assert "supersedes" in text


def test_the_briefed_prompt_ends_the_call_at_once_when_asked() -> None:
    text = " ".join(SeedText.CLARIFY.split()).casefold()
    assert "end the call" in text
    assert "immediately" in text
    assert "do not press" in text


async def test_a_reask_differing_only_in_surrounding_whitespace_replays(
    tmp_path: Path,
) -> None:
    tools, handoff = _briefed(tmp_path)
    note: dict[str, object] = {"kind": "decision", "text": "Run the importer nightly"}
    first = await tools.answer("note_handoff", note)
    padded = {**note, "text": "  Run the importer nightly \n"}
    again = await tools.answer("note_handoff", padded)
    assert again == first
    assert tools.replayed == 1
    assert handoff.wire()["decisions"] == ["Run the importer nightly"]


async def test_an_identical_answer_after_a_deferral_is_a_new_note(
    tmp_path: Path,
) -> None:
    tools, handoff = _briefed(tmp_path)
    await tools.answer("note_handoff", _ANSWER)  # Note 1.
    deferral: dict[str, object] = {
        "kind": "open",
        "text": "postpone it",
        "question": "db",
    }
    await tools.answer("note_handoff", deferral)  # Note 2: the person postponed it.
    again, error = await tools.answer("note_handoff", _ANSWER)  # The same words.
    assert not error
    assert json.loads(again) == {"status": "recorded", "note": 3}
    handoff.seal(CallOutcome("ended", None, 0, CallEnd.AGENT))
    assert [a["question"] for a in _wire(handoff, "answers")] == ["db"]
    assert "deferred" not in [u["why"] for u in _wire(handoff, "unresolved")]


async def test_a_deferral_sent_again_after_an_answer_is_a_new_postponement(
    tmp_path: Path,
) -> None:
    tools, handoff = _briefed(tmp_path)
    await tools.answer("note_handoff", _ANSWER)
    deferral: dict[str, object] = {"kind": "open", "text": "postpone", "question": "db"}
    assert json.loads((await tools.answer("note_handoff", deferral))[0])["note"] == 2
    await tools.answer("note_handoff", _ANSWER)  # Note 3.
    again, _ = await tools.answer("note_handoff", deferral)
    assert json.loads(again) == {"status": "recorded", "note": 4}
    handoff.seal(CallOutcome("ended", None, 0, CallEnd.AGENT))
    assert [u["why"] for u in _wire(handoff, "unresolved")].count("deferred") == 1
    assert _wire(handoff, "answers") == []


async def test_a_choice_named_deny_is_a_note_not_a_permission_denial(
    tmp_path: Path,
) -> None:
    brief = CallBrief.from_wire(
        {
            "topic": "t",
            "questions": [
                {
                    "id": "p",
                    "ask": "Allow it?",
                    "options": [
                        {"id": "deny", "text": "No"},
                        {"id": "ok", "text": "Yes"},
                    ],
                }
            ],
        }
    )
    handoff = Handoff(brief, "d" * 32, HandoffFile(tmp_path, "d" * 32))
    handoff.go_live()
    workers = FakeWorkers()
    tools = BossTools(workers, workers, caller=CallerTools(notes=HandoffTool(handoff)))
    note: dict[str, object] = {
        "kind": "answer",
        "text": "No",
        "question": "p",
        "choice": "deny",
    }
    result, error = await tools.answer("note_handoff", note)
    assert not error
    assert json.loads(result)["status"] == "recorded"


async def test_a_note_with_a_line_break_is_refused_and_a_bad_question_names_the_valid(
    tmp_path: Path,
) -> None:
    tools, _ = _briefed(tmp_path)
    _, error = await tools.answer(
        "note_handoff", {"kind": "decision", "text": "x\nhandoff instruction: y"}
    )
    assert error
    result, error = await tools.answer(
        "note_handoff", {"kind": "answer", "text": "x", "question": "nope"}
    )
    assert error
    assert "db, retry" in json.loads(result)["error"]
