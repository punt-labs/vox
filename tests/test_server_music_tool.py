"""Tests for the single ``music`` MCP tool (punt_vox.mcp.music_tool.MusicTool).

MusicTool is a humble object: each subcommand is driven directly with an
in-memory ``FakeProgramGateway`` (playback) and an in-memory catalog fake --
no daemon, no socket -- so per-subcommand dispatch, the unknown-subcommand and
malformed-prompt errors, the required-argument guards, and the catalog-vs-
program isolation are asserted without a wire. MusicArgs canonicalisation is
asserted directly.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Self, cast, final, get_args

import pytest
from _program_fakes import FakeProgramGateway

from punt_vox.client.album_export import AlbumExport
from punt_vox.core.types.programs import ProgramName, ProgramStatus
from punt_vox.core.types.programs.control import ProgramSummary, StartRequest
from punt_vox.core.types.programs.prompts import POOL_SIZE, PromptSet
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.music_args import MusicArgs, MusicSubcommand
from punt_vox.mcp.music_tool import MusicTool
from punt_vox.mcp.vibe_command import MusicPreference

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.catalog_gateway import CatalogGateway


@final
class _FakeCatalog:
    """A filesystem-free :class:`CatalogGateway`: records calls, serves albums."""

    __slots__ = ("_albums", "calls")
    _albums: dict[str, str]
    calls: list[tuple[str, object]]

    def __new__(cls, albums: dict[str, str] | None = None) -> Self:
        self = super().__new__(cls)
        self._albums = dict(albums) if albums is not None else {}
        self.calls = []
        return self

    def new(self, prompts: PromptSet, name: str | None) -> str:
        self.calls.append(("new", prompts))
        album_id = name or f"{len(self._albums):06x}"
        self._albums[album_id] = f"album-{album_id}"
        return album_id

    def get(self, album_id: str, dest_dir: str) -> AlbumExport:
        self.calls.append(("get", (album_id, dest_dir)))
        if album_id not in self._albums:
            raise ValueError(f"no album named '{album_id}'")
        return AlbumExport(album_id, Path(dest_dir) / self._albums[album_id])

    def remove(self, album_id: str) -> None:
        self.calls.append(("remove", album_id))
        if album_id not in self._albums:
            raise ValueError(f"no album named '{album_id}'")


def _tool(
    program: FakeProgramGateway | None = None,
    catalog: _FakeCatalog | None = None,
    pref: MusicPreference | None = None,
) -> MusicTool:
    prog = program if program is not None else FakeProgramGateway()
    cat = catalog if catalog is not None else _FakeCatalog()
    return MusicTool(
        lambda: prog,
        cast("Callable[[], CatalogGateway]", lambda: cat),
        (lambda: pref) if pref is not None else _fresh_pref,
    )


def _pool() -> list[str]:
    return [f"variation {i}" for i in range(POOL_SIZE)]


def _rotating_status() -> ProgramStatus:
    """A replay in progress -- the simplest non-idle status a client can read."""
    return ProgramStatus.radio(ProgramName("ambient_techno"), NowPlaying(index=1, of=3))


# ---------------------------------------------------------------------------
# dispatch -- each subcommand reaches the right op
# ---------------------------------------------------------------------------


def test_dispatch_doc_offers_no_fallback_prompt() -> None:
    """The agent-facing doc says prompts are always written, never defaulted."""
    doc = " ".join(MusicArgs.TOOL_DESCRIPTION.split())
    assert "instrumental, loopable" not in doc
    assert "fall back" not in doc
    assert "music-create" in doc
    assert "vary within the genre" in doc
    assert "never name an artist, band, composer or copyrighted work" in doc
    assert "``bad_prompt``" in doc


def test_on_routes_to_program_start() -> None:
    program = FakeProgramGateway()
    result = json.loads(
        _tool(program=program).dispatch(MusicArgs("on", style="techno"))
    )

    assert result["applied"] is True
    assert program.verbs() == ["start"]
    request = program.calls[0].request
    assert request is not None and request.style == "techno"


def test_on_forwards_the_authored_pool() -> None:
    program = FakeProgramGateway()
    _tool(program=program).dispatch(
        MusicArgs("on", base_prompt="deep techno", variations=_pool())
    )

    request = program.calls[0].request
    assert request is not None and request.prompts is not None
    assert request.prompts.base == "deep techno"
    assert request.prompts.variations == tuple(_pool())


def test_on_without_prompts_sends_none_for_the_daemon_to_refuse() -> None:
    program = FakeProgramGateway()
    _tool(program=program).dispatch(MusicArgs("on", style="techno"))

    request = program.calls[0].request
    assert request is not None and request.prompts is None


def test_on_carries_the_vibe_passed_with_it() -> None:
    program = FakeProgramGateway()
    _tool(program=program).dispatch(MusicArgs("on", vibe="  focused  "))

    request = program.calls[0].request
    assert request is not None and request.vibe == "focused"


def test_on_without_a_vibe_sends_no_vibe() -> None:
    """With no mood passed, the album is tagged and named from its style."""
    program = FakeProgramGateway()
    _tool(program=program).dispatch(MusicArgs("on"))

    request = program.calls[0].request
    assert request is not None and request.vibe is None


def test_on_without_a_vibe_notes_it_in_the_reply() -> None:
    """A mood-less album is not silent: the reply says how it is tagged."""
    for vibe in (None, "   "):
        reply = json.loads(_tool().dispatch(MusicArgs("on", style="techno", vibe=vibe)))
        assert reply["note"] == StartRequest.NO_VIBE_NOTE


def test_on_refuses_the_hint_placeholder_as_a_vibe() -> None:
    """A placeholder copied literally from the hint fails visibly."""
    program = FakeProgramGateway()
    reply = json.loads(
        _tool(program=program).dispatch(
            MusicArgs("on", style="techno", vibe="<the new mood in one or two words>")
        )
    )
    assert "placeholder" in reply["error"]
    assert program.calls == []


@pytest.mark.parametrize("vibe", [None, "wintery"])
def test_on_refuses_a_style_with_no_usable_text(vibe: str | None) -> None:
    """A punctuation-only style cannot tag or name an album: it fails visibly."""
    program = FakeProgramGateway()
    reply = json.loads(
        _tool(program=program).dispatch(MusicArgs("on", style="!!!", vibe=vibe))
    )
    assert "style '!!!' has no usable text" in reply["error"]
    assert program.calls == []


@pytest.mark.parametrize(
    "vibe",
    [
        "the new mood in one or two words",
        "<The New Mood In One Or Two Words>",
        "THE NEW MOOD IN ONE OR TWO WORDS",
    ],
)
def test_on_refuses_a_bracketless_or_recased_placeholder_as_a_vibe(vibe: str) -> None:
    """The placeholder is refused however its brackets and case were copied."""
    program = FakeProgramGateway()
    reply = json.loads(
        _tool(program=program).dispatch(MusicArgs("on", style="techno", vibe=vibe))
    )
    assert "placeholder" in reply["error"]
    assert program.calls == []


def test_on_with_a_vibe_voxd_reduces_to_nothing_notes_it() -> None:
    """A punctuation-only vibe has no usable text, so it is no vibe at all."""
    reply = json.loads(
        _tool().dispatch(MusicArgs("on", style="techno", vibe="!!! ... ???"))
    )
    assert reply["note"] == StartRequest.NO_VIBE_NOTE


def test_on_with_a_title_and_no_vibe_notes_the_title_names_it() -> None:
    """A title names the album, so the note must not claim the style does."""
    reply = json.loads(
        _tool().dispatch(MusicArgs("on", style="techno", title="Midnight Drive"))
    )
    assert reply["note"] == StartRequest.NO_VIBE_TITLED_NOTE


def test_on_with_a_vibe_carries_no_note() -> None:
    reply = json.loads(
        _tool().dispatch(MusicArgs("on", style="techno", vibe="wintery"))
    )
    assert "note" not in reply


def test_on_title_becomes_the_request_name() -> None:
    program = FakeProgramGateway()
    _tool(program=program).dispatch(MusicArgs("on", title="  Midnight Drive  "))

    request = program.calls[0].request
    assert request is not None and request.name == "Midnight Drive"


def test_on_absent_title_sends_no_name() -> None:
    # No authored title -> the daemon mints the timestamp fallback name.
    program = FakeProgramGateway()
    _tool(program=program).dispatch(MusicArgs("on", style="techno"))

    request = program.calls[0].request
    assert request is not None and request.name is None


def test_on_malformed_prompt_shape_is_a_clean_error() -> None:
    result = json.loads(
        _tool().dispatch(MusicArgs("on", base_prompt="x", variations=["only one"]))
    )
    assert "error" in result


def test_stop_routes_to_program_stop() -> None:
    program = FakeProgramGateway()
    result = json.loads(_tool(program=program).dispatch(MusicArgs("stop")))

    assert result["applied"] is True
    assert program.verbs() == ["stop"]


def test_play_routes_to_program_select() -> None:
    program = FakeProgramGateway()
    result = json.loads(
        _tool(program=program).dispatch(MusicArgs("play", style="trance", vibe="calm"))
    )

    assert result["applied"] is True
    assert program.calls[0].verb == "select"
    assert program.calls[0].selection is not None
    assert program.calls[0].selection.style == "trance"


def test_play_no_argument_replays_the_last_played() -> None:
    """A bare `mic:music play` sends the empty request the daemon replays."""
    program = FakeProgramGateway()
    result = json.loads(_tool(program=program).dispatch(MusicArgs("play")))

    assert result["applied"] is True
    assert program.calls[0].verb == "select"
    assert program.calls[0].selection is not None
    assert program.calls[0].selection.is_empty


def test_play_no_argument_without_history_errors_and_lists() -> None:
    """A bare play with no history returns the message AND the saved-album list."""
    program = FakeProgramGateway(
        catalog=(
            ProgramSummary(
                id="a3f1c9", style="trance", vibe="calm", format="music", ready=3
            ),
        ),
        select_error="no album played yet; specify an album by id, name, or style/vibe",
    )
    result = json.loads(_tool(program=program).dispatch(MusicArgs("play")))

    assert "no album played yet" in result["error"]
    assert "a3f1c9" in result["error"]  # the saved-album list is included
    assert program.verbs() == ["select", "catalog"]  # never a play of album #1


def test_play_named_style_never_reads_the_catalog() -> None:
    """A style named with no id needs no lookup: the catalog is not fetched."""
    program = FakeProgramGateway(catalog_error="catalog down")
    pref = MusicPreference(VibeTraceLog.default(), "techno")

    result = json.loads(
        _tool(program=program, pref=pref).dispatch(MusicArgs("play", style="klezmer"))
    )

    assert result["applied"] is True
    assert program.verbs() == ["select"]
    assert pref.style == "klezmer"


def test_play_lookup_failure_clears_the_stored_style() -> None:
    """A failed genre lookup on an id replay leaves no style to name: cleared.

    A different album may now be playing, so keeping the old genre would let the
    next vibe change re-pool to the wrong one; an unknown style means no hint.
    """
    program = FakeProgramGateway(catalog_error="catalog down")
    pref = MusicPreference(VibeTraceLog.default(), "techno")

    result = json.loads(
        _tool(program=program, pref=pref).dispatch(MusicArgs("play", album_id="a3f1c9"))
    )

    assert result["applied"] is True
    assert program.verbs() == ["select", "catalog"]
    assert pref.style is None


def test_play_lookup_failure_reply_carries_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The caller learns the genre is unknown; vox.log records the fault."""
    program = FakeProgramGateway(catalog_error="catalog down")

    result = json.loads(
        _tool(program=program).dispatch(MusicArgs("play", album_id="a3f1c9"))
    )

    assert result["applied"] is True
    assert result["warning"] == "genre lookup failed; vibe hint suppressed"
    assert "genre lookup failed" in caplog.text
    assert "catalog down" in caplog.text


