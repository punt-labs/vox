"""Tests for running creations: parts at once, order, catalog writes, independence."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from punt_vox.voxd.daemon_settings import DaemonSettings
from punt_vox.voxd.programs.creation import Creations
from punt_vox.voxd.programs.part import PartStatus

from .conftest import FakeSleeper
from .creation_fakes import (
    GatedProducer,
    ScriptedProducer,
    album_request,
    always_transient,
)

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.voxd.programs.producer import Producer

_LOCATOR = "techno-ambient-a3f1c9"


def _creations(producer: Producer, parts_at_once: int = 3) -> Creations:
    settings = DaemonSettings(parts_at_once=parts_at_once)
    return Creations(producer, FakeSleeper(), lambda: settings)


async def _settle() -> None:
    """Let every ready task run until each blocks again."""
    for _ in range(20):
        await asyncio.sleep(0)


class TestPartsAtOnce:
    async def test_three_tracks_are_made_at_a_time(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        creations.start(_LOCATOR, album_request(tmp_path))
        await _settle()
        producer.release_all()
        await creations.join()
        assert producer.max_in_flight == 3

    async def test_the_setting_raises_the_limit(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer, parts_at_once=5)
        creations.start(_LOCATOR, album_request(tmp_path))
        await _settle()
        producer.release_all()
        await creations.join()
        assert producer.max_in_flight == 5

    async def test_tracks_start_in_ascending_order(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        creations.start(_LOCATOR, album_request(tmp_path))
        await _settle()
        producer.release_all()
        await creations.join()
        assert producer.started == list(range(1, 13))


class TestStart:
    async def test_returns_before_any_track_is_made(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        indices = creations.start(_LOCATOR, request)
        assert (indices, request.store.ready_parts()) == (tuple(range(1, 13)), ())
        creations.shutdown()

    async def test_album_grows_to_twelve(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        creations.start(_LOCATOR, request)
        producer.release_all()
        await creations.join()
        assert len(request.store.ready_parts()) == 12

    async def test_a_second_start_does_not_duplicate_tracks(
        self, tmp_path: Path
    ) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        creations.start(_LOCATOR, request)
        assert creations.start(_LOCATOR, request) == ()
        creations.shutdown()


class TestCatalogWrites:
    async def test_a_finished_track_is_in_the_catalog_at_once(
        self, tmp_path: Path
    ) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        creations.start(_LOCATOR, request)
        await _settle()
        producer.release(2)
        await _settle()
        assert [p.index for p in request.store.ready_parts()] == [2]
        creations.shutdown()

    async def test_each_track_keeps_its_prompt(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        creations.start(_LOCATOR, request)
        producer.release_all()
        await creations.join()
        prompts = [entry.prompt for entry in request.store.manifest().parts]
        assert prompts == [request.spec_for(i).prompt for i in range(1, 13)]

    async def test_a_failed_track_leaves_the_others_playable(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(always_transient(4)))
        request = album_request(tmp_path)
        creations.start(_LOCATOR, request)
        await creations.join()
        statuses = {e.index: e.status for e in request.store.manifest().parts}
        assert (statuses[4], len(request.store.ready_parts())) == (
            PartStatus.FAILED,
            11,
        )


class TestIndependence:
    async def test_two_albums_are_made_in_parallel(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        creations.start("first", album_request(tmp_path / "a"))
        creations.start("second", album_request(tmp_path / "b"))
        await _settle()
        in_flight = producer.in_flight
        creations.shutdown()
        assert in_flight == 6

    async def test_locators_name_albums_being_made(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        creations.start(_LOCATOR, album_request(tmp_path))
        held = creations.locators()
        producer.release_all()
        await creations.join()
        assert (held, creations.locators()) == (frozenset({_LOCATOR}), frozenset())
