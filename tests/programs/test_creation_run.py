"""Tests for one creation run: each track's index is released however it ends."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from punt_vox.daemon.programs.creation.album_ledger import AlbumLedger
from punt_vox.daemon.programs.creation.creation_run import CreationRun
from punt_vox.daemon.programs.creation.part_attempts import PartAttempts
from punt_vox.daemon.wire_text import SafeText

from .conftest import FakeSleeper
from .creation_fakes import (
    GatedProducer,
    ScriptedProducer,
    album_request,
    faulty_record_request,
    unavailable,
)

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.creation import AlbumRequest
    from punt_vox.daemon.programs.producer import PartSpec, Producer

_ALL = range(1, 13)


def _ignore_end() -> None:
    """Ignore a track's end."""


def _run(
    producer: Producer, request: AlbumRequest, ledger: AlbumLedger
) -> tuple[CreationRun, tuple[PartSpec, ...]]:
    ledger.hold(dict.fromkeys(_ALL, "Reel"))
    attempts = PartAttempts(producer, FakeSleeper(), request.store, SafeText.scrub)
    specs = request.specs_for(tuple(_ALL))
    return CreationRun("album", attempts, ledger, asyncio.Semaphore(3)), specs


async def test_a_finished_run_holds_nothing(tmp_path: Path) -> None:
    ledger = AlbumLedger()
    run, specs = _run(
        ScriptedProducer(lambda _t, _c: None), album_request(tmp_path), ledger
    )
    await run.run(specs, _ignore_end)
    assert ledger.is_busy is False


async def test_an_unrecordable_track_does_not_stop_the_others(tmp_path: Path) -> None:
    request = faulty_record_request(tmp_path, 3)
    run, specs = _run(ScriptedProducer(lambda _t, _c: None), request, AlbumLedger())
    await run.run(specs, _ignore_end)
    assert len(request.store.ready_parts()) == 11


async def test_an_unrecordable_track_is_kept_in_the_ledger(tmp_path: Path) -> None:
    ledger = AlbumLedger()
    request = faulty_record_request(tmp_path, 3)
    run, specs = _run(ScriptedProducer(lambda _t, _c: None), request, ledger)
    await run.run(specs, _ignore_end)
    assert [track.index for track in ledger.unrecorded()] == [3]


async def test_a_cancelled_run_releases_waiting_tracks(tmp_path: Path) -> None:
    ledger = AlbumLedger()
    run, specs = _run(GatedProducer(), album_request(tmp_path), ledger)
    task = asyncio.create_task(run.run(specs, _ignore_end))
    for _ in range(10):
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert ledger.is_busy is False


async def test_an_unavailable_provider_stops_the_creation_after_one_round(
    tmp_path: Path,
) -> None:
    producer = ScriptedProducer(unavailable)
    ledger = AlbumLedger()
    run, specs = _run(producer, album_request(tmp_path), ledger)
    await run.run(specs, _ignore_end)
    assert sum(producer.calls.values()) <= 3


async def test_an_unavailable_provider_leaves_every_track_unmade_with_the_reason(
    tmp_path: Path,
) -> None:
    request = album_request(tmp_path)
    ledger = AlbumLedger()
    run, specs = _run(ScriptedProducer(unavailable), request, ledger)
    await run.run(specs, _ignore_end)
    assert (set(ledger.unmade()), set(ledger.unmade().values())) == (
        set(_ALL),
        {"401 unauthorized"},
    )


async def test_an_unavailable_provider_records_no_track_failed(
    tmp_path: Path,
) -> None:
    request = album_request(tmp_path)
    run, specs = _run(ScriptedProducer(unavailable), request, AlbumLedger())
    await run.run(specs, _ignore_end)
    assert request.store.manifest().parts == ()
