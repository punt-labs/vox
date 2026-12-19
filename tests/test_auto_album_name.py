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
from typing import TYPE_CHECKING, Self, cast, final
from unittest.mock import MagicMock

import pytest
from _program_fakes import FakeProgramGateway
from programs.conftest import QuietProducer, make_creations

from punt_vox.cli_music import MusicCli
from punt_vox.output_formatter import OutputFormatter
from punt_vox.server_music_tool import MusicTool
from punt_vox.types_programs.prompts import POOL_SIZE
from punt_vox.vibe_command import MusicPreference
from punt_vox.vibe_trace import VibeTraceLog
from punt_vox.voxd.programs.album_creator import AlbumCreator
from punt_vox.voxd.programs.album_tags import TagQuery
from punt_vox.voxd.programs.catalog import Catalog
from punt_vox.voxd.programs.filesystem_store import FilesystemProgramStore

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.catalog_gateway import CatalogGateway
    from punt_vox.types_programs.control import StartRequest

_STALE_MOOD = "two clean rounds after the wintery holiday"
_BASE = "warm wintery holiday instrumental, sleigh bells and celesta"
_VARIATIONS = [f"holiday variation {i}" for i in range(POOL_SIZE)]
_STAMP = re.compile(r"-\d{8}-\d{4}$")


@final
class _StaleConfig:
    """A ``ConfigStore`` stand-in whose config holds the stale session vibe."""

    __slots__ = ()

    def __new__(cls, _config_dir: object) -> Self:
        return super().__new__(cls)

    def read(self) -> _StaleConfig:
        return self

    @property
    def vibe(self) -> str | None:
        return _STALE_MOOD


def _sent(gateway: FakeProgramGateway) -> StartRequest:
    """Return the one start request a surface sent to the gateway."""
    (call,) = gateway.calls
    assert call.request is not None
    return call.request


def _mcp_request(*, style: str, vibe: str | None) -> StartRequest:
    """Run ``music on`` through the MCP tool, which holds no session vibe."""
    gateway = FakeProgramGateway()
    tool = MusicTool(
        lambda: gateway,
        cast("Callable[[], CatalogGateway]", MagicMock),
        lambda: MusicPreference(VibeTraceLog.default()),
    )
    reply = json.loads(
        tool.dispatch(
            "on", style=style, vibe=vibe, base_prompt=_BASE, variations=_VARIATIONS
        )
    )
    assert "error" not in reply
    return _sent(gateway)


def _cli_request(
    monkeypatch: pytest.MonkeyPatch, *, style: str, vibe: str | None
) -> StartRequest:
    """Run ``vox music on`` with the pool on stdin and a stale config vibe."""
    pool = {"base_prompt": _BASE, "variations": _VARIATIONS}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(pool)))
    # Should the CLI read the session vibe from config, this is the stale mood
    # it finds; once it reads none, the patch has nothing to replace.
    monkeypatch.setattr("punt_vox.cli_music.ConfigStore", _StaleConfig, raising=False)
    gateway = FakeProgramGateway()
    cli = MusicCli(MagicMock(spec=OutputFormatter), lambda: gateway)
    if vibe is None:
        cli.on(style=style)
    else:
        cli.on(style=style, vibe=vibe)
    return _sent(gateway)


async def _minted_name(request: StartRequest, root: Path) -> str:
    """Run *request* through voxd's album creator; return the album's name."""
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
    (album,) = catalog.by_tags(TagQuery())
    name = album.manifest.tags.name
    assert name is not None
    return name


def _stamped(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"{re.escape(prefix)}-\d{{8}}-\d{{4}}")


async def test_mcp_on_names_the_album_from_its_style_not_the_stale_session_vibe(
    tmp_path: Path,
) -> None:
    name = await _minted_name(_mcp_request(style="holiday", vibe=None), tmp_path)

    assert _stamped("holiday").fullmatch(name), name


async def test_cli_on_names_the_album_from_its_style_not_the_stale_config_vibe(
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
