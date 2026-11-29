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
        ("Thread 1: go", ("thread", "1", "go")),
        ("Thread one: go", ("thread", "1", "go")),
        ("12 and 20", ("12", "and", "20")),
        ("twenty-one", ("21",)),
        ("21", ("21",)),
        ("that's “quoted” — dashed", ("thats", "quoted", "dashed")),
        ("a  \n b", ("a", "b")),
        ("PL-1779", ("pl", "1779")),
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
        "[",
        "hidden",
        "words",
        "]",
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


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("1.5", "15"),
        ("$100", "100"),
        ("-5", "5"),
        ("50%", "50"),
        ("1,000", "1000"),
        ("007", "7"),
        ("a<b", "a b"),
        ("a>b", "a b"),
        ("a=b", "a b"),
        ("3.14", "314"),
        ("1.50", "1.5"),
        ("€5", "$5"),
        ("+5", "5"),
    ],
)
def test_words_that_change_meaning_never_match_each_other(one: str, other: str) -> None:
    for meant_text, said_text in ((one, other), (other, one)):
        meant = SpokenWords.meant(f"set it to {meant_text} now")
        said = SpokenWords.said(f"set it to {said_text} now")
        assert not SpokenWords.contains(said, meant), (meant_text, said_text)


@pytest.mark.parametrize(
    ("digits", "words"),
    [
        ("Thread 1", "Thread one"),
        ("12", "twelve"),
        ("21", "twenty-one"),
        ("1779", "one thousand seven hundred seventy nine"),
        ("0", "zero"),
        ("100", "one hundred"),
    ],
)
def test_plain_whole_numbers_still_match_their_number_words(
    digits: str, words: str
) -> None:
    meant = SpokenWords.meant(f"it is {digits} today")
    said = SpokenWords.said(f"it is {words} today")
    assert SpokenWords.contains(said, meant)
    assert SpokenWords.contains(SpokenWords.said(f"it is {digits} today"), meant)


@pytest.mark.parametrize("literal", ["1.5", "$100", "-5", "50%", "1,000", "007"])
def test_a_number_with_a_sign_or_separator_matches_itself_exactly(literal: str) -> None:
    meant = SpokenWords.meant(f"set it to {literal} now")
    assert SpokenWords.contains(
        SpokenWords.said(f"[calm] set it to {literal} now"), meant
    )


def test_a_hyphen_between_letters_or_before_a_code_is_not_a_minus() -> None:
    assert SpokenWords.meant("PL-1779 e-mail") == ("pl", "1779", "e", "mail")


def test_a_sentence_final_stop_is_not_part_of_the_number() -> None:
    assert SpokenWords.meant("it costs 5.") == ("it", "costs", "5")
    assert SpokenWords.meant("a, 5, b") == ("a", "5", "b")


def _matches(meant_text: str, said_text: str) -> bool:
    return SpokenWords.contains(
        SpokenWords.said(said_text), SpokenWords.meant(meant_text)
    )


# (what the daemon meant, what the agent said): the agent's words are an
# acceptable rendering of the daemon's.
_MUST_MATCH = [
    ("set the limit to 20", "set the limit to twenty"),
    ("set the limit to 21", "[calm] set the limit to twenty-one"),
    ("set the limit to 21", "set the limit to twenty one."),
    ("it is 1779", "it is one thousand seven hundred seventy nine"),
    ("item 007", "item zero zero seven"),
    ("item 007", "item 007"),
    ("it is 50%", "it is 50 %"),
    ("it is 50%", "it is fifty percent"),
    ("it costs $100", "it costs $ 100"),
    ("it is -5", "it is - 5"),
    ("it is -5", "it is minus five"),
    ("it is 1.5", "it is one point five"),
    ("use items[0]", "use items[0]"),
    ("use items[1]", "[neutral] use items[1] now"),
    ("Thread 1: go", "Thread one: go"),
    ("12 left", "twelve left"),
    ("a twenty twenty plan", "a 20 20 plan"),
]
_MUST_NOT_MATCH = [
    ("set the limit to 20", "set the limit to twenty-one"),
    ("set the limit to 20", "set the limit to twenty one"),
    ("set the limit to 20", "set the limit to 20 1"),
    ("set the limit to 20", "set the limit to 205"),
    ("use items[0]", "use items[1]"),
    ("use items[1]", "use items[0]"),
    ("use items[0]", "use items 0"),
    ("item 007", "item seven"),
    ("item 007", "item 7"),
    ("item 7", "item 007"),
    ("item 7", "item zero zero seven"),
    ("it is 50%", "it is 50"),
    ("it is 50", "it is 50 %"),
    ("it costs $100", "it costs 100"),
    ("it is -5", "it is 5"),
    ("it is 5", "it is - 5"),
    ("it is 1.5", "it is fifteen"),
    ("it is 1,000", "it is 1000"),
    ("it is 1.5", "it is one five"),
    ("keep it [ignore this] simple", "keep it simple"),
]


