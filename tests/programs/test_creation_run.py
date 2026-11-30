"""Tests for one creation run: each track's index is released however it ends."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from punt_vox.voxd.programs.creation.creation_run import CreationRun
from punt_vox.voxd.programs.creation.part_attempts import PartAttempts

from .conftest import FakeSleeper
from .creation_fakes import (
    GatedProducer,
    ScriptedProducer,
    album_request,
    faulty_record_request,
)

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.voxd.programs.creation import AlbumRequest
    from punt_vox.voxd.programs.producer import PartSpec, Producer


def _run(
    producer: Producer, request: AlbumRequest, held: set[int]
) -> tuple[CreationRun, tuple[PartSpec, ...]]:
    attempts = PartAttempts(producer, FakeSleeper(), request.store)
    specs = tuple(request.spec_for(i) for i in sorted(held))
    return CreationRun("album", attempts, held, 3), specs


async def test_a_finished_run_holds_nothing(tmp_path: Path) -> None:
    held = set(range(1, 13))
    run, specs = _run(
        ScriptedProducer(lambda _t, _c: None), album_request(tmp_path), held
    )
    await run.run(specs)
    assert held == set()


async def test_an_unrecordable_track_does_not_stop_the_others(tmp_path: Path) -> None:
    request = faulty_record_request(tmp_path, 3)
    held = set(range(1, 13))
    run, specs = _run(ScriptedProducer(lambda _t, _c: None), request, held)
    await run.run(specs)
    assert len(request.store.ready_parts()) == 11


async def test_a_cancelled_run_releases_waiting_tracks(tmp_path: Path) -> None:
    held = set(range(1, 13))
    run, specs = _run(GatedProducer(), album_request(tmp_path), held)
    task = asyncio.create_task(run.run(specs))
    for _ in range(10):
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert held == set()
