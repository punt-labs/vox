"""Tests for ``ProgramService`` -- the daemon's handler-facing playback seam.

The service is driven synchronously via ``run_once`` (apply exactly one queued
command), so each handler-facing call and its serialized effect are asserted
without a running event-loop consumer. The store is a real filesystem store
under ``tmp_path`` so replay resolves from disk.

Creation and playback are independent, and these tests hold the service to
it by name: ``create`` starts a creation and never touches playback; playback
plays only finished tracks and never starts, waits for or stops a creation;
``stop`` stops playback while the creation carries on; a second creation for
a new mood cancels nothing. Every test that starts a creation runs inside
:func:`_running`, which cancels and awaits its tasks so none outlives the test.
"""

from __future__ import annotations

import asyncio
import re
import shutil
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import pytest
from _waiting import until

from punt_vox.core.types.programs import Format, Mode
from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.album_tags import PromptFingerprint, TagQuery
from punt_vox.daemon.programs.filesystem_store import (
    FilesystemPartStore,
    FilesystemProgramStore,
)
from punt_vox.daemon.programs.library import MusicLibrary
from punt_vox.daemon.programs.nothing_to_play import (
    AlbumNotPlayableError,
    PlayRefusal,
)
from punt_vox.daemon.programs.playback_signal import Rotate

from .conftest import QuietProducer, make_creations, make_service, seed_album
from .creation_fakes import GatedProducer

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from punt_vox.core.types.programs.status_views import NowPlaying
    from punt_vox.daemon.programs.creation import Creations
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.producer import Producer
    from punt_vox.daemon.programs.service import ProgramService

_ONE = PromptSet(base="one", variations=())
_TWO = PromptSet(base="two", variations=())
_POOL_SIZE = Format.PLAYLIST.pool_size


@asynccontextmanager
async def _running(
    tmp_path: Path, producer: Producer | None = None
) -> AsyncGenerator[tuple[ProgramService, Creations]]:
    """Yield a service and its creations; cancel and await every creation after.

    A creation is a task on the test's event loop. Leaving one running past
    the test leaks it into the next, so the exit cancels and joins them all.
    ``producer`` defaults to a :class:`QuietProducer` that finishes at once.
    """
    creations = make_creations(producer or QuietProducer())
    service = make_service(tmp_path / "programs", creations)
    try:
        yield service, creations
    finally:
        creations.shutdown()
        await creations.join()


async def _settle() -> None:
    """Let every ready task run until each blocks again."""
    for _ in range(20):
        await asyncio.sleep(0)


def _service(tmp_path: Path) -> ProgramService:
    return make_service(tmp_path / "programs")


def _now(service: ProgramService) -> NowPlaying:
    """Return the active cursor, asserting it is present (narrows for mypy)."""
    now = service.status().now_playing
    assert now is not None
    return now


def _library(tmp_path: Path, service: ProgramService) -> MusicLibrary:
    """Build a library sharing the service's catalog + store, as wiring does."""
    root = tmp_path / "programs"
    return MusicLibrary(
        service.catalog, FilesystemProgramStore(root), root, QuietProducer()
    )


