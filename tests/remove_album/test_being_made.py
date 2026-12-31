"""Removing an album whose tracks are still being made."""

from __future__ import annotations

import asyncio
from threading import Event
from typing import TYPE_CHECKING, Self, final
from unittest.mock import MagicMock

import pytest
from _waiting import until
from programs.conftest import seed_album
from programs.creation_fakes import GatedProducer

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.programs.music_producer import LengthPolicy, MusicProducer
from punt_vox.daemon.providers.elevenlabs_music import ElevenLabsMusicProvider

from .daemon import running

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.daemon.programs.service import ProgramService


@pytest.mark.parametrize("requests_sent", [False, True])
async def test_its_creation_is_cancelled_and_it_is_deleted(
    tmp_path: Path, *, requests_sent: bool
) -> None:
    producer = GatedProducer()
    async with running(tmp_path, producer) as daemon:
        album_id = await daemon.create("techno")
        if requests_sent:
            await until(lambda: producer.in_flight == 3)

        reply = await daemon.remove(album_id)

        assert (reply, daemon.folders(), await daemon.listed()) == ("removed", [], {})
        assert (producer.in_flight, daemon.service.creator.making()) == (
            0,
            frozenset(),
        )


async def test_no_later_track_is_asked_for(tmp_path: Path) -> None:
    producer = GatedProducer()
    async with running(tmp_path, producer) as daemon:
        removed = await daemon.create("techno")
        await until(lambda: producer.in_flight == 3)
        await daemon.remove(removed)
        producer.release_all()
        # A whole album made after it: anything left over would have run by now.
        kept = await daemon.create("dub")
        await until(lambda: not daemon.service.creator.making())
        assert len(producer.started) == 3 + 12
        assert daemon.folders() == [kept]


async def test_an_album_being_made_and_playing_is_removed(tmp_path: Path) -> None:
    producer = GatedProducer()
    async with running(tmp_path, producer) as daemon:
        album_id = await daemon.create("techno")
        producer.release(1)
        await until(lambda: 4 in producer.started)
        await daemon.play(album_id)
        reply = await daemon.remove(album_id)
        await until(lambda: daemon.service.status().is_idle)
        assert (reply, daemon.folders(), producer.in_flight) == ("removed", [], 0)


@final
class _OnStop:
    """Do one thing the first time playback is seen to be idle."""

    __slots__ = ("_act", "_service", "done")
    _service: ProgramService
    _act: Callable[[], object]
    done: bool

    def __new__(cls, service: ProgramService, act: Callable[[], object]) -> Self:
        self = super().__new__(cls)
        self._service = service
        self._act = act
        self.done = False
        return self

    def notify_changed(self) -> None:
        if not self.done and self._service.status().is_idle:
            self.done = True
            self._act()


@pytest.mark.parametrize("again", ["play", "make"])
async def test_one_played_or_made_again_as_it_stops_is_removed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, *, again: str
) -> None:
    producer = GatedProducer()
    async with running(tmp_path, producer) as daemon:
        service = daemon.service
        request = StartRequest(
            style="techno", vibe=None, name=None, prompts=PromptSet("a", ())
        )
        service.creator.create(request)
        (album,) = service.catalog_albums()
        producer.release(1)
        await until(lambda: 4 in producer.started)
        await daemon.play(album.id.value)
        acts: dict[str, Callable[[], object]] = {
            "play": lambda: service.replay_album(album.id),
            "make": lambda: service.creator.create(request),
        }
        on_stop = _OnStop(service, acts[again])
        service.changes.subscribe(on_stop)

        reply = await daemon.remove(album.id.value)

        assert (on_stop.done, reply, daemon.folders()) == (True, "removed", [])
        assert (service.status().is_idle, service.creator.making()) == (
            True,
            frozenset(),
        )
    assert not [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]


async def test_an_album_a_sync_renamed_while_it_was_made_is_removed(
    tmp_path: Path,
) -> None:
    producer = GatedProducer()
    async with running(tmp_path, producer) as daemon:
        album_id = await daemon.create("techno")
        await until(lambda: producer.in_flight == 3)
        (folder,) = tmp_path.iterdir()
        folder.rename(tmp_path / f"night-drive-{album_id}")
        reply = await daemon.remove(album_id)
        assert (reply, daemon.folders(), producer.in_flight) == ("removed", [], 0)


async def test_the_other_albums_carry_on(tmp_path: Path) -> None:
    seed_album(tmp_path, 1, album_id="bbbbbb")
    producer = GatedProducer()
    async with running(tmp_path, producer) as daemon:
        await daemon.play("bbbbbb")
        removed = await daemon.create("techno")
        kept = await daemon.create("dub")
        await until(lambda: producer.in_flight == 3)
        stops = daemon.player.stops

        await daemon.remove(removed)
        producer.release_all()
        await until(lambda: not daemon.service.creator.making())

        assert (await daemon.listed())[kept]["ready"] == 12
        assert daemon.folders() == sorted((kept, "bbbbbb"))
        assert (daemon.service.status().is_playing, daemon.player.stops) == (
            True,
            stops,
        )


async def test_a_track_the_provider_finishes_late_brings_nothing_back(
    tmp_path: Path,
) -> None:
    """A provider request cannot be cancelled: its thread answers after the removal."""
    asked, answer = Event(), Event()

    def stream(**_request: object) -> list[bytes]:
        asked.set()
        answer.wait(timeout=60)
        return [b"audio"]

    sdk = MagicMock()
    sdk.music.stream.side_effect = stream
    provider = ElevenLabsMusicProvider(client=sdk)
    async with running(tmp_path, MusicProducer(provider, LengthPolicy())) as daemon:
        album_id = await daemon.create("techno")
        await until(asked.is_set)
        reply = await daemon.remove(album_id)
        answer.set()
        # Returns once every provider thread has ended.
        await asyncio.get_running_loop().shutdown_default_executor()
        albums = daemon.service.catalog_albums()
    assert (reply, daemon.folders(), albums) == ("removed", [], ())
