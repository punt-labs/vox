"""Exercise the shared catalog worker's cancellation and cleanup."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from punt_vox.daemon.programs.album_list_reader import AlbumListReader
from punt_vox.daemon.programs.catalog import Album

from .conftest import make_creations, make_service, seed_album
from .creation_fakes import (
    GatedProducer,
    ScriptedProducer,
    album_request,
    always_transient,
    faulty_record_request,
    unavailable,
)

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.album_manifest import AlbumManifest
    from punt_vox.daemon.programs.types import AlbumListRow


@pytest.mark.parametrize("worker_fails", [False, True])
async def test_cancelled_list_keeps_slot_until_worker_stops_reading(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    worker_fails: bool,
) -> None:
    root = tmp_path / "programs"
    seed_album(root, 1, album_id="a3f1c9")
    seed_album(root, 1, album_id="7b2e04")
    service = make_service(root)
    reader = AlbumListReader()
    loop = asyncio.get_running_loop()
    read_started = asyncio.Event()
    second_started = asyncio.Event()
    resume_read = threading.Event()
    original_read = Album.read
    submit = Mock(wraps=loop.run_in_executor)
    reads: list[AlbumId] = []

    def read(album: Album) -> AlbumManifest:
        reads.append(album.id)
        loop.call_soon_threadsafe(read_started.set)
        assert resume_read.wait(timeout=5), "listing was not cancelled"
        if worker_fails and len(reads) == 1:
            raise RuntimeError("worker read failed")
        return original_read(album)

    async def second_list() -> list[AlbumListRow]:
        second_started.set()
        return await reader.read(service)

    monkeypatch.setattr(loop, "run_in_executor", submit)
    monkeypatch.setattr(Album, "read", read)
    async with asyncio.TaskGroup() as tasks:
        listing = tasks.create_task(reader.read(service))
        try:
            await asyncio.wait_for(read_started.wait(), timeout=5)
            second = tasks.create_task(second_list())
            await asyncio.wait_for(second_started.wait(), timeout=5)
            submit.assert_called_once()
            listing.cancel()
            with pytest.raises(asyncio.CancelledError):
                await listing
            submit.assert_called_once()
        finally:
            resume_read.set()
        rows = await asyncio.wait_for(second, timeout=5)

    expected = [album.id for album in service.catalog_albums()]
    assert reads == [expected[0], *expected]
    assert [row["id"] for row in rows] == [album_id.value for album_id in expected]
    assert ("Abandoned catalog read failed" in caplog.messages) == worker_fails


async def test_failed_worker_releases_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "programs"
    seed_album(root, 1)
    service = make_service(root)
    reader = AlbumListReader()
    with monkeypatch.context() as patch:
        patch.setattr(
            Album, "read", Mock(side_effect=RuntimeError("worker read failed"))
        )
        with pytest.raises(RuntimeError, match="worker read failed"):
            await reader.read(service)
    rows = await asyncio.wait_for(reader.read(service), timeout=5)
    assert [row["id"] for row in rows] == ["a3f1c9"]


async def test_failed_worker_submission_releases_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "programs"
    seed_album(root, 1)
    service = make_service(root)
    reader = AlbumListReader()
    with monkeypatch.context() as patch:
        patch.setattr(
            asyncio.get_running_loop(),
            "run_in_executor",
            Mock(side_effect=RuntimeError("executor rejected the scan")),
        )
        with pytest.raises(RuntimeError, match="executor rejected the scan"):
            await reader.read(service)
    rows = await asyncio.wait_for(reader.read(service), timeout=5)
    assert [row["id"] for row in rows] == ["a3f1c9"]


async def test_an_unreadable_manifest_is_a_row_with_an_error(tmp_path: Path) -> None:
    root = tmp_path / "programs"
    locator = seed_album(root, 1)
    service = make_service(root)
    (root / locator / "manifest.json").write_text("{not json")
    (row,) = await AlbumListReader().read(service)
    assert (row["id"], row["error"] is not None, str(root) in str(row["error"])) == (
        "a3f1c9",
        True,
        False,
    )


async def test_a_readable_album_has_no_error(tmp_path: Path) -> None:
    root = tmp_path / "programs"
    seed_album(root, 1)
    (row,) = await AlbumListReader().read(make_service(root))
    assert row["error"] is None


async def test_an_unreadable_manifest_still_lists_its_unrecorded_tracks(
    tmp_path: Path,
) -> None:
    creations = make_creations(ScriptedProducer(lambda _track, _call: None))
    request = faulty_record_request(tmp_path, 3)
    service = make_service(tmp_path, creations)
    (manifest,) = tmp_path.glob("*/manifest.json")
    creations.start(manifest.parent.name, request, creations.parts_at_once())
    await creations.join()
    manifest.write_text("{not json")
    (row,) = await AlbumListReader().read(service)
    assert [line.split(":")[0] for line in row["unrecorded"]] == [
        "track 3 was made but not recorded"
    ]


async def test_an_outage_is_counted_as_unmade_in_the_row(tmp_path: Path) -> None:
    creations = make_creations(ScriptedProducer(always_transient(4)))
    request = faulty_record_request(tmp_path)
    service = make_service(tmp_path, creations)
    (manifest,) = tmp_path.glob("*/manifest.json")
    creations.start(manifest.parent.name, request, creations.parts_at_once())
    await creations.join()
    (row,) = await AlbumListReader().read(service)
    assert (row["unmade"], row["last_unmade"]) == (1, "429 Too Many Requests")


async def test_an_unreadable_album_is_logged_once_not_on_every_list(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    root = tmp_path / "programs"
    locator = seed_album(root, 1)
    service = make_service(root)
    (root / locator / "manifest.json").write_text("{not json")
    reader = AlbumListReader()
    with caplog.at_level(logging.ERROR):
        await reader.read(service)
        await reader.read(service)
    assert len([r for r in caplog.records if "unreadable album" in r.getMessage()]) == 1


async def test_a_one_track_album_not_made_by_on_has_no_unmade_count(
    tmp_path: Path,
) -> None:
    root = tmp_path / "programs"
    seed_album(root, 1)
    (row,) = await AlbumListReader().read(make_service(root))
    assert (row["unmade"], row["last_unmade"], row["making"]) == (0, None, False)


async def test_an_album_that_never_gets_a_first_track_counts_all_unmade(
    tmp_path: Path,
) -> None:
    creations = make_creations(ScriptedProducer(unavailable))
    request = album_request(tmp_path)
    service = make_service(tmp_path, creations)
    (manifest,) = tmp_path.glob("*/manifest.json")
    creations.start(manifest.parent.name, request, creations.parts_at_once())
    await creations.join()
    (row,) = await AlbumListReader().read(service)
    assert (row["total"], row["unmade"], row["last_unmade"], row["making"]) == (
        0,
        12,
        "401 unauthorized",
        False,
    )


async def test_a_creation_that_ends_during_the_read_does_not_tear_the_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row never says "not making" with tracks the manifest read missed.

    The manifest is read off the loop while creations run on it. If the creation
    ends after the read but before the row is assembled, a creation state read
    at assembly time reports an idle album beside a stale track count.
    """
    producer = GatedProducer()
    creations = make_creations(producer)
    request = album_request(tmp_path)
    service = make_service(tmp_path, creations)
    (manifest,) = tmp_path.glob("*/manifest.json")
    creations.start(manifest.parent.name, request, creations.parts_at_once())
    loop = asyncio.get_running_loop()
    read_done = asyncio.Event()
    resume = threading.Event()
    original_read = Album.read

    def read(album: Album) -> AlbumManifest:
        read_manifest = original_read(album)
        loop.call_soon_threadsafe(read_done.set)
        assert resume.wait(timeout=5), "the creation never ended"
        return read_manifest

    monkeypatch.setattr(Album, "read", read)
    listing = asyncio.create_task(AlbumListReader().read(service))
    try:
        await asyncio.wait_for(read_done.wait(), timeout=5)
        producer.release_all()
        await creations.join()
    finally:
        resume.set()
    (row,) = await asyncio.wait_for(listing, timeout=5)

    assert row["making"] or row["ready"] == row["total"] == 12


