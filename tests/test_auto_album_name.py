"""An auto-named album is named from its own style and mood, on both surfaces.

``music on`` with no title has voxd mint a ``{vibe}-{style}-{stamp}`` name. The
mood in that name must be the album's own -- the one the caller passes with
the prompts -- never the session's stored vibe, which is often an old
narrative from earlier in the session (a holiday album once came out as
``two-clean-rounds-after-the-wintery-holiday-20261219-0038``).

Each test drives a real surface (the ``music`` MCP tool or the ``vox music``
CLI) into a recording gateway, then hands the captured ``StartRequest`` to a
real :class:`AlbumCreator` over a temporary store -- the code voxd runs on
``program_on`` -- and reads the name of the album it minted.
"""

from __future__ import annotations

import io
import json
import re
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest
from _program_fakes import FakeProgramGateway
from programs.conftest import QuietProducer, make_creations

from punt_vox.cli_music import MusicCli
from punt_vox.core.output_formatter import OutputFormatter
from punt_vox.core.types.programs.prompts import POOL_SIZE
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.daemon.programs.album_creator import AlbumCreator
from punt_vox.daemon.programs.album_tags import TagQuery
from punt_vox.daemon.programs.catalog import Catalog
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.mcp.music_args import MusicArgs
from punt_vox.mcp.music_tool import MusicTool
from punt_vox.mcp.vibe_command import MusicPreference

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.core.catalog_gateway import CatalogGateway
    from punt_vox.core.types.programs.control import StartRequest
    from punt_vox.daemon.programs.album_tags import AlbumTags

_BASE = "warm wintery holiday instrumental, sleigh bells and celesta"
_VARIATIONS = [f"holiday variation {i}" for i in range(POOL_SIZE)]
_STAMP = re.compile(r"-\d{8}-\d{4}$")


def _sent(gateway: FakeProgramGateway) -> StartRequest:
    """Return the one start request a surface sent to the gateway."""
    (call,) = gateway.calls
    assert call.request is not None
    return call.request


def _mcp_on(
    *, style: str, vibe: str | None, title: str | None = None
) -> tuple[StartRequest, str]:
    """Run ``music on`` through the MCP tool; return the request and its note."""
    gateway = FakeProgramGateway()
    tool = MusicTool(
        lambda: gateway,
        cast("Callable[[], CatalogGateway]", MagicMock),
        lambda: MusicPreference(VibeTraceLog.default()),
    )
    reply = json.loads(
        tool.dispatch(
            MusicArgs(
                "on",
                style=style,
                vibe=vibe,
                title=title,
                base_prompt=_BASE,
                variations=_VARIATIONS,
            )
        )
    )
    assert "error" not in reply
    return _sent(gateway), reply.get("note", "")


def _mcp_request(*, style: str, vibe: str | None) -> StartRequest:
    """Run ``music on`` through the MCP tool, which holds no session vibe."""
    return _mcp_on(style=style, vibe=vibe)[0]


def _cli_on(
    monkeypatch: pytest.MonkeyPatch,
    *,
    style: str,
    vibe: str | None,
    title: str | None = None,
) -> tuple[StartRequest, str]:
    """Run ``vox music on`` with the pool on stdin; return the request and note."""
    pool = {"base_prompt": _BASE, "variations": _VARIATIONS}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(pool)))
    gateway = FakeProgramGateway()
    formatter = MagicMock(spec=OutputFormatter)
    MusicCli(formatter, lambda: gateway).on(style=style, vibe=vibe, title=title)
    payload, _text = formatter.emit.call_args.args
    assert isinstance(payload, dict)
    note = cast("dict[str, object]", payload).get("note", "")
    assert isinstance(note, str)
    return _sent(gateway), note


def _cli_request(
    monkeypatch: pytest.MonkeyPatch, *, style: str, vibe: str | None
) -> StartRequest:
    """Run ``vox music on`` with the pool on stdin, which reads no config vibe."""
    return _cli_on(monkeypatch, style=style, vibe=vibe)[0]


async def _minted_name(request: StartRequest, root: Path) -> str:
    """Run *request* through voxd's album creator; return the album's name."""
    name = (await _minted_tags(request, root)).name
    assert name is not None
    return name


async def _minted_tags(request: StartRequest, root: Path) -> AlbumTags:
    """Run *request* through voxd's album creator; return the album's tags."""
    (tags,) = _create(request, root)
    return tags


def _create(request: StartRequest, root: Path) -> list[AlbumTags]:
    """Run *request* through voxd's album creator; return every album's tags."""
    store = FilesystemProgramStore(root)
    catalog = Catalog(store.scan())
    creations = make_creations(QuietProducer())
    AlbumCreator(catalog, store, creations).create(
        style=request.style,
        vibe=request.vibe,
        name=request.name,
        prompts=request.prompts,
    )
    creations.shutdown()
    return [album.manifest.tags for album in catalog.by_tags(TagQuery())]


_NO_TEXT_VIBE = "!!! ... ???"


