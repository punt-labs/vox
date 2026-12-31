"""Tests for :class:`ClientCatalogGateway` -- the client-backed catalog adapter.

A thin verb-adapter: each catalog-authoring call delegates to the matching
``music_*`` method on a ``VoxClientSync`` and returns what the client parsed.
Tested against a mocked client so no daemon is needed; wire parsing itself
lives on the client (``test_client.py``), mirroring ``test_client_gateway.py``.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from punt_vox.client.album_export import AlbumExport
from punt_vox.client.catalog_gateway import ClientCatalogGateway
from punt_vox.core.types.programs.prompts import PromptSet


def test_new_delegates_to_music_new_and_returns_the_id() -> None:
    """new() forwards the PromptSet and name and returns the client's album id."""
    client = MagicMock()
    client.music_new.return_value = "7f3a91"
    prompts = PromptSet.single("warm pads")

    album_id = ClientCatalogGateway(client).new(prompts, "mix")

    client.music_new.assert_called_once_with(prompts, "mix")
    assert album_id == "7f3a91"


def test_get_delegates_to_music_get_and_returns_the_export() -> None:
    """get() forwards a Path dest and returns the client's export unchanged."""
    client = MagicMock()
    path = Path("/scratch/out/warm-pads-7f3a91")
    export = AlbumExport("7f3a91", path, ("002.mp3",))
    client.music_get.return_value = export

    result = ClientCatalogGateway(client).get("7f3a91", "/scratch/out")

    client.music_get.assert_called_once_with("7f3a91", Path("/scratch/out"))
    assert result is export


def test_remove_delegates_to_music_remove() -> None:
    """remove() forwards the album id to the ``music_remove`` wire op."""
    client = MagicMock()

    ClientCatalogGateway(client).remove("7f3a91")

    client.music_remove.assert_called_once_with("7f3a91")
