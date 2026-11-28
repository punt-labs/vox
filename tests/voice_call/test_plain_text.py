"""Tests for :class:`PlainText`: one line a reader cannot see as two."""

from __future__ import annotations

import pytest

from punt_vox.voxd.voice_call.plain_text import PlainText

_BREAKS = ["\n", "\r", "\t", "\x00", "\x1b", "\x85", chr(0x2028), chr(0x2029)]


@pytest.mark.parametrize("breaker", _BREAKS)
def test_a_control_or_line_separator_is_not_plain(breaker: str) -> None:
    assert not PlainText(f"a{breaker}b").is_plain


def test_ordinary_words_and_punctuation_are_plain() -> None:
    assert PlainText("Postgres, for the importer (v2): yes!").is_plain


def test_require_names_the_field() -> None:
    with pytest.raises(ValueError, match="text must be one line"):
        PlainText("a\nb").require("text")


@pytest.mark.parametrize("breaker", _BREAKS)
def test_one_line_turns_every_break_into_a_space(breaker: str) -> None:
    assert PlainText(f"a{breaker}b").one_line() == "a b"
