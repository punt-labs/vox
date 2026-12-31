"""Tests for :class:`ClientCatalogGateway` -- the client-backed catalog adapter.

A thin verb-adapter: each catalog call delegates to the matching
``music_*`` method on a ``VoxClientSync`` and returns what the client parsed.
Tested against a mocked client so no daemon is needed; wire parsing itself
lives on the client (``test_client.py``), mirroring ``test_client_gateway.py``.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from punt_vox.client.album_export import AlbumExport
from punt_vox.client.catalog_gateway import ClientCatalogGateway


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