def test_play_with_a_resolved_genre_carries_no_warning() -> None:
    result = json.loads(_tool().dispatch(MusicArgs("play", style="klezmer")))

    assert "warning" not in result


def test_play_spanning_several_genres_clears_the_stored_style() -> None:
    """A replay whose matches span two genres has no single style: cleared."""
    program = FakeProgramGateway(
        catalog=(
            ProgramSummary(
                id="a1", style="trance", vibe="calm", format="music", ready=3
            ),
            ProgramSummary(
                id="a2", style="techno", vibe="calm", format="music", ready=3
            ),
        )
    )
    pref = MusicPreference(VibeTraceLog.default(), "techno")

    result = json.loads(
        _tool(program=program, pref=pref).dispatch(MusicArgs("play", vibe="calm"))
    )

    assert result["applied"] is True
    assert pref.style is None


def test_next_routes_to_program_advance() -> None:
    program = FakeProgramGateway()
    result = json.loads(_tool(program=program).dispatch(MusicArgs("next")))

    assert result["applied"] is True
    assert program.verbs() == ["advance"]


def test_list_routes_to_program_catalog() -> None:
    catalog = (
        ProgramSummary(
            id="a3f1c9", style="trance", vibe="calm", format="music", ready=5
        ),
    )
    program = FakeProgramGateway(catalog=catalog)
    result = json.loads(_tool(program=program).dispatch(MusicArgs("list")))

    assert [p["id"] for p in result["programs"]] == ["a3f1c9"]
    assert "a3f1c9" in result["message"]


