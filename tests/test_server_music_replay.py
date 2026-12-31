"""Tests for playing saved albums (punt_vox.mcp.music_replay.ReplayVerbs).

The verbs run over the in-memory ``FakeProgramGateway`` and a real
:class:`MusicPreference`, so what a play sends, the genre it records for the
vibe hint, and the saved albums a refusal lists are asserted without a wire.
"""

from __future__ import annotations

import json

import pytest
from _program_fakes import FakeProgramGateway

from punt_vox.core.types.programs.control import ProgramSummary, SelectionRequest
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.music_phrases import REPLAY_RADIO, MusicMarquee
from punt_vox.mcp.music_replay import ReplayVerbs
from punt_vox.mcp.vibe_command import MusicPreference


def _verbs(
    program: FakeProgramGateway,
    # None: a fresh one, with no style playing.
    pref: MusicPreference | None = None,
) -> ReplayVerbs:
    style = pref or MusicPreference(VibeTraceLog.default())
    return ReplayVerbs(lambda: program, lambda: style, MusicMarquee())


def _techno() -> MusicPreference:
    return MusicPreference(VibeTraceLog.default(), "techno")


def test_play_sends_the_program_and_the_part() -> None:
    program = FakeProgramGateway()
    reply = json.loads(_verbs(program).play("Night Drive", 3))
    assert reply["applied"] is True
    assert program.verbs() == ["select"]
    assert program.calls[0].selection == SelectionRequest("Night Drive", 3)


def test_play_without_a_line_from_voxd_announces_a_radio() -> None:
    reply = json.loads(_verbs(FakeProgramGateway()).play("calm"))
    assert reply["message"] in {f"♪ {phrase}" for phrase in REPLAY_RADIO}


# None: albums of several styles play, so no one style is playing.
@pytest.mark.parametrize("style", ["trance", None])
def test_an_applied_play_records_the_style_voxd_names(style: str | None) -> None:
    pref = _techno()
    _verbs(FakeProgramGateway(select_style=style), pref).play("a1")
    assert pref.style == style


def test_a_refused_play_leaves_the_style() -> None:
    pref = _techno()
    program = FakeProgramGateway(applied=False, reason="no such album")
    reply = json.loads(_verbs(program, pref).play("zz"))
    assert reply == {"message": "♪ no such album", "applied": False}
    assert pref.style == "techno"


def test_a_blank_program_never_replays_the_last_one() -> None:
    gateway = FakeProgramGateway()
    reply = json.loads(_verbs(gateway).play("   "))
    assert "the program is blank" in reply["error"]
    assert gateway.verbs() == []


def test_a_bare_play_replays_the_last_one() -> None:
    gateway = FakeProgramGateway()
    _verbs(gateway).play()
    selection = gateway.calls[0].selection
    assert selection is not None
    assert selection.is_empty


def test_a_bare_play_with_no_history_lists_what_is_saved() -> None:
    album = ProgramSummary(
        id="a3f1c9", style="trance", vibe="calm", format="music", ready=3
    )
    program = FakeProgramGateway(
        catalog=(album,), select_error="no album played yet; specify an album"
    )
    reply = json.loads(_verbs(program).play())
    assert "no album played yet" in reply["error"]
    assert "a3f1c9" in reply["error"]
    assert program.verbs() == ["select", "catalog"]  # never a play of album #1


def test_a_fault_while_listing_keeps_the_first_refusal() -> None:
    program = FakeProgramGateway(
        select_error="no album played yet", catalog_error="catalog down"
    )
    assert json.loads(_verbs(program).play()) == {"error": "no album played yet"}


def test_an_unknown_program_is_an_error_without_the_list() -> None:
    refusal = "no program has the id, name, style or mood 'nope'"
    program = FakeProgramGateway(select_error=refusal)
    reply = json.loads(_verbs(program).play("nope"))
    assert reply == {"error": refusal}
    assert program.verbs() == ["select"]


def test_a_rejected_stop_keeps_the_style() -> None:
    pref = _techno()
    reply = json.loads(_verbs(FakeProgramGateway(applied=False), pref).stop())
    assert reply["applied"] is False
    assert pref.style == "techno"
