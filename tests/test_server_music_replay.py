"""Tests for the replay verbs (punt_vox.mcp.music_replay.ReplayVerbs).

Driven directly with the in-memory ``FakeProgramGateway`` and a real
:class:`MusicPreference`, so the genre each replay records, the warning a failed
lookup adds, and the catalog reads it makes are asserted without a wire.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from _program_fakes import FakeProgramGateway

from punt_vox.core.types.programs.control import ProgramSummary
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.music_args import MusicArgs
from punt_vox.mcp.music_phrases import MusicMarquee
from punt_vox.mcp.music_replay import ReplayVerbs
from punt_vox.mcp.vibe_command import MusicPreference

if TYPE_CHECKING:
    import pytest


def _verb(program: FakeProgramGateway, pref: MusicPreference) -> ReplayVerbs:
    return ReplayVerbs(lambda: program, lambda: pref, MusicMarquee())


def _play(style: str | None = None, album_id: str | None = None) -> MusicArgs:
    return MusicArgs(subcommand="play", style=style, album_id=album_id)


def test_id_replay_names_the_albums_genre() -> None:
    album = ProgramSummary(
        id="a1", style="trance", vibe="calm", format="music", ready=3
    )
    pref = MusicPreference(VibeTraceLog.default(), "techno")

    reply = json.loads(
        _verb(FakeProgramGateway(catalog=(album,)), pref).play(_play(album_id="a1"))
    )

    assert reply == {"message": reply["message"], "applied": True}
    assert pref.style == "trance"


def test_failed_lookup_clears_the_style_warns_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    program = FakeProgramGateway(catalog_error="catalog down")
    pref = MusicPreference(VibeTraceLog.default(), "techno")

    reply = json.loads(_verb(program, pref).play(_play(album_id="a1")))

    assert reply["applied"] is True
    assert reply["warning"] == "genre lookup failed; vibe hint suppressed"
    assert pref.style is None
    assert "catalog down" in caplog.text


def test_named_style_reads_no_catalog() -> None:
    program = FakeProgramGateway(catalog_error="catalog down")
    pref = MusicPreference(VibeTraceLog.default())

    reply = json.loads(_verb(program, pref).play(_play(style="klezmer")))

    assert "warning" not in reply
    assert program.verbs() == ["select"]
    assert pref.style == "klezmer"


def test_rejected_replay_leaves_the_style_and_reads_no_catalog() -> None:
    program = FakeProgramGateway(applied=False, reason="no such album")
    pref = MusicPreference(VibeTraceLog.default(), "techno")

    reply = json.loads(_verb(program, pref).play(_play(album_id="zz")))

    assert reply["applied"] is False
    assert program.verbs() == ["select"]
    assert pref.style == "techno"


def test_saved_lists_the_catalog() -> None:
    album = ProgramSummary(
        id="a1", style="trance", vibe="calm", format="music", ready=3
    )
    program = FakeProgramGateway(catalog=(album,))

    reply = json.loads(_verb(program, MusicPreference(VibeTraceLog.default())).saved())

    assert [entry["id"] for entry in reply["programs"]] == ["a1"]
    assert program.verbs() == ["catalog"]