async def test_a_creation_still_running_after_the_read_is_listed_as_making(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guards the look taken after the read only.

    The creation starts while the manifest is read, so the look taken before it
    saw an idle album; only the later look sees the held tracks.
    """
    producer = GatedProducer()
    creations = make_creations(producer)
    request = album_request(tmp_path)
    service = make_service(tmp_path, creations)
    (manifest,) = tmp_path.glob("*/manifest.json")
    loop = asyncio.get_running_loop()
    read_done = asyncio.Event()
    resume = threading.Event()
    original_read = Album.read

    def read(album: Album) -> AlbumManifest:
        read_manifest = original_read(album)
        loop.call_soon_threadsafe(read_done.set)
        assert resume.wait(timeout=5), "the creation never started"
        return read_manifest

    monkeypatch.setattr(Album, "read", read)
    listing = asyncio.create_task(AlbumListReader().read(service))
    try:
        await asyncio.wait_for(read_done.wait(), timeout=5)
        creations.start(manifest.parent.name, request, creations.parts_at_once())
    finally:
        resume.set()
    (row,) = await asyncio.wait_for(listing, timeout=5)
    producer.release_all()
    await creations.join()

    assert row["making"]


@pytest.mark.parametrize(("retry_before_read", "ready"), [(False, 11), (True, 12)])
async def test_a_retry_that_records_a_track_during_the_listing_reads_consistently(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    retry_before_read: bool,
    ready: int,
) -> None:
    """A track the retry recorded is never both unrecorded and in the count."""
    creations = make_creations(ScriptedProducer(lambda _track, _call: None))
    request = faulty_record_request(tmp_path, 3, times=2)
    service = make_service(tmp_path, creations)
    (manifest,) = tmp_path.glob("*/manifest.json")
    locator = manifest.parent.name
    creations.start(locator, request, creations.parts_at_once())
    await creations.join()
    loop = asyncio.get_running_loop()
    reached = asyncio.Event()
    resume = threading.Event()
    original_read = Album.read

    def read(album: Album) -> AlbumManifest:
        if retry_before_read:
            loop.call_soon_threadsafe(reached.set)
            assert resume.wait(timeout=5), "the retry never ran"
        read_manifest = original_read(album)
        if not retry_before_read:
            loop.call_soon_threadsafe(reached.set)
            assert resume.wait(timeout=5), "the retry never ran"
        return read_manifest

    monkeypatch.setattr(Album, "read", read)
    listing = asyncio.create_task(AlbumListReader().read(service))
    try:
        await asyncio.wait_for(reached.wait(), timeout=5)
        creations.start(locator, request, creations.parts_at_once())
        await creations.join()
    finally:
        resume.set()
    (row,) = await asyncio.wait_for(listing, timeout=5)

    # Read before the retry the manifest lacks track 3; read after, it has it.
    # Either way the row owes no warning for a track the retry recorded, and
    # says "making" because the creation's memory changed during the listing.
    assert (row["making"], row["ready"], row["total"], row["unrecorded"]) == (
        True,
        ready,
        ready,
        [],
    )


async def test_an_unreadable_manifest_still_reports_the_album_is_being_made(
    tmp_path: Path,
) -> None:
    creations = make_creations(GatedProducer())
    request = album_request(tmp_path)
    service = make_service(tmp_path, creations)
    (manifest,) = tmp_path.glob("*/manifest.json")
    creations.start(manifest.parent.name, request, creations.parts_at_once())
    manifest.write_text("{not json")
    (row,) = await AlbumListReader().read(service)
    creations.shutdown()
    await creations.join()
    assert (row["error"] is not None, row["making"]) == (True, True)
