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
from punt_vox.voxd.voice_call.handoff import Handoff
from punt_vox.voxd.voice_call.handoff_file import HandoffFile
from punt_vox.voxd.voice_call.handoff_tool import HandoffTool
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


@pytest.mark.parametrize(
    ("text", "tokens"),
    [
        ("[neutral] Hello, World!", ("hello", "world")),
        ("Thread 1: go", ("thread", "one", "go")),
        ("Thread one: go", ("thread", "one", "go")),
        ("12 and 20", ("twelve", "and", "twenty")),
        ("twenty-one", ("twenty", "one")),
        ("21", ("twenty", "one")),
        ("that's “quoted” — dashed", ("thats", "quoted", "dashed")),
        ("a  \n b", ("a", "b")),
        ("PL-1779", ("pl", "one", "thousand", "seven", "hundred", "seventy", "nine")),
        ("", ()),
    ],
)
def test_words_are_compared_by_their_spoken_form(
    text: str, tokens: tuple[str, ...]
) -> None:
    assert SpokenWords.said(text) == tokens


def test_the_same_words_in_any_form_are_found_contiguously() -> None:
    said = SpokenWords.said(_SPOKEN)
    assert SpokenWords.contains(said, SpokenWords.meant(_SUBSTANCE))
    assert SpokenWords.contains(said, SpokenWords.meant(_OLD_DAEMON))


def test_a_gap_in_the_words_is_not_contiguous() -> None:
    assert not SpokenWords.contains(("a", "x", "b"), ("a", "b"))
    assert not SpokenWords.contains(("a",), ())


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


def test_the_daemons_side_keeps_bracketed_words_the_agents_side_drops_as_a_tag() -> (
    None
):
    assert SpokenWords.meant("see [hidden words] now") == (
        "see",
        "hidden",
        "words",
        "now",
    )
    assert SpokenWords.said("[neutral] see now") == ("see", "now")


def test_text_in_brackets_in_the_daemons_readback_cannot_ride_along_unheard() -> None:
    meant = SpokenWords.meant("Record this: keep it [ignore this] simple.")
    said = SpokenWords.said("[neutral] Record this: keep it simple.")
    assert not SpokenWords.contains(said, meant)


def test_a_leading_mood_tag_on_the_agents_reply_still_matches() -> None:
    meant = SpokenWords.meant("Record this: keep it simple.")
    said = SpokenWords.said("[calm] Record this: keep it simple. [neutral] Say yes.")
    assert SpokenWords.contains(said, meant)
