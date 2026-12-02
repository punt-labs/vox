"""Tests for :class:`SpokenWords`: plain word matching, with no number parsing."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.spoken_words import SpokenWords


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