def test_list_reports_an_album_being_made_and_its_unmade_tracks() -> None:
    catalog = (
        ProgramSummary(
            id="a3f1c9",
            style="trance",
            vibe="calm",
            format="music",
            ready=5,
            total=5,
            making=True,
            unmade=2,
            last_unmade="429 Too Many Requests",
        ),
    )
    result = json.loads(
        _tool(program=FakeProgramGateway(catalog=catalog)).dispatch(MusicArgs("list"))
    )
    (album,) = result["programs"]
    assert (album["making"], album["unmade"], album["last_unmade"]) == (
        True,
        2,
        "429 Too Many Requests",
    )


def test_status_routes_to_program_status() -> None:
    program = FakeProgramGateway()
    result = json.loads(_tool(program=program).dispatch(MusicArgs("status")))

    assert program.verbs() == ["status"]
    assert result["music_mode"] == "off"
    assert result["program"] == ProgramStatus.idle().to_dict()
    assert result["message"].splitlines()[0] == "♪ Nothing playing."


def test_status_reports_the_daemons_authoritative_state() -> None:
    """The reported fields are the ones the daemon handed back, not a cache."""
    program = FakeProgramGateway(status=_rotating_status())
    result = json.loads(_tool(program=program).dispatch(MusicArgs("status")))

    assert result["music_mode"] == "on"
    assert result["program"]["mode"] == "playing"
    assert "ambient_techno" in result["message"]