async def test_a_vibe_with_no_usable_text_tags_the_album_by_its_style(
    tmp_path: Path,
) -> None:
    """A vibe voxd reduces to nothing is no vibe: the style is the vibe tag."""
    request = _mcp_request(style="holiday", vibe=_NO_TEXT_VIBE)

    tags = await _minted_tags(request, tmp_path)

    assert tags.vibe == "holiday"
    assert tags.name is not None
    assert _stamped("holiday").fullmatch(tags.name), tags.name


async def test_a_direct_style_with_no_usable_text_still_stores_a_vibe_tag(
    tmp_path: Path,
) -> None:
    """voxd never stores an empty vibe, even for a caller no request guarded.

    Both surfaces refuse such a style; a direct caller of the creator gets the
    default style, which then stands in for the mood tag and leads the name.
    """
    store = FilesystemProgramStore(tmp_path)
    catalog = Catalog(store.scan())
    creations = make_creations(QuietProducer())
    prompts = _mcp_request(style="holiday", vibe=None).prompts

    AlbumCreator(catalog, store, creations).create(
        style="!!!", vibe=None, name=None, prompts=prompts
    )
    creations.shutdown()

    (album,) = catalog.by_tags(TagQuery())
    tags = album.manifest.tags
    assert (tags.style, tags.vibe) == ("ambient", "ambient")
    assert tags.name is not None
    assert _stamped("ambient").fullmatch(tags.name), tags.name


def _stamped(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"{re.escape(prefix)}-\d{{8}}-\d{{4}}")


async def test_mcp_on_without_a_vibe_names_the_album_from_its_style(
    tmp_path: Path,
) -> None:
    name = await _minted_name(_mcp_request(style="holiday", vibe=None), tmp_path)

    assert _stamped("holiday").fullmatch(name), name


async def test_cli_on_without_a_vibe_names_the_album_from_its_style(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    request = _cli_request(monkeypatch, style="holiday", vibe=None)

    name = await _minted_name(request, tmp_path)

    assert _stamped("holiday").fullmatch(name), name


async def test_mcp_on_names_the_album_from_the_mood_passed_with_it(
    tmp_path: Path,
) -> None:
    name = await _minted_name(_mcp_request(style="holiday", vibe="wintery"), tmp_path)

    assert _stamped("wintery-holiday").fullmatch(name), name


async def test_cli_on_names_the_album_from_the_mood_passed_with_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    request = _cli_request(monkeypatch, style="holiday", vibe="wintery")

    name = await _minted_name(request, tmp_path)

    assert _stamped("wintery-holiday").fullmatch(name), name


@pytest.mark.parametrize("vibe", [None, "wintery"])
async def test_mcp_and_cli_name_the_same_input_the_same_way(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, vibe: str | None
) -> None:
    mcp_request = _mcp_request(style="holiday", vibe=vibe)
    cli_request = _cli_request(monkeypatch, style="holiday", vibe=vibe)

    assert mcp_request == cli_request
    mcp = await _minted_name(mcp_request, tmp_path / "mcp")
    cli = await _minted_name(cli_request, tmp_path / "cli")
    assert _STAMP.sub("", mcp) == _STAMP.sub("", cli)


_TITLE = "Midnight Drive"


def _on(
    surface: str,
    monkeypatch: pytest.MonkeyPatch,
    *,
    vibe: str | None,
    title: str | None,
) -> tuple[StartRequest, str]:
    """Run ``music on --style holiday`` through *surface*; return request and note."""
    if surface == "mcp":
        return _mcp_on(style="holiday", vibe=vibe, title=title)
    return _cli_on(monkeypatch, style="holiday", vibe=vibe, title=title)


@pytest.mark.parametrize("surface", ["mcp", "cli"])
async def test_a_titled_resume_note_claims_no_tags_the_stored_album_lacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, surface: str
) -> None:
    """A title resumes its album, which keeps the mood it was made with."""
    seed, _ = _mcp_on(style="holiday", vibe="wintery", title=_TITLE)
    _create(seed, tmp_path)

    request, note = _on(surface, monkeypatch, vibe=None, title=_TITLE)
    (tags,) = _create(request, tmp_path)

    assert tags.vibe == "wintery"  # resumed, not re-tagged by style
    assert "album tagged by style" not in note, note
    assert "keeps its own tags" in note, note


@pytest.mark.parametrize("surface", ["mcp", "cli"])
async def test_an_untitled_resume_note_claims_no_name_the_stored_album_lacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, surface: str
) -> None:
    """Untitled, a tag-and-prompt match resumes even a titled album."""
    seed, _ = _mcp_on(style="holiday", vibe=None, title=_TITLE)
    _create(seed, tmp_path)

    request, note = _on(surface, monkeypatch, vibe=None, title=None)
    (tags,) = _create(request, tmp_path)

    assert tags.name == _TITLE  # resumed under its title, not named by style
    assert "album tagged and named by style only" not in note, note
    assert "a new album is named by style only" in note, note