class TestCreate:
    async def test_create_without_prompts_is_refused(self, tmp_path: Path) -> None:
        async with _running(tmp_path) as (service, _):
            with pytest.raises(ValueError, match="music needs prompts"):
                service.create(
                    StartRequest(style="techno", vibe="calm", name=None, prompts=None)
                )
            assert service.catalog_albums() == ()

    async def test_create_returns_the_indices_at_once(self, tmp_path: Path) -> None:
        async with _running(tmp_path, GatedProducer()) as (service, _):
            start = service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            assert start.indices == tuple(range(1, _POOL_SIZE + 1))

    async def test_create_does_not_start_playback(self, tmp_path: Path) -> None:
        async with _running(tmp_path) as (service, creations):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            await creations.join()
            assert service.status().is_idle

    async def test_create_does_not_change_what_plays(self, tmp_path: Path) -> None:
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        async with _running(tmp_path) as (service, creations):
            service.replay(TagQuery(style="trance"))
            await service.run_once()
            playing = service.status().name
            service.create(
                StartRequest(style="techno", vibe="dark", name=None, prompts=_ONE)
            )
            await creations.join()
            assert service.status().name == playing

    async def test_records_the_vibe_passed_with_on_not_the_style(
        self, tmp_path: Path
    ) -> None:
        # The album's vibe tag is the vibe passed with on, never the style.
        async with _running(tmp_path) as (service, _):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            album = service.catalog_albums()[0]
        assert (album.manifest.tags.style, album.manifest.tags.vibe) == (
            "techno",
            "calm",
        )

    async def test_default_style_when_absent(self, tmp_path: Path) -> None:
        async with _running(tmp_path) as (service, _):
            service.create(StartRequest(style=None, vibe=None, name=None, prompts=_ONE))
            assert service.catalog_albums()[0].manifest.tags.style == "ambient"

    async def test_authored_title_becomes_the_album_name(self, tmp_path: Path) -> None:
        # The human title authored at generation is the minted album's name,
        # verbatim -- what rides the ID3 TALB frame, not a timestamp slug.
        async with _running(tmp_path) as (service, _):
            service.create(
                StartRequest(
                    style="synthwave", vibe="calm", name="Midnight Drive", prompts=_ONE
                )
            )
            assert service.catalog_albums()[0].manifest.tags.name == "Midnight Drive"

    async def test_absent_title_mints_a_timestamp_name(self, tmp_path: Path) -> None:
        # No authored title -> the daemon mints the {vibe}-{style}-{stamp}
        # fallback, so an album is never persisted nameless.
        async with _running(tmp_path) as (service, _):
            service.create(
                StartRequest(style="synthwave", vibe="calm", name=None, prompts=_ONE)
            )
            name = service.catalog_albums()[0].manifest.tags.name
        assert name is not None
        assert re.fullmatch(r"calm-synthwave-\d{8}-\d{4}", name) is not None

    async def test_colliding_title_is_auto_suffixed(self, tmp_path: Path) -> None:
        # Two authored albums sharing a title but differing prompts must get
        # distinct names, preserving the by_name ("0 or 1") invariant.
        async with _running(tmp_path) as (service, _):
            service.create(
                StartRequest(style="synthwave", vibe="calm", name="Mix", prompts=_ONE)
            )
            service.create(
                StartRequest(style="synthwave", vibe="calm", name="Mix", prompts=_TWO)
            )
            names = {a.manifest.tags.name for a in service.catalog_albums()}
        assert names == {"Mix", "Mix1"}


