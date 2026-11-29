"""Tests for :class:`SpokenWords`: plain word matching, with no number parsing."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.confirmation_gate import ConfirmationGate
from punt_vox.voxd.voice_call.provenance import CallProvenance
from punt_vox.voxd.voice_call.readback_spelling import ReadBackSpelling
from punt_vox.voxd.voice_call.spoken_words import SpokenWords

_KEY = "k"


def _gate() -> ConfirmationGate:
    provenance = CallProvenance()
    provenance.taint()
    return ConfirmationGate(provenance)


def _held(text: str) -> tuple[ConfirmationGate, str]:
    """Hold a request whose read-back is ``text`` spelled, with a closing tail."""
    substance = ReadBackSpelling.of(f"Record this: {text}.")
    readback = f"{substance} Say yes to record it."
    gate = _gate()
    assert gate.check(_KEY, readback, substance) is not None
    return gate, readback


def _confirmed(text: str, spoken: str) -> bool:
    gate, readback = _held(text)
    gate.agent_spoke(spoken, "r1")
    gate.heard("yes")
    return gate.check(_KEY, readback) is None


@pytest.mark.parametrize(
    ("text", "tokens"),
    [
        ("[neutral] Hello, World!", ("hello", "world")),
        ("that's “quoted” — dashed", ("thats", "quoted", "dashed")),
        ("twenty-one", ("twenty", "one")),
        ("a  \n b", ("a", "b")),
        ("Thread 1: go", ("thread", "1", "go")),
        ("", ()),
    ],
)
def test_the_agents_words_are_plain_lowercase_words(
    text: str, tokens: tuple[str, ...]
) -> None:
    assert SpokenWords.said(text) == tokens


def test_a_digit_the_agent_speaks_stays_a_digit_and_is_never_a_number() -> None:
    assert SpokenWords.said("set it to 20") != SpokenWords.said("set it to twenty")
    assert SpokenWords.said("items[0]") == ("items", "0")


def test_only_the_agents_side_loses_its_mood_tags() -> None:
    assert SpokenWords.said("[calm] go [neutral] on") == ("go", "on")
    assert SpokenWords.meant("go [on] now") == ("go", "on", "now")


def test_an_index_in_brackets_is_never_taken_for_a_mood_tag() -> None:
    assert SpokenWords.said("use items[x] now") == ("use", "items", "x", "now")


def test_a_match_must_be_unbroken() -> None:
    assert SpokenWords.contains(("a", "b", "c"), ("b", "c"))
    assert not SpokenWords.contains(("a", "x", "b"), ("a", "b"))
    assert not SpokenWords.contains(("a",), ())


@pytest.mark.parametrize(
    "spoken",
    [
        "Record this: set the limit to twenty. Say yes to record it.",
        "[neutral] Record this: set the limit to twenty. Say yes",
        "Record this: set the limit to twenty.",
        "Record this: set the limit to twenty",
    ],
)
def test_the_substance_read_whole_counts_with_the_tail_whole_cut_or_missing(
    spoken: str,
) -> None:
    assert _confirmed("set the limit to 20", spoken)


@pytest.mark.parametrize(
    "spoken",
    [
        "Record this: set the limit to twenty one. Say yes to record it.",
        "Record this: set the limit to twenty thousand. Say yes to record it.",
        "Record this: set the limit to twenty five",
        "Record this: set the limit to 20. Say yes to record it.",
        "Record this: set the limit to twenty-one. Say yes to record it.",
        "Record this: set the limit to",
    ],
)
def test_a_reply_that_extends_changes_or_cuts_the_substance_does_not_count(
    spoken: str,
) -> None:
    assert not _confirmed("set the limit to 20", spoken)


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("use items[0]", "Record this: use items left bracket zero right bracket."),
        ("it is 50%", "Record this: it is fifty percent."),
        ("pay $100", "Record this: pay dollar sign one hundred."),
        ("it is -5", "Record this: it is minus five."),
        ("item 007", "Record this: item digits zero zero seven."),
        ("set 1,000", "Record this: set one comma digits zero zero zero."),
    ],
)
def test_the_spelled_words_confirm_what_they_spell(text: str, spoken: str) -> None:
    assert _confirmed(text, f"[neutral] {spoken} Say yes to record it.")


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("use items[0]", "Record this: use items left bracket one right bracket."),
        ("use items[0]", "Record this: use items zero."),
        ("it is 50%", "Record this: it is fifty."),
        ("pay $100", "Record this: pay one hundred."),
        ("it is -5", "Record this: it is five."),
        ("item 007", "Record this: item zero zero seven."),
        ("set 1,000", "Record this: set one thousand."),
        ("a<b", "Record this: a b."),
    ],
)
def test_other_words_do_not_confirm_what_the_daemon_spelled(
    text: str, spoken: str
) -> None:
    assert not _confirmed(text, f"{spoken} Say yes to record it.")