def test_status_is_a_query_and_never_disturbs_playback() -> None:
    program = FakeProgramGateway(status=_rotating_status())
    _tool(program=program).dispatch(MusicArgs("status"))

    assert program.verbs() == ["status"]  # no start/stop/select/advance


def test_status_reports_an_unreachable_daemon_as_an_error() -> None:
    """A daemon fault reaches the caller through the payload, never only a log."""
    program = FakeProgramGateway(status_error="voxd unreachable")
    result = json.loads(_tool(program=program).dispatch(MusicArgs("status")))

    assert result["error"] == "voxd unreachable"


# ---------------------------------------------------------------------------
# catalog verbs -- new/get/remove reach the catalog gateway
# ---------------------------------------------------------------------------


def test_new_builds_promptset_single_and_reaches_the_catalog() -> None:
    catalog = _FakeCatalog()
    result = json.loads(
        _tool(catalog=catalog).dispatch(MusicArgs("new", base_prompt="warm pads"))
    )

    assert set(result) == {"album_id"}
    verb, prompts = catalog.calls[0]
    assert verb == "new"
    assert isinstance(prompts, PromptSet)
    assert prompts.base == "warm pads"
    assert prompts.variations == ()  # a single track has no variations


def test_new_canonicalises_a_blank_title_to_none() -> None:
    """A blank/whitespace title is canonicalised to None, so the daemon
    content-addresses the album rather than binding a whitespace handle."""
    result = json.loads(
        _tool().dispatch(MusicArgs("new", base_prompt="warm pads", title="   "))
    )
    # The _FakeCatalog content-addresses to "000000" when the name is None;
    # an uncanonicalised "   " would bind that whitespace handle instead.
    assert result["album_id"] == "000000"