class TestUnrecordedAfterRemove:
    async def test_removing_an_album_forgets_its_unrecorded_tracks(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = FilesystemPartStore.record

        def full_for_track_4(self: FilesystemPartStore, entry: PartEntry) -> None:
            if entry.index == 4:
                raise OSError(28, "No space left on device")
            real(self, entry)

        monkeypatch.setattr(FilesystemPartStore, "record", full_for_track_4)
        async with _running(tmp_path) as (service, creations):
            service.create(
                StartRequest(style="lofi", vibe="calm", name=None, prompts=_ONE)
            )
            await creations.join()
            (album,) = service.catalog_albums()
            lost_before = service.creator.unrecorded(album.locator)
            service.catalog.remove(album.id)
            assert (len(lost_before), service.creator.unrecorded(album.locator)) == (
                1,
                (),
            )


class TestCreationsAreIndependent:
    async def test_a_new_mood_cancels_nothing(self, tmp_path: Path) -> None:
        # A mood change is a new creation: the first keeps making its tracks.
        producer = GatedProducer()
        async with _running(tmp_path, producer) as (service, creations):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            await _settle()
            service.create(
                StartRequest(style="techno", vibe="dark", name=None, prompts=_TWO)
            )
            await _settle()
            # Both are running; together they make three tracks at a time.
            assert (producer.in_flight, len(creations.locators())) == (3, 2)

    async def test_both_albums_finish(self, tmp_path: Path) -> None:
        async with _running(tmp_path) as (service, creations):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            service.create(
                StartRequest(style="techno", vibe="dark", name=None, prompts=_TWO)
            )
            await creations.join()
            sizes = [len(a.ready_parts()) for a in service.catalog_albums()]
        assert sizes == [_POOL_SIZE, _POOL_SIZE]

    async def test_playback_starts_no_creation(self, tmp_path: Path) -> None:
        # A partly made album plays what it has; playing it makes nothing more.
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        producer = GatedProducer()
        async with _running(tmp_path, producer) as (service, _):
            service.replay(TagQuery(style="trance"))
            await service.run_once()
            await _settle()
            assert producer.started == []


class TestResumeVsMint:
    async def test_same_tags_and_fingerprint_resumes(self, tmp_path: Path) -> None:
        async with _running(tmp_path) as (service, _):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            assert len(service.catalog_albums()) == 1  # resumed, not minted twice

    async def test_a_resumed_album_makes_no_duplicate_tracks(
        self, tmp_path: Path
    ) -> None:
        async with _running(tmp_path, GatedProducer()) as (service, _):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            again = service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            assert again.indices == ()

    async def test_differing_fingerprint_mints_fresh(self, tmp_path: Path) -> None:
        # A (style, vibe) hit with a different prompt-set mints fresh.
        async with _running(tmp_path) as (service, _):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_TWO)
            )
            assert len(service.catalog_albums()) == 2

    async def test_two_unnamed_mints_get_distinct_reachable_names(
        self, tmp_path: Path
    ) -> None:
        # Same (style, vibe), different prompt-sets (a fingerprint miss) mint two
        # albums in the same clock-minute. Their auto-names must differ, or by_name
        # ("0 or 1") would strand the second album as unreachable.
        async with _running(tmp_path) as (service, _):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_TWO)
            )
            albums = service.catalog_albums()
        by_name = {a.manifest.tags.name: a for a in albums}
        assert len(albums) == 2
        assert None not in by_name
        assert len(by_name) == 2  # distinct names -> both by_name-reachable

    async def test_named_partial_foreign_prompts_mints_fresh(
        self, tmp_path: Path
    ) -> None:
        # A partly-made named album must never have its remaining tracks
        # made from a foreign prompt set -- that blends two prompt sets into
        # one album. A mismatch mints a fresh, auto-suffixed album instead.
        root = tmp_path / "programs"
        fp_alpha = PromptFingerprint.from_prompts("alpha", ())
        seed_album(root, 1, 2, name="mix", fingerprint=fp_alpha)  # partial: 2 of 12
        async with _running(tmp_path, GatedProducer()) as (service, _):
            service.create(
                StartRequest(
                    style="techno",
                    vibe="calm",
                    name="mix",
                    prompts=PromptSet(base="beta", variations=()),
                ),
            )
            by_name = {a.manifest.tags.name: a for a in service.catalog_albums()}
            assert set(by_name) == {"mix", "mix1"}  # foreign fingerprint minted fresh
            # The original mix is untouched: still 2 parts, still alpha.
            assert by_name["mix"].manifest.prompt_fingerprint == fp_alpha
            assert len(by_name["mix"].ready_parts()) == 2
            fp_beta = PromptFingerprint.from_prompts("beta", ())
            assert by_name["mix1"].manifest.prompt_fingerprint == fp_beta

    async def test_named_partial_matching_fingerprint_resumes(
        self, tmp_path: Path
    ) -> None:
        # A partial named album resumes when the incoming prompts match it.
        root = tmp_path / "programs"
        fp_alpha = PromptFingerprint.from_prompts("alpha", ())
        seed_album(root, 1, 2, name="mix", fingerprint=fp_alpha)
        async with _running(tmp_path) as (service, _):
            made = service.create(
                StartRequest(
                    style="techno",
                    vibe="calm",
                    name="mix",
                    prompts=PromptSet(base="alpha", variations=()),
                ),
            )
            assert len(service.catalog_albums()) == 1  # same fingerprint -> resumed
        assert made.indices == tuple(range(3, _POOL_SIZE + 1))  # only the missing

    async def test_named_full_album_resumes_regardless_of_fingerprint(
        self, tmp_path: Path
    ) -> None:
        # A full named album makes nothing more, so a foreign prompt set mixes
        # nothing -- it resumes as-is rather than minting a fresh album.
        root = tmp_path / "programs"
        fp_alpha = PromptFingerprint.from_prompts("alpha", ())
        seed_album(root, *range(1, _POOL_SIZE + 1), name="mix", fingerprint=fp_alpha)
        async with _running(tmp_path) as (service, _):
            made = service.create(
                StartRequest(
                    style="techno",
                    vibe="calm",
                    name="mix",
                    prompts=PromptSet(base="beta", variations=()),
                ),
            )
            albums = service.catalog_albums()
        assert (made.indices, len(albums), albums[0].manifest.tags.name) == (
            (),
            1,
            "mix",
        )
        assert made.reason.startswith("mix has 12 finished and 0 failed")


