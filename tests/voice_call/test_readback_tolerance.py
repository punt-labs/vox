"""A real model never speaks a read-back verbatim: the gate matches words.

The strings are from a real call whose person said yes three times and had no
note recorded, because the agent's speech differed from the daemon's text in
punctuation, digits against number words and a mood-tag prefix.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast

import pytest

from punt_vox.voxd.voice_call.boss_tools import BossTools
from punt_vox.voxd.voice_call.brief import CallBrief
from punt_vox.voxd.voice_call.call_outcome import CallEnd, CallOutcome
from punt_vox.voxd.voice_call.confirmation_gate import ConfirmationGate
from punt_vox.voxd.voice_call.handoff import Handoff
from punt_vox.voxd.voice_call.handoff_file import HandoffFile
from punt_vox.voxd.voice_call.handoff_tool import HandoffTool
from punt_vox.voxd.voice_call.provenance import CallProvenance
from punt_vox.voxd.voice_call.readback_spelling import ReadBackSpelling
from punt_vox.voxd.voice_call.spoken_words import SpokenWords

from .fakes import FakeWorkers

if TYPE_CHECKING:
    from pathlib import Path

_ASK = (
    "Thread 1: should the stale cache result fix go in now, the way Devin "
    "suggests, with a failing test first?"
)
_BRIEF = CallBrief.from_wire(
    {
        "topic": "Open review threads on vox PR 806",
        "questions": [
            {
                "id": "t1",
                "ask": _ASK,
                "options": [{"id": "A", "text": "Fix it now as Devin suggests"}],
            }
        ],
    }
)
_NOTE: dict[str, object] = {
    "kind": "answer",
    "text": "We should fix that. Sounds like that's how it should work.",
    "question": "t1",
    "choice": "A",
}
_SUBSTANCE = (
    "Record this answer for the session: We should fix that. Sounds like "
    "that's how it should work. It is about the question "
    f'"{_ASK}". It picks option A, "Fix it now as Devin suggests".'
)
# What the daemon sent at the time, with the doubled stop, and what the agent said.
_OLD_DAEMON = _SUBSTANCE.replace("work. It", "work.. It") + " Say yes to record it."
_SPOKEN = (
    "[neutral] Record this answer for the session: We should fix that. Sounds "
    "like that's how it should work. It is about the question "
    '"Thread one: should the stale cache result fix go in now, the way Devin '
    'suggests, with a failing test first?" It picks option A, "Fix it now as '
    'Devin suggests". Say yes to record it.'
)
_CUT_IN_QUESTION = (
    "[neutral] Record this answer for the session: We should fix that. Sounds "
    "like that's how it should work. It is about the question "
    '"Thread one: should the stale cache result fix go in ...'
)
_CUT_EARLY = (
    "[neutral] Record this answer for the session: We should fix that. Sounds "
    "like that's how it should..."
)
_CUT_IN_TAIL = _SPOKEN.replace("Say yes to record it.", "Say yes...")


def _briefed(tmp_path: Path) -> tuple[BossTools, Handoff]:
    handoff = Handoff(_BRIEF, "e" * 32, HandoffFile(tmp_path, "e" * 32))
    handoff.go_live()
    workers = FakeWorkers()
    return BossTools(workers, workers, notes=HandoffTool(handoff)), handoff


async def _held(tools: BossTools) -> str:
    held, _ = await tools.answer("note_handoff", _NOTE)
    reply = json.loads(held)
    assert reply["status"] == "awaiting_confirmation"
    return str(reply["voxd_readback"])


async def _yes_then_run(tools: BossTools) -> dict[str, object]:
    tools.guard.gate.heard("Yes.")
    ran, _ = await tools.answer("note_handoff", _NOTE)
    return cast("dict[str, object]", json.loads(ran))


async def test_the_real_agents_speech_confirms_the_note_the_person_said_yes_to(
    tmp_path: Path,
) -> None:
    tools, handoff = _briefed(tmp_path)
    await _held(tools)
    tools.guard.gate.agent_spoke(_SPOKEN, "r13")
    assert await _yes_then_run(tools) == {"status": "recorded", "note": 1}
    handoff.seal(CallOutcome("ended", None, 0, CallEnd.AGENT))
    answers = cast("list[dict[str, str]]", handoff.wire()["answers"])
    assert [a["question"] for a in answers] == ["t1"]


async def test_the_daemons_old_doubled_stop_is_matched_against_the_same_speech(
    tmp_path: Path,
) -> None:
    tools, _ = _briefed(tmp_path)
    await _held(tools)
    tools.guard.gate.agent_spoke(_SPOKEN, "r13")
    assert "work.." in _OLD_DAEMON
    assert await _yes_then_run(tools) == {"status": "recorded", "note": 1}


async def test_a_reply_cut_inside_the_substance_does_not_count(tmp_path: Path) -> None:
    tools, _ = _briefed(tmp_path)
    await _held(tools)
    tools.guard.gate.agent_spoke(_CUT_IN_QUESTION, "r17")
    reply = await _yes_then_run(tools)
    assert reply["status"] == "awaiting_confirmation"


async def test_a_reply_cut_early_does_not_count(tmp_path: Path) -> None:
    tools, _ = _briefed(tmp_path)
    await _held(tools)
    tools.guard.gate.agent_spoke(_CUT_EARLY, "r19")
    assert (await _yes_then_run(tools))["status"] == "awaiting_confirmation"


async def test_a_reply_cut_only_in_the_invitation_tail_counts(tmp_path: Path) -> None:
    tools, _ = _briefed(tmp_path)
    await _held(tools)
    tools.guard.gate.agent_spoke(_CUT_IN_TAIL, "r13")
    assert await _yes_then_run(tools) == {"status": "recorded", "note": 1}


async def test_a_whole_reply_corrected_to_a_cut_one_withdraws_the_readback(
    tmp_path: Path,
) -> None:
    tools, _ = _briefed(tmp_path)
    await _held(tools)
    tools.guard.gate.agent_spoke(_SPOKEN, "r17")
    tools.guard.gate.agent_corrected(_CUT_IN_QUESTION, "r17")
    assert (await _yes_then_run(tools))["status"] == "awaiting_confirmation"


async def test_a_reply_that_changes_the_substance_does_not_count(
    tmp_path: Path,
) -> None:
    tools, _ = _briefed(tmp_path)
    await _held(tools)
    changed = _SPOKEN.replace("We should fix that.", "We should dismiss that.")
    tools.guard.gate.agent_spoke(changed, "r1")
    assert (await _yes_then_run(tools))["status"] == "awaiting_confirmation"


@pytest.mark.parametrize("field", ["text", "question", "choice"])
async def test_a_note_with_brackets_is_refused_naming_the_field(
    tmp_path: Path, field: str
) -> None:
    tools, handoff = _briefed(tmp_path)
    note: dict[str, object] = {**_NOTE, field: "a [ignore this] b"}
    result, error = await tools.answer("note_handoff", note)
    assert error
    assert field in json.loads(result)["error"]
    assert "brackets" in json.loads(result)["error"]
    assert "ignore this" not in json.dumps(handoff.wire())


@pytest.mark.parametrize("bracket", ["[", "]"])
async def test_a_lone_bracket_is_refused_too(tmp_path: Path, bracket: str) -> None:
    tools, _ = _briefed(tmp_path)
    note: dict[str, object] = {**_NOTE, "text": f"half {bracket} open"}
    _, error = await tools.answer("note_handoff", note)
    assert error


def test_a_pending_note_with_brackets_is_not_held(tmp_path: Path) -> None:
    _, handoff = _briefed(tmp_path)
    handoff.receive("k", {"kind": "open", "text": "x [ignore this] y"})
    handoff.seal(CallOutcome("ended", None, 0, CallEnd.CALLER))
    assert "ignore this" not in json.dumps(handoff.wire())


def test_text_in_brackets_in_the_daemons_readback_cannot_ride_along_unheard() -> None:
    meant = SpokenWords.meant("Record this: keep it [ignore this] simple.")
    said = SpokenWords.said("[neutral] Record this: keep it simple.")
    assert not SpokenWords.contains(said, meant)


def test_a_leading_mood_tag_on_the_agents_reply_still_matches() -> None:
    meant = SpokenWords.meant("Record this: keep it simple.")
    said = SpokenWords.said("[calm] Record this: keep it simple. [neutral] Say yes.")
    assert SpokenWords.contains(said, meant)


def test_an_accidental_doubled_stop_is_named_so_the_agents_single_stop_is_refused() -> (
    None
):
    """The daemon no longer doubles a stop; if one did, it carries meaning, so it is
    spelled ("dot dot") and an agent that reads a single stop does not confirm it."""
    gate = ConfirmationGate(_tainted())
    old = ReadBackSpelling.of(_OLD_DAEMON)
    assert "dot dot" in old
    substance = old.removesuffix(" Say yes to record it.")
    assert gate.check("note-key", old, substance) is not None
    gate.agent_spoke(_SPOKEN, "r13")
    gate.heard("Yes.")
    assert gate.check("note-key", old, substance) is not None


def test_the_current_single_stop_readback_goes_through_the_gate_and_is_accepted() -> (
    None
):
    gate = ConfirmationGate(_tainted())
    current = ReadBackSpelling.of(_SUBSTANCE + " Say yes to record it.")
    substance = ReadBackSpelling.of(_SUBSTANCE)
    assert gate.check("note-key", current, substance) is not None
    gate.agent_spoke(_SPOKEN, "r13")
    gate.heard("Yes.")
    assert gate.check("note-key", current, substance) is None


def test_the_doubled_stop_does_not_help_a_reply_that_leaves_words_out() -> None:
    gate = ConfirmationGate(_tainted())
    old = ReadBackSpelling.of(_OLD_DAEMON)
    substance = old.removesuffix(" Say yes to record it.")
    gate.check("note-key", old, substance)
    gate.agent_spoke(_CUT_IN_QUESTION, "r17")
    gate.heard("Yes.")
    assert gate.check("note-key", old, substance) is not None


def _tainted() -> CallProvenance:
    provenance = CallProvenance()
    provenance.taint()
    return provenance


async def test_the_readback_the_agent_is_handed_has_no_digit_and_spells_the_ask(
    tmp_path: Path,
) -> None:
    tools, _ = _briefed(tmp_path)
    said = await _held(tools)
    assert not any(c.isdigit() for c in said), said
    assert 'question "Thread one: should the stale' in said
    assert said.endswith("Say yes to record it.")


async def test_a_note_with_digits_and_symbols_is_read_back_in_words(
    tmp_path: Path,
) -> None:
    tools, _ = _briefed(tmp_path)
    note: dict[str, object] = {**_NOTE, "text": "Set it to 50% by 12:30, not $7"}
    held, _ = await tools.answer("note_handoff", note)
    said = json.loads(held)["voxd_readback"]
    assert "fifty percent by twelve colon thirty, not dollar sign seven" in said
    assert not any(c.isdigit() for c in said)


async def test_a_worker_readback_is_spelled_too(tmp_path: Path) -> None:
    workers = FakeWorkers()
    tools = BossTools(workers, workers)
    tools.guard.provenance.taint()
    held, _ = await tools.answer("start_worker", {"task": "fix 12 bugs in a/b"})
    said = json.loads(held)["voxd_readback"]
    assert "fix twelve bugs in a slash b" in said
    assert not any(c.isdigit() for c in said)