def test_new_titles_the_album() -> None:
    """The authored title reaches the catalog as the new album's curated name."""
    catalog = _FakeCatalog()
    result = json.loads(
        _tool(catalog=catalog).dispatch(
            MusicArgs("new", base_prompt="warm pads", title="  Warm Pads  ")
        )
    )
    # The _FakeCatalog keys the album on the name it was handed (trimmed title).
    assert result["album_id"] == "Warm Pads"


def test_new_without_base_prompt_is_an_error() -> None:
    catalog = _FakeCatalog()
    result = json.loads(_tool(catalog=catalog).dispatch(MusicArgs("new")))

    assert "error" in result
    assert catalog.calls == []


def test_get_exports_to_dest_and_returns_the_locator() -> None:
    catalog = _FakeCatalog({"7f3a91": "warm-pads-7f3a91"})
    result = json.loads(
        _tool(catalog=catalog).dispatch(
            MusicArgs("get", album_id="7f3a91", dest="/out")
        )
    )

    assert result == {"album_id": "7f3a91", "path": "/out/warm-pads-7f3a91"}


def test_get_requires_album_id_and_dest() -> None:
    catalog = _FakeCatalog()
    result = json.loads(
        _tool(catalog=catalog).dispatch(MusicArgs("get", album_id="7f3a91"))
    )

    assert "error" in result
    assert catalog.calls == []


def test_remove_deletes_via_the_catalog() -> None:
    catalog = _FakeCatalog({"7f3a91": "warm-pads-7f3a91"})
    result = json.loads(
        _tool(catalog=catalog).dispatch(MusicArgs("remove", album_id="7f3a91"))
    )

    assert result == {"removed": "7f3a91"}
    assert ("remove", "7f3a91") in catalog.calls


def test_remove_without_album_id_is_an_error() -> None:
    result = json.loads(_tool().dispatch(MusicArgs("remove")))
    assert "error" in result


# ---------------------------------------------------------------------------
# Isolation -- playback verbs never touch the catalog, and vice versa
# ---------------------------------------------------------------------------


def test_catalog_verbs_leave_the_active_program_untouched() -> None:
    program = FakeProgramGateway()
    catalog = _FakeCatalog({"7f3a91": "warm-pads-7f3a91"})
    tool = _tool(program=program, catalog=catalog)

    tool.dispatch(MusicArgs("new", base_prompt="warm pads"))
    tool.dispatch(MusicArgs("get", album_id="7f3a91", dest="/out"))
    tool.dispatch(MusicArgs("remove", album_id="7f3a91"))

    assert program.calls == []  # no start/stop/select/advance/catalog


def test_playback_verbs_never_touch_the_catalog_gateway() -> None:
    catalog = _FakeCatalog()
    tool = _tool(catalog=catalog)

    tool.dispatch(MusicArgs("on"))
    tool.dispatch(MusicArgs("stop"))
    tool.dispatch(MusicArgs("next"))

    assert catalog.calls == []


# ---------------------------------------------------------------------------
# unknown subcommand + dispatch-level canonicalisation
# (MusicArgs's own canonicalisation is unit-tested in test_music_args.py)
# ---------------------------------------------------------------------------


def test_unknown_subcommand_returns_an_error() -> None:
    result = json.loads(
        _tool().dispatch(MusicArgs(cast("MusicSubcommand", "sideways")))
    )
    assert "error" in result


@pytest.mark.parametrize("subcommand", get_args(MusicSubcommand))
def test_every_advertised_subcommand_is_dispatchable(subcommand: str) -> None:
    """A verb in the Literal but not the handler table is documented yet unreachable.

    FastMCP builds the tool schema from :data:`MusicSubcommand` and validates the
    argument against it before dispatch, so the two sides must stay in step: a
    verb missing from either is a call that can never succeed.
    """
    result = json.loads(
        _tool().dispatch(MusicArgs(cast("MusicSubcommand", subcommand)))
    )

    assert result.get("error") != f"unknown music subcommand: {subcommand!r}"


def test_blank_style_on_reaches_the_daemon_as_none() -> None:
    program = FakeProgramGateway()
    _tool(program=program).dispatch(MusicArgs("on", style="   "))

    request = program.calls[0].request
    assert request is not None and request.style is None


def _fresh_pref() -> MusicPreference:
    """Return a new preference over the hermetic vibe trace, as each call reads one."""
    return MusicPreference(VibeTraceLog.default())
