"""Tests for CreationOverlay: the creation fields of a list row, read around a scan."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from punt_vox.daemon.programs.creation_overlay import CreationOverlay

from .conftest import make_creations, make_service
from .creation_fakes import (
    GatedProducer,
    ScriptedProducer,
    album_request,
    always_transient,
    faulty_record_request,
)

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.service import ProgramService
    from punt_vox.daemon.programs.types import AlbumListRow


def _album(service: ProgramService) -> Album:
    (album,) = service.catalog_albums()
    return album


def _row_after(before: CreationOverlay, later: CreationOverlay) -> AlbumListRow:
    row = cast("AlbumListRow", {})
    later.apply(row, before)
    return row


async def test_an_idle_album_reads_as_idle(tmp_path: Path) -> None:
    creations = make_creations(ScriptedProducer(lambda _track, _call: None))
    request = album_request(tmp_path)
    service = make_service(tmp_path, creations)
    creations.start(_album(service).locator, request, creations.parts_at_once())
    await creations.join()
    overlay = CreationOverlay(service, _album(service))

    row = _row_after(overlay, overlay)

    assert (row["making"], row["unmade"], row["last_unmade"], row["unrecorded"]) == (
        False,
        0,
        None,
        [],
    )


async def test_tracks_an_outage_left_unmade_are_counted_with_the_last_reason(
    tmp_path: Path,
) -> None:
    creations = make_creations(ScriptedProducer(always_transient(4)))
    request = album_request(tmp_path)
    service = make_service(tmp_path, creations)
    creations.start(_album(service).locator, request, creations.parts_at_once())
    await creations.join()
    overlay = CreationOverlay(service, _album(service))

    row = _row_after(overlay, overlay)

    assert (row["unmade"], row["last_unmade"]) == (1, "429 Too Many Requests")


async def test_a_creation_running_when_the_overlay_was_read_is_making(
    tmp_path: Path,
) -> None:
    producer = GatedProducer()
    creations = make_creations(producer)
    request = album_request(tmp_path)
    service = make_service(tmp_path, creations)
    creations.start(_album(service).locator, request, creations.parts_at_once())
    before = CreationOverlay(service, _album(service))
    producer.release_all()
    await creations.join()
    later = CreationOverlay(service, _album(service))

    assert _row_after(before, later)["making"] is True


async def test_a_creation_that_left_a_track_unmade_between_the_reads_is_making(
    tmp_path: Path,
) -> None:
    creations = make_creations(ScriptedProducer(always_transient(4)))
    request = album_request(tmp_path)
    service = make_service(tmp_path, creations)
    before = CreationOverlay(service, _album(service))
    creations.start(_album(service).locator, request, creations.parts_at_once())
    await creations.join()
    later = CreationOverlay(service, _album(service))

    assert _row_after(before, later)["making"] is True


async def test_a_track_recorded_between_the_reads_is_no_longer_unrecorded(
    tmp_path: Path,
) -> None:
    creations = make_creations(ScriptedProducer(lambda _track, _call: None))
    request = faulty_record_request(tmp_path, 3, times=2)
    service = make_service(tmp_path, creations)
    locator = _album(service).locator
    creations.start(locator, request, creations.parts_at_once())
    await creations.join()
    before = CreationOverlay(service, _album(service))
    creations.start(locator, request, creations.parts_at_once())  # the retry records it
    await creations.join()
    later = CreationOverlay(service, _album(service))

    assert _row_after(before, later)["unrecorded"] == []
