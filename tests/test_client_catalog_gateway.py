"""Tests for :class:`ClientCatalogGateway` -- the client-backed catalog adapter.

A thin verb-adapter: each catalog call delegates to the matching
``music_*`` method on a ``VoxClientSync`` and returns what the client parsed.
Tested against a mocked client so no daemon is needed; wire parsing itself
lives on the client (``test_client.py``), mirroring ``test_client_gateway.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from typer.testing import CliRunner

from punt_vox.cli import music_catalog
from punt_vox.cli.io import OutputFlags
from punt_vox.cli.music import ProgramCli
from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.client.album_export import AlbumExport
from punt_vox.client.catalog_gateway import ClientCatalogGateway
from punt_vox.mcp.music_catalog import CatalogVerbs

if TYPE_CHECKING:
    import pytest

_NO_HOME = "~nosuchuser/dir"


def test_get_delegates_to_music_get_and_returns_the_export() -> None:
    """get() forwards a Path dest and returns the client's export unchanged."""
    client = MagicMock()
    path = Path("/scratch/out/warm-pads-7f3a91")
    export = AlbumExport("7f3a91", path, ("002.mp3",))
    client.music_get.return_value = export

    result = ClientCatalogGateway(client).get("7f3a91", "/scratch/out")

    client.music_get.assert_called_once_with("7f3a91", Path("/scratch/out"))
    assert result is export


def test_get_expands_the_home_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    """A shell leaves ``~`` alone in quotes, and a tool call has no shell."""
    monkeypatch.setenv("HOME", "/home/listener")
    client = MagicMock()

    ClientCatalogGateway(client).get("7f3a91", "~/Music")

    client.music_get.assert_called_once_with("7f3a91", Path("/home/listener/Music"))


def test_the_tool_names_a_home_directory_that_is_not_there() -> None:
    catalog = ClientCatalogGateway(MagicMock())

    reply = json.loads(CatalogVerbs(lambda: catalog).get("7f3a91", _NO_HOME))

    assert reply == {"error": f"there is no home directory for {_NO_HOME!r}"}


def test_the_cli_names_a_home_directory_that_is_not_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music_catalog, "VoxClientSync", MagicMock())
    formatter = OutputFormatter()
    app = ProgramCli.build_app(formatter, OutputFlags(formatter))

    result = CliRunner().invoke(app, ["get", "7f3a91", _NO_HOME])

    assert (result.exit_code, type(result.exception)) == (1, SystemExit)
    assert f"there is no home directory for {_NO_HOME!r}" in result.output


def test_remove_delegates_to_music_remove() -> None:
    """remove() forwards the program to the client's ``music_remove``."""
    client = MagicMock()

    ClientCatalogGateway(client).remove("7f3a91")

    client.music_remove.assert_called_once_with("7f3a91")
