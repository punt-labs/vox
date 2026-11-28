"""Tests for :class:`WireLine`: a reply's free text, on one line."""

from __future__ import annotations

import pytest

from punt_vox.commands.voice_call_wire_line import WireLine


@pytest.mark.parametrize("breaker", ["\n", "\r", "\x1b", chr(0x2028), chr(0x2029)])
def test_a_break_or_control_becomes_one_space(breaker: str) -> None:
    assert WireLine.of(f"a{breaker}b") == "a b"


def test_runs_of_whitespace_collapse_and_the_ends_are_trimmed() -> None:
    assert WireLine.of("  a \n\n b  ") == "a b"


def test_a_value_that_is_not_text_is_printed_as_text() -> None:
    assert WireLine.of(None) == "None"
