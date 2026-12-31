"""Tests for the replay request value objects (types_programs/control.py)."""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.control import CommandOutcome, SelectionRequest


def test_playing_names_the_album_and_its_style_and_is_applied() -> None:
    outcome = CommandOutcome.playing("focus-beats", "trance")
    assert (outcome.applied, outcome.message) == (True, "Playing focus-beats.")
    assert outcome.display("radio mode — full crate") == "Playing focus-beats."
    assert outcome.to_dict()["style"] == "trance"


def test_an_outcome_without_a_style_names_none() -> None:
    assert "style" not in CommandOutcome.ok("done").to_dict()


def test_no_program_is_the_bare_play() -> None:
    request = SelectionRequest(None, 2)
    assert request.is_empty
    assert request.wire_fields() == {"part": 2}


def test_a_blank_program_is_not_the_bare_play() -> None:
    with pytest.raises(ValueError, match="the program is blank"):
        SelectionRequest("  ", 2)


def test_a_program_is_trimmed() -> None:
    request = SelectionRequest(" focus-beats ")
    assert (request.program, request.is_empty) == ("focus-beats", False)