class TestFinishedAlbumLiveReads:
    """After a creation fills an album, every read reflects the live parts.

    If ``Album`` froze a 0-part snapshot at mint, ``select`` would see an empty
    album ("no albums match") and ``list`` would show 0/0. Reading parts live
    from the store prevents it.
    """

    async def test_select_and_list_see_the_finished_album(self, tmp_path: Path) -> None:
        async with _running(tmp_path) as (service, creations):
            service.create(
                StartRequest(style="lofi", vibe="calm", name=None, prompts=_ONE)
            )
            await creations.join()
            album = service.catalog_albums()[0]
            assert len(album.ready_parts()) == _POOL_SIZE
            assert len(album.read().ready_parts()) == _POOL_SIZE
            service.replay(TagQuery(style="lofi", vibe="calm"))
            await service.run_once()
            assert _now(service).of == _POOL_SIZE

    async def test_a_playing_album_grows_as_tracks_finish(self, tmp_path: Path) -> None:
        # Playback reads the catalog at every pick: tracks finished after
        # play began are counted without restarting playback.
        producer = GatedProducer()
        async with _running(tmp_path, producer) as (service, creations):
            service.create(
                StartRequest(style="lofi", vibe="calm", name=None, prompts=_ONE)
            )
            await _settle()
            producer.release(1)
            await until(lambda: bool(service.catalog_albums()[0].ready_parts()))
            service.replay(TagQuery(style="lofi"))
            await service.run_once()
            assert _now(service).of == 1
            producer.release_all()
            await creations.join()
            assert _now(service).of == _POOL_SIZE


