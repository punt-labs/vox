"""Tests for the tools on saved albums (punt_vox.mcp.music_catalog.CatalogVerbs).

The verbs run over an in-memory catalog -- no daemon, no filesystem -- so the
replies, the fault envelope and the per-call gateway lookup are asserted
without a wire.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, final

from _program_fakes import FakeCatalogGateway

from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.mcp.music_catalog import CatalogVerbs

if TYPE_CHECKING:
    from punt_vox.client.album_export import AlbumExport
    from punt_vox.core.catalog_gateway import CatalogGateway


@final
class _BrokenCatalog:
    """A :class:`CatalogGateway` whose every call fails the transport."""

    __slots__ = ()

    def get(self, program: str, directory: str) -> AlbumExport:
        raise VoxdConnectionError("voxd is not running")

    def remove(self, program: str) -> None:
        raise VoxdConnectionError("voxd is not running")


def _verbs(catalog: CatalogGateway) -> CatalogVerbs:
    return CatalogVerbs(lambda: catalog)


class TestGet:
    """``music_get`` -- copy a saved album into a directory."""

    def test_returns_the_written_locator(self) -> None:
        catalog = FakeCatalogGateway({"abc": "album-abc"})
        result = _verbs(catalog).get("abc", "/out")
        assert json.loads(result) == {"album_id": "abc", "path": "/out/album-abc"}

    def test_names_the_parts_it_skipped(self) -> None:
        catalog = FakeCatalogGateway({"abc": "album-abc"}, missing=("002.mp3",))
        result = _verbs(catalog).get("abc", "/out")
        assert json.loads(result)["missing"] == ["002.mp3"]

    def test_unknown_album_becomes_the_error_envelope(self) -> None:
        result = _verbs(FakeCatalogGateway()).get("nope", "/out")
        assert json.loads(result) == {"error": "no album named 'nope'"}

    def test_daemon_fault_becomes_the_error_envelope(self) -> None:
        result = _verbs(_BrokenCatalog()).get("abc", "/out")
        assert json.loads(result) == {"error": "voxd is not running"}


class TestRemove:
    """``music_remove`` -- delete a saved album."""

    def test_removes_it_and_says_which(self) -> None:
        catalog = FakeCatalogGateway({"abc": "album-abc"})
        result = _verbs(catalog).remove("abc")
        assert json.loads(result) == {"removed": "abc"}
        assert catalog.calls == [("remove", "abc")]

    def test_daemon_fault_becomes_the_error_envelope(self) -> None:
        result = _verbs(_BrokenCatalog()).remove("abc")
        assert json.loads(result) == {"error": "voxd is not running"}


class TestGatewayLifetime:
    """The gateway is resolved per call, never pinned at construction."""

    def test_each_verb_call_asks_the_factory_again(self) -> None:
        served: list[FakeCatalogGateway] = []

        def factory() -> CatalogGateway:
            served.append(catalog := FakeCatalogGateway({"abc": "album-abc"}))
            return catalog

        verbs = CatalogVerbs(factory)
        verbs.remove("abc")
        verbs.remove("abc")
        assert len(served) == 2