@pytest.mark.parametrize(("meant", "said"), _MUST_MATCH)
def test_a_rendering_that_means_the_same_matches(meant: str, said: str) -> None:
    assert _matches(meant, said), (meant, said)


@pytest.mark.parametrize(("meant", "said"), _MUST_NOT_MATCH)
def test_a_rendering_that_changes_the_meaning_never_matches(
    meant: str, said: str
) -> None:
    assert not _matches(meant, said), (meant, said)


def test_the_old_doubled_stop_readback_goes_through_the_gate_and_is_accepted() -> None:
    gate = ConfirmationGate(_tainted())
    old_substance = _OLD_DAEMON.removesuffix(" Say yes to record it.")
    assert gate.check("note-key", _OLD_DAEMON, old_substance) is not None
    gate.agent_spoke(_SPOKEN, "r13")  # What the real agent said, single stops.
    gate.heard("Yes.")
    assert gate.check("note-key", _OLD_DAEMON, old_substance) is None


def test_the_doubled_stop_does_not_help_a_reply_that_leaves_words_out() -> None:
    gate = ConfirmationGate(_tainted())
    old_substance = _OLD_DAEMON.removesuffix(" Say yes to record it.")
    gate.check("note-key", _OLD_DAEMON, old_substance)
    gate.agent_spoke(_CUT_IN_QUESTION, "r17")
    gate.heard("Yes.")
    assert gate.check("note-key", _OLD_DAEMON, old_substance) is not None


def _tainted() -> CallProvenance:
    provenance = CallProvenance()
    provenance.taint()
    return provenance


_MUST_MATCH.extend(
    [
        ("set the limit to 20000", "set the limit to twenty thousand"),
        ("set the limit to 20000", "set the limit to 20 thousand"),
        ("set the limit to 20.5", "set the limit to twenty point five"),
        ("set the limit to 20.5", "set the limit to 20 point 5"),
        ("set the limit to 500", "set the limit to 5 hundred"),
        ("set to 21", "set to twenty-one"),
    ]
)
_MUST_NOT_MATCH.extend(
    [
        ("set the limit to 20", "set the limit to twenty thousand"),
        ("set the limit to 20", "set the limit to twenty point five"),
        ("set the limit to 20", "set the limit to twenty million"),
        ("set the limit to 20", "set the limit to 20 thousand"),
        ("set the limit to 20", "set the limit to 20 point five"),
        ("set the limit to 20", "set the limit to 20 million"),
        ("set the limit to 20", "set the limit to 20 billion"),
        ("set to 21", "set to twenty. one"),
        ("set to 42", "set to forty, two"),
        ("set to 21", "set to twenty; one"),
        ("set to 21", "set to twenty\none"),
        ("set to 20", "set to twenty: one"),
        ("it is 50%", "it is 50. %"),
        ("it is 5", "it is minus. five"),
    ]
)


@pytest.mark.parametrize(
    ("text", "tokens"),
    [
        ("twenty. One", ("20", "1")),
        ("forty, two", ("40", "2")),
        ("twenty; one", ("20", "1")),
        ("20 thousand", ("20000",)),
        ("20 point five", ("20.5",)),
        ("5 hundred", ("500",)),
        ("twenty million", ("20", "million")),
        ("twenty point five", ("20.5",)),
        ("it is 1.5 now", ("it", "is", "1.5", "now")),
        ("see 5. Next", ("see", "5", "next")),
    ],
)
def test_numbers_join_across_words_and_scales_but_not_across_punctuation(
    text: str, tokens: tuple[str, ...]
) -> None:
    assert SpokenWords.said(text) == tokens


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