class TestReplay:
    async def test_replay_union_spans_two_albums_cap_free(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        seed_album(root, 1, 2, 3, style="trance", vibe="calm", album_id="7b2e04")
        service = _service(tmp_path)
        service.replay(TagQuery(style="trance", vibe="calm"))
        await service.run_once()
        assert _now(service).of == 5  # 2 + 3 parts, no 12-cap

    async def test_replay_reports_playing(self, tmp_path: Path) -> None:
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        service = _service(tmp_path)
        service.replay(TagQuery(style="trance"))
        await service.run_once()
        assert service.status().mode is Mode.PLAYING

    async def test_replay_album_by_id(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a3f1c9")
        service = _service(tmp_path)
        service.replay_album(AlbumId("a3f1c9"))
        await service.run_once()
        assert service.status().now_playing is not None

    def test_replay_album_returns_the_album_it_plays(self, tmp_path: Path) -> None:
        root = tmp_path / "programs"
        seed_album(root, 1, style="trance", vibe="calm", album_id="a3f1c9")
        seed_album(root, 1, style="trance", vibe="dark", album_id="bbbbbb")
        service = _service(tmp_path)
        assert service.replay_album(AlbumId("bbbbbb")).id == AlbumId("bbbbbb")
        assert service.replay_album(None).id == AlbumId("bbbbbb")

    def test_replay_no_match_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="no albums match"):
            _service(tmp_path).replay(TagQuery(style="ghost"))

    def test_replay_unknown_id_raises(self, tmp_path: Path) -> None:
        with pytest.raises(AlbumNotPlayableError, match="no album with id") as refused:
            _service(tmp_path).replay_album(AlbumId("badbad"))
        assert refused.value.reason is PlayRefusal.MISSING

    def test_an_empty_album_nothing_is_making_says_none_will_come(
        self, tmp_path: Path
    ) -> None:
        # No creation runs for it, so "yet" would promise tracks that never come.
        seed_album(tmp_path / "programs", style="trance", vibe="calm", album_id="a3")
        service = _service(tmp_path)
        with pytest.raises(AlbumNotPlayableError, match="tracks and none") as refused:
            service.replay_album(AlbumId("a3"))
        assert refused.value.reason is PlayRefusal.EMPTY

    async def test_an_empty_album_being_made_says_tracks_are_coming(
        self, tmp_path: Path
    ) -> None:
        async with _running(tmp_path, GatedProducer()) as (service, _):
            service.create(
                StartRequest(style="lofi", vibe="calm", name=None, prompts=_ONE)
            )
            album = service.catalog_albums()[0]
            with pytest.raises(AlbumNotPlayableError, match="yet; its") as refused:
                service.replay_album(album.id)
            assert refused.value.reason is PlayRefusal.BEING_MADE

    def test_an_album_that_cannot_be_read_is_not_called_empty(
        self, tmp_path: Path
    ) -> None:
        # Its tracks exist; the manifest read failed, so repairing it would play.
        root = tmp_path / "programs"
        locator = seed_album(root, 1, 2, album_id="a3")
        service = _service(tmp_path)
        path = root / locator / "manifest.json"
        path.unlink()
        path.mkdir()
        with pytest.raises(AlbumNotPlayableError, match="could not read") as refused:
            service.replay_album(AlbumId("a3"))
        assert refused.value.reason is PlayRefusal.UNREADABLE

    def test_an_album_whose_folder_was_deleted_is_not_called_empty(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        locator = seed_album(root, 1, 2, album_id="a3")
        service = _service(tmp_path)
        shutil.rmtree(root / locator)
        with pytest.raises(AlbumNotPlayableError, match="'a3' is gone") as refused:
            service.replay_album(AlbumId("a3"))
        assert refused.value.reason is PlayRefusal.MISSING

    def test_tag_play_tells_matching_albums_with_no_tracks_apart(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path / "programs", style="trance", vibe="calm", album_id="a3")
        with pytest.raises(ValueError, match="1 album matches, but none has a fin"):
            _service(tmp_path).replay(TagQuery(style="trance"))


class TestStop:
    async def test_stop_from_a_replay_goes_idle(self, tmp_path: Path) -> None:
        seed_album(tmp_path / "programs", 1, 2, style="trance", vibe="calm")
        service = _service(tmp_path)
        service.replay(TagQuery(style="trance"))
        await service.run_once()
        service.stop()
        await service.run_once()
        assert service.status().is_idle

    async def test_stop_stops_playback_while_creation_keeps_adding_tracks(
        self, tmp_path: Path
    ) -> None:
        producer = GatedProducer()
        async with _running(tmp_path, producer) as (service, creations):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            await _settle()
            producer.release(1)
            # The track is written on a thread, so it takes more than a few turns.
            await until(lambda: bool(service.catalog_albums()[0].ready_parts()))
            service.replay(TagQuery(style="techno"))
            await service.run_once()
            service.stop()
            await service.run_once()
            producer.release_all()
            await creations.join()
            made = len(service.catalog_albums()[0].ready_parts())
            idle = service.status().is_idle
        assert (idle, made) == (True, _POOL_SIZE)


class TestAdvance:
    async def test_advance_rotates_a_replay(self, tmp_path: Path) -> None:
        seed_album(tmp_path / "programs", 1, 2, 3, style="trance", vibe="calm")
        service = _service(tmp_path)
        service.replay(TagQuery(style="trance"))
        await service.run_once()
        service.advance()
        await service.run_once()
        assert _now(service).index == 2


class TestTransport:
    """Exercise the service transport verbs against their named model invariants.

    ``prev``/``advance`` step a single-album replay cursor deterministically;
    ``pause``/``resume`` flip the ``paused`` status without a cursor move;
    ``replay_album`` is start-or-switch and displaces an active album; and
    pause/resume are refused when nothing plays.
    """

    async def _play_three(self, tmp_path: Path) -> ProgramService:
        """Replay a single 3-track album and return the running service."""
        seed_album(tmp_path / "programs", 1, 2, 3, style="trance", vibe="calm")
        service = _service(tmp_path)
        service.replay(TagQuery(style="trance"))
        await service.run_once()
        return service

    async def test_next_and_prev_step_the_cursor_deterministically(
        self, tmp_path: Path
    ) -> None:
        service = await self._play_three(tmp_path)
        assert _now(service).index == 1
        service.advance()  # Next
        await service.run_once()
        assert _now(service).index == 2
        service.prev()  # Prev
        await service.run_once()
        assert _now(service).index == 1

    async def test_next_at_last_part_stalls(self, tmp_path: Path) -> None:
        service = await self._play_three(tmp_path)
        for _ in range(2):
            service.advance()
            await service.run_once()
        assert _now(service).index == 3  # last part
        service.advance()  # next at M is a no-op (stalls, does not wrap)
        await service.run_once()
        assert _now(service).index == 3

    async def test_pause_only_from_active_then_resume(self, tmp_path: Path) -> None:
        service = await self._play_three(tmp_path)
        assert service.status().paused is False
        assert service.pause() is True
        assert service.status().paused is True
        assert service.resume() is True
        assert service.status().paused is False

    def test_pause_when_idle_is_rejected(self, tmp_path: Path) -> None:
        service = _service(tmp_path)  # nothing playing
        assert service.pause() is False
        assert service.resume() is False
        assert service.status().is_idle
        assert service.status().paused is False  # pause only from an active source

    async def test_switch_displaces_a_playing_album(self, tmp_path: Path) -> None:
        # A replay of album B displaces playing album A and starts B at part 1 --
        # at most one album active, no stop-first needed.
        root = tmp_path / "programs"
        seed_album(root, 1, 2, style="trance", vibe="calm", album_id="a1a1a1")
        seed_album(root, 1, 2, 3, style="techno", vibe="calm", album_id="b2b2b2")
        service = _service(tmp_path)
        service.replay_album(AlbumId("a1a1a1"))
        await service.run_once()
        assert _now(service).of == 2  # album A active
        service.replay_album(AlbumId("b2b2b2"))  # switch, no stop first
        await service.run_once()
        assert (_now(service).of, _now(service).index) == (3, 1)

    async def test_switch_from_paused_starts_playing(self, tmp_path: Path) -> None:
        # A switch while paused resets the suspension: the new album plays, not
        # paused (the displaced album's pause does not carry over).
        root = tmp_path / "programs"
        seed_album(root, 1, 2, 3, style="trance", vibe="calm", album_id="a1a1a1")
        seed_album(root, 1, 2, style="ambient", vibe="calm", album_id="b2b2b2")
        service = _service(tmp_path)
        service.replay(TagQuery(style="trance"))
        await service.run_once()
        service.pause()
        assert service.status().paused is True
        service.replay(TagQuery(style="ambient"))
        await service.run_once()
        assert service.status().paused is False
        assert service.status().now_playing is not None


class TestRemoveProtection:
    """``remove`` refuses an album a creation writes into or playback spans.

    Deleting an album mid-creation would pull its directory out from under a
    track being made; deleting a playing album would strand the player. Once
    neither holds, the album is removable.
    """

    async def test_album_being_made_is_protected(self, tmp_path: Path) -> None:
        async with _running(tmp_path, GatedProducer()) as (service, _):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            album = service.catalog_albums()[0]
            assert service.active_backing_locators() == frozenset({album.locator})

    async def test_remove_refused_while_creating(self, tmp_path: Path) -> None:
        async with _running(tmp_path, GatedProducer()) as (service, _):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            album = service.catalog_albums()[0]
            library = _library(tmp_path, service)
            with pytest.raises(ValueError, match="is playing"):
                library.remove(album.id, blocked=service.active_backing_locators())
            assert album.id in {a.id for a in service.catalog_albums()}

    async def test_other_album_is_removable_while_creating(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "programs"
        idle = seed_album(root, 1, name="idle", album_id="b1b1b1")
        async with _running(tmp_path, GatedProducer()) as (service, _):
            service.create(
                StartRequest(style="techno", vibe="calm", name=None, prompts=_ONE)
            )
            library = _library(tmp_path, service)
            library.remove(AlbumId("b1b1b1"), blocked=service.active_backing_locators())
        assert not (root / idle).exists()

    async def test_remove_refused_while_playing(self, tmp_path: Path) -> None:
        locator = seed_album(tmp_path / "programs", 1, 2, album_id="c1c1c1")
        service = _service(tmp_path)
        service.replay_album(AlbumId("c1c1c1"))
        await service.run_once()
        assert service.active_backing_locators() == frozenset({locator})

    async def test_finished_and_stopped_album_is_removable(
        self, tmp_path: Path
    ) -> None:
        locator = seed_album(tmp_path / "programs", 1, 2, album_id="c1c1c1")
        service = _service(tmp_path)
        service.replay_album(AlbumId("c1c1c1"))
        await service.run_once()
        service.stop()
        await service.run_once()
        library = _library(tmp_path, service)
        library.remove(AlbumId("c1c1c1"), blocked=service.active_backing_locators())
        assert not (tmp_path / "programs" / locator).exists()


class TestRemoveRacesPendingSwitch:
    """``remove`` must refuse an album a posted-but-unapplied switch will play.

    ``replay_album`` posts a switch to the single writer; until the writer
    applies it the channel's source is still the old one. A remove landing in
    that gap would delete the directory the switch is about to play.
    """

    async def test_album_of_a_pending_switch_is_protected(self, tmp_path: Path) -> None:
        locator = seed_album(tmp_path / "programs", 1, 2, album_id="c1c1c1")
        service = _service(tmp_path)
        service.replay_album(AlbumId("c1c1c1"))  # posted, writer has not run
        assert service.active_backing_locators() == frozenset({locator})

    async def test_remove_is_refused_before_the_switch_is_applied(
        self, tmp_path: Path
    ) -> None:
        locator = seed_album(tmp_path / "programs", 1, 2, album_id="c1c1c1")
        service = _service(tmp_path)
        service.replay_album(AlbumId("c1c1c1"))
        library = _library(tmp_path, service)
        with pytest.raises(ValueError, match="is playing"):
            library.remove(AlbumId("c1c1c1"), blocked=service.active_backing_locators())
        assert (tmp_path / "programs" / locator).exists()

    async def test_queued_stop_keeps_the_playing_album_protected_until_applied(
        self, tmp_path: Path
    ) -> None:
        locator = seed_album(tmp_path / "programs", 1, 2, album_id="c1c1c1")
        service = _service(tmp_path)
        service.replay_album(AlbumId("c1c1c1"))
        await service.run_once()
        service.stop()  # a queued stop frees nothing until applied
        assert service.active_backing_locators() == frozenset({locator})
        await service.run_once()
        assert service.active_backing_locators() == frozenset()

    async def test_protection_ends_once_the_pending_switch_is_stopped(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path / "programs", 1, 2, album_id="c1c1c1")
        service = _service(tmp_path)
        service.replay_album(AlbumId("c1c1c1"))
        service.stop()
        await service.run_once()
        await service.run_once()
        assert service.active_backing_locators() == frozenset()


class TestPlaybackThatRanOut:
    """A cursor emptied because its albums vanished is off, like a stopped one."""

    async def _ran_out(self, tmp_path: Path) -> tuple[ProgramService, str]:
        """Play an album, delete it underneath, and advance past the last pick."""
        locator = seed_album(tmp_path / "programs", 1, 2, album_id="d1d1d1")
        service = _service(tmp_path)
        service.replay_album(AlbumId("d1d1d1"))
        await service.run_once()
        shutil.rmtree(tmp_path / "programs" / locator)
        cue = service._channel.source.cue
        assert cue is not None
        service._channel.post(
            Rotate(cue, service._suspension)
        )  # the loop's end-of-part advance
        await service.run_once()
        return service, locator

    async def test_its_albums_are_not_protected_from_removal(
        self, tmp_path: Path
    ) -> None:
        service, _ = await self._ran_out(tmp_path)
        assert service.active_backing_locators() == frozenset()

    async def test_pause_is_refused_as_nothing_plays(self, tmp_path: Path) -> None:
        service, _ = await self._ran_out(tmp_path)
        assert service.pause() is False

    async def test_resume_is_refused_as_nothing_plays(self, tmp_path: Path) -> None:
        service, _ = await self._ran_out(tmp_path)
        assert service.resume() is False


class TestConcurrentNameReservation:
    """A curated name an in-flight ``music new`` holds blocks a colliding mint.

    ``music new --name X`` holds X in the catalog's shared reservations across
    its multi-second generation await, before X is catalogued. A concurrent
    ``music on --name X`` shares that catalog, so its binder sees the hold and
    auto-suffixes rather than minting a second album also named X -- which would
    break the ``by_name`` 0-or-1 invariant. The hold releases on the
    reservation's context exit, whether the ``new`` succeeded or failed.
    """

    async def test_in_flight_new_name_forces_the_binder_to_suffix(
        self, tmp_path: Path
    ) -> None:
        async with _running(tmp_path) as (service, _):
            library = _library(tmp_path, service)
            with library.reserve("pads", "focus"):
                service.create(
                    StartRequest(
                        style="techno", vibe="calm", name="focus", prompts=_ONE
                    )
                )
                names = {a.manifest.tags.name for a in service.catalog_albums()}
            assert service.catalog.by_name("focus") is None  # by_name stays 0-or-1
        assert ("focus" in names, "focus1" in names) == (False, True)

    async def test_released_reservation_frees_the_name_for_a_later_mint(
        self, tmp_path: Path
    ) -> None:
        async with _running(tmp_path) as (service, _):
            library = _library(tmp_path, service)
            with library.reserve("pads", "focus"):
                pass  # an aborted/failed ``new`` releases the hold on context exit
            service.create(
                StartRequest(style="techno", vibe="calm", name="focus", prompts=_ONE)
            )
            names = {a.manifest.tags.name for a in service.catalog_albums()}
        assert names == {"focus"}  # the freed name is minted unsuffixed
