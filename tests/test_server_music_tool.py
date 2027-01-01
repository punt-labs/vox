"""Tests for the music tools (punt_vox.mcp.music_tool.ProgramTools), one per verb.

Each tool is the function the server registers, called over an in-memory
gateway -- no daemon, no socket -- so what each one sends, what it answers and
what it leaves alone are asserted without a wire.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from _program_fakes import (
    PROGRAM_VIEW,
    FakeCatalogGateway,
    FakeProgramGateway,
    music_tools,
)

from punt_vox.core.types.programs import Format, ProgramName, ProgramStatus
from punt_vox.core.types.programs.control import ProgramSummary, StartRequest
from punt_vox.core.types.programs.program_view import PartView
from punt_vox.core.types.programs.prompts import POOL_SIZE
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.core.usage import McpTool
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.vibe_command import MusicPreference

if TYPE_CHECKING:
    from collections.abc import Callable

_BASE = "deep techno"
_POOL = [f"variation {i}" for i in range(POOL_SIZE)]


def _create(gateway: FakeProgramGateway, /, **arguments: object) -> dict[str, object]:
    """Call ``music_create`` with *arguments* and a one-track script."""
    create: Callable[..., str] = music_tools(gateway)["music_create"]
    reply: dict[str, object] = json.loads(create(_BASE, **arguments))
    return reply


def _request(program: FakeProgramGateway) -> StartRequest:
    """Return the one creation that reached the gateway."""
    (call,) = program.calls
    assert call.request is not None
    return call.request


def test_every_tool_is_named_for_its_kind_and_its_verb() -> None:
    names = set(music_tools(FakeProgramGateway()))
    prefix = f"{Format.PLAYLIST.label}_"
    assert names == {tool.value for tool in McpTool if tool.value.startswith(prefix)}


def test_only_create_carries_the_rules_for_writing_prompts() -> None:
    tools = music_tools(FakeProgramGateway())
    says = {
        name: "music-create" in (function.__doc__ or "")
        for name, function in tools.items()
    }
    assert [name for name, said in says.items() if said] == ["music_create"]


def test_create_says_how_to_write_the_prompts() -> None:
    create = music_tools(FakeProgramGateway())["music_create"]
    doc = " ".join((create.__doc__ or "").split())
    assert "vary within the genre" in doc
    assert "never name an artist, band, composer or copyrighted work" in doc
    assert "``bad_prompt``" in doc


# ---------------------------------------------------------------------------
# music_create
# ---------------------------------------------------------------------------


def test_create_starts_a_creation() -> None:
    program = FakeProgramGateway(started=(1,))
    reply = _create(program, style="techno")
    assert (reply["applied"], reply["started"]) == (True, [1])
    assert program.verbs() == ["start"]
    assert _request(program).style == "techno"


def test_a_base_prompt_alone_is_one_track() -> None:
    program = FakeProgramGateway()
    _create(program)
    prompts = _request(program).prompts
    assert prompts is not None
    assert (prompts.base, prompts.track_count) == (_BASE, 1)


def test_twelve_variations_are_twelve_tracks() -> None:
    program = FakeProgramGateway()
    _create(program, variations=_POOL)
    prompts = _request(program).prompts
    assert prompts is not None
    assert (prompts.variations, prompts.track_count) == (tuple(_POOL), 12)


def test_create_passes_the_mood_and_trims_it() -> None:
    program = FakeProgramGateway()
    _create(program, vibe="  focused  ")
    assert _request(program).vibe == "focused"


# None: no mood was passed.
@pytest.mark.parametrize("vibe", [None, "   ", "!!! ... ???"])
def test_create_without_a_usable_mood_says_so(vibe: str | None) -> None:
    reply = _create(FakeProgramGateway(), style="techno", vibe=vibe)
    assert reply["note"] == StartRequest.NO_VIBE_NOTE


def test_a_titled_create_without_a_mood_says_the_title_names_it() -> None:
    reply = _create(FakeProgramGateway(), style="techno", title="Midnight Drive")
    assert reply["note"] == StartRequest.NO_VIBE_TITLED_NOTE


def test_create_with_a_mood_carries_no_note() -> None:
    reply = _create(FakeProgramGateway(), style="techno", vibe="wintery")
    assert "note" not in reply


@pytest.mark.parametrize(
    "vibe",
    [
        "<the new mood in one or two words>",
        "the new mood in one or two words",
        "<The New Mood In One Or Two Words>",
        "THE NEW MOOD IN ONE OR TWO WORDS",
    ],
)
def test_create_refuses_the_hint_placeholder_as_a_mood(vibe: str) -> None:
    program = FakeProgramGateway()
    reply = _create(program, style="techno", vibe=vibe)
    assert "placeholder" in str(reply["error"])
    assert program.calls == []


def test_create_refuses_a_style_with_no_usable_text() -> None:
    program = FakeProgramGateway()
    reply = _create(program, style="!!!", vibe="wintery")
    assert "style '!!!' has no usable text" in str(reply["error"])
    assert program.calls == []


def test_a_title_names_the_new_album() -> None:
    program = FakeProgramGateway()
    _create(program, title="  Midnight Drive  ")
    assert _request(program).name == "Midnight Drive"


def test_a_blank_style_is_absent() -> None:
    program = FakeProgramGateway()
    _create(program, style="  ")
    assert _request(program).style is None


@pytest.mark.parametrize("blank", ["", "  "])
@pytest.mark.parametrize("field", ["title", "program"])
def test_create_refuses_a_blank_title_or_program(field: str, blank: str) -> None:
    program = FakeProgramGateway()
    reply = _create(program, **{field: blank})
    assert f"the {field} is blank" in str(reply["error"])
    assert program.calls == []


@pytest.mark.parametrize("blank", ["", "  "])
@pytest.mark.parametrize("verb", ["play", "show", "get", "remove"])
def test_a_blank_program_is_refused(verb: str, blank: str) -> None:
    program, catalog = FakeProgramGateway(), FakeCatalogGateway()
    tool: Callable[..., str] = music_tools(program, catalog)[f"music_{verb}"]
    reply = json.loads(tool(blank, *(["/out"] if verb == "get" else [])))
    assert "the program is blank" in reply["error"]
    assert (program.calls, catalog.calls) == ([], [])


_WORDS = "like that, but slower"


def test_create_gives_back_the_request_and_the_source_last() -> None:
    """Long words come after the fields that the agent acts on."""
    program = FakeProgramGateway(started=(1,))
    reply = _create(
        program, vibe="calm", user_request=_WORDS, based_on="a3f1c9", based_on_track=3
    )
    request = _request(program)
    assert (request.user_request, request.based_on) == (_WORDS, "a3f1c9")
    assert request.based_on_track == 3
    assert list(reply)[-2:] == ["user_request", "based_on"]
    assert reply["user_request"] == _WORDS
    assert reply["based_on"] == {"id": "a3f1c9", "album": "Night Drive", "track": 3}
    assert "warning" not in reply


def test_create_warns_when_an_older_voxd_drops_the_record() -> None:
    program = FakeProgramGateway(started=(1,), records=False)
    reply = _create(program, vibe="calm", user_request=_WORDS)
    assert reply["warning"] == StartRequest.NOT_RECORDED


def test_create_that_makes_nothing_warns_of_nothing() -> None:
    program = FakeProgramGateway(applied=False, started=())
    reply = _create(program, vibe="calm", user_request=_WORDS, based_on="a3f1c9")
    assert "warning" not in reply


def test_create_refuses_a_source_track_without_its_album() -> None:
    program = FakeProgramGateway()
    reply = _create(program, based_on_track=3)
    assert "based_on_track needs based_on" in str(reply["error"])
    assert program.calls == []


def test_create_says_that_the_record_leaves_with_the_file() -> None:
    doc = music_tools(FakeProgramGateway())["music_create"].__doc__ or ""
    assert "Anyone given a copy of the file can read it" in " ".join(doc.split())


def test_a_program_is_added_to_and_keeps_its_tags() -> None:
    program = FakeProgramGateway()
    reply = _create(program, program="a3f1c9")
    assert _request(program).program == "a3f1c9"
    assert "note" not in reply


def test_a_program_and_a_title_are_refused_together() -> None:
    program = FakeProgramGateway()
    reply = _create(program, program="a3f1c9", title="Midnight Drive")
    assert "not both" in str(reply["error"])
    assert program.calls == []


def test_a_wrong_number_of_variations_is_a_clean_error() -> None:
    program = FakeProgramGateway()
    reply = _create(program, variations=["only one"])
    assert "exactly 12" in str(reply["error"])
    assert program.calls == []


def test_a_blank_base_prompt_is_a_clean_error() -> None:
    program = FakeProgramGateway()
    reply = json.loads(music_tools(program)["music_create"]("  "))
    assert "base_prompt" in reply["error"]
    assert program.calls == []


# ---------------------------------------------------------------------------
# music_status, music_list and music_show
# ---------------------------------------------------------------------------


def _rotating() -> ProgramStatus:
    return ProgramStatus.radio(ProgramName("ambient_techno"), NowPlaying(index=1, of=3))


def test_status_reports_an_idle_daemon() -> None:
    program = FakeProgramGateway()
    reply = json.loads(music_tools(program)["music_status"]())
    assert program.verbs() == ["status"]
    assert reply["music_mode"] == "off"
    assert reply["program"] == ProgramStatus.idle().to_dict()
    assert reply["message"].splitlines()[0] == "♪ Nothing playing."


def test_status_reports_what_plays() -> None:
    reply = json.loads(
        music_tools(FakeProgramGateway(status=_rotating()))["music_status"]()
    )
    assert (reply["music_mode"], reply["program"]["mode"]) == ("on", "playing")
    assert "ambient_techno" in reply["message"]


def test_status_reports_an_unreachable_daemon_as_an_error() -> None:
    tools = music_tools(FakeProgramGateway(status_error="voxd unreachable"))
    assert json.loads(tools["music_status"]()) == {"error": "voxd unreachable"}


def test_list_reports_an_album_being_made_and_its_unmade_tracks() -> None:
    album = ProgramSummary(
        id="a3f1c9",
        style="trance",
        vibe="calm",
        format="music",
        ready=5,
        total=5,
        making=True,
        unmade=2,
        last_unmade="429 Too Many Requests",
    )
    reply = json.loads(
        music_tools(FakeProgramGateway(catalog=(album,)))["music_list"]()
    )
    (record,) = reply["programs"]
    assert (record["id"], record["making"], record["unmade"]) == ("a3f1c9", True, 2)
    assert record["last_unmade"] == "429 Too Many Requests"
    assert "a3f1c9" in reply["message"]


def test_show_reports_the_parts_and_the_failures() -> None:
    program = FakeProgramGateway(view=PROGRAM_VIEW)
    reply = json.loads(music_tools(program)["music_show"]("Night Drive"))
    assert program.verbs() == ["show"]
    assert reply.pop("message") == f"♪ {PROGRAM_VIEW.summary.display_line()}"
    assert reply == PROGRAM_VIEW.to_wire()


def test_show_goes_on_from_the_part_it_is_given() -> None:
    parts = tuple(PartView(n, n, "A", None, "x" * 3_000) for n in range(1, 7))
    view = replace(PROGRAM_VIEW, parts=parts)
    show = music_tools(FakeProgramGateway(view=view))["music_show"]
    first = json.loads(show("Night Drive"))
    second = json.loads(show("Night Drive", from_part=first["next_part"]))
    assert second["parts"][0]["part"] == first["parts"][-1]["part"] + 1


def test_show_refuses_a_part_that_the_album_lacks() -> None:
    show = music_tools(FakeProgramGateway(view=PROGRAM_VIEW))["music_show"]
    assert "has 2 finished" in json.loads(show("Night Drive", from_part=9))["error"]


def test_show_warns_when_voxd_is_too_old_to_send_the_records() -> None:
    view = replace(PROGRAM_VIEW, has_records=False)
    reply = json.loads(
        music_tools(FakeProgramGateway(view=view))["music_show"]("Night Drive")
    )
    assert reply["warning"] == view.warning


def test_show_says_how_to_read_a_prompt_and_a_long_album() -> None:
    doc = music_tools(FakeProgramGateway())["music_show"].__doc__ or ""
    for word in ("``variation``", "``base_prompt``", "``next_part``", "saved to a"):
        assert word in doc


def test_show_of_an_unknown_program_is_an_error() -> None:
    reply = json.loads(music_tools(FakeProgramGateway())["music_show"]("nope"))
    assert reply == {"error": "no album named 'nope'"}


# ---------------------------------------------------------------------------
# music_stop, and what each group of tools leaves alone
# ---------------------------------------------------------------------------


def test_stop_stops_and_clears_the_playing_style() -> None:
    program = FakeProgramGateway()
    pref = MusicPreference(VibeTraceLog.default(), "techno")
    reply = json.loads(music_tools(program, pref=pref)["music_stop"]())
    assert reply["applied"] is True
    assert program.verbs() == ["stop"]
    assert pref.style is None


def test_the_catalog_tools_leave_what_plays_alone() -> None:
    program = FakeProgramGateway()
    tools = music_tools(program, FakeCatalogGateway({"7f3a91": "warm-pads"}))
    tools["music_get"]("7f3a91", "/out")
    tools["music_remove"]("7f3a91")
    assert program.calls == []


def test_the_playback_tools_leave_the_catalog_alone() -> None:
    catalog = FakeCatalogGateway()
    tools = music_tools(FakeProgramGateway(), catalog)
    tools["music_create"](_BASE)
    tools["music_stop"]()
    tools["music_next"]()
    assert catalog.calls == []
