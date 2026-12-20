"""Tests for punt_vox.core.types.export_result -- the role a catalog export plays."""

from __future__ import annotations

from pathlib import Path

from punt_vox.client.album_export import AlbumExport
from punt_vox.core.types.export_result import ExportResult


def _reported(result: ExportResult, album_id: str) -> tuple[dict[str, object], str]:
    """Report ``result`` the way both surfaces do: the payload, then the line."""
    return result.payload(album_id), result.summary()


def test_the_client_export_plays_the_role() -> None:
    payload, summary = _reported(AlbumExport(Path("/out/album")), "a3f1c9")
    assert (payload, summary) == (
        {"album_id": "a3f1c9", "path": "/out/album"},
        "/out/album",
    )


def test_a_skipped_part_reaches_both_reports() -> None:
    payload, summary = _reported(
        AlbumExport(Path("/out/album"), ("002.mp3",)), "a3f1c9"
    )
    assert payload["missing"] == ["002.mp3"]
    assert summary.endswith("skipped (missing on disk): 002.mp3")
