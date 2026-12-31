"""Tests for running creations: parts at once, order, catalog writes, independence."""

from __future__ import annotations

import asyncio
import logging
import tempfile
import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Literal
from unittest.mock import patch

import pytest
from _waiting import until

from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.creation import Creations
from punt_vox.daemon.programs.creation.creation_run import CreationRun
from punt_vox.daemon.programs.creation.part_attempts import PartAttempts
from punt_vox.daemon.programs.filesystem_store import (
    FilesystemPartStore,
    FilesystemProgramStore,
)
from punt_vox.daemon.programs.made_track import MadeTrack
from punt_vox.daemon.programs.part import Part, PartStatus
from punt_vox.daemon.programs.producer_errors import (
    ProducerBadInputError,
    ProducerTransientError,
)
from punt_vox.daemon.wire_text import SafeText

from .conftest import FakeSleeper
from .creation_fakes import (
    GatedProducer,
    ScriptedProducer,
    album_request,
    always_transient,
    faulty_record_request,
    refused,
    unavailable,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.daemon.programs.creation import AlbumRequest
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.producer import PartSpec, Producer

_ALBUM = AlbumId("a3f1c9")


def _creations(producer: Producer, parts_at_once: int = 3) -> Creations:
    settings = DaemonSettings(parts_at_once=parts_at_once)
    return Creations(
        producer, FakeSleeper(), lambda: settings.parts_at_once, SafeText.scrub
    )


def _start(
    creations: Creations, album_id: AlbumId, request: AlbumRequest
) -> tuple[int, ...]:
    return creations.start(album_id, request)


async def _settle() -> None:
    """Let every ready task run until each blocks again."""
    for _ in range(20):
        await asyncio.sleep(0)


class _CountingListener:
    """A change listener that counts its notifications."""

    def __init__(self) -> None:
        self.count = 0

    def notify_changed(self) -> None:
        self.count += 1


class TestChangeSignal:
    async def test_every_ended_track_signals_a_change(self, tmp_path: Path) -> None:
        creations = _creations(ScriptedProducer(lambda _i, _c: None))
        changes = ChangeSignal()
        listener = _CountingListener()
        changes.subscribe(listener)
        creations.attach_change_signal(changes)
        indices = _start(creations, _ALBUM, album_request(tmp_path))
        await creations.join()
        assert listener.count == len(indices)


class TestPartsAtOnce:
    async def test_three_tracks_are_made_at_a_time(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        _start(creations, _ALBUM, album_request(tmp_path))
        await _settle()
        producer.release_all()
        await creations.join()
        assert producer.max_in_flight == 3

    async def test_parallel_creations_share_one_request_limit(
        self, tmp_path: Path
    ) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        _start(creations, AlbumId("aaaaaa"), album_request(tmp_path / "a"))
        _start(creations, AlbumId("bbbbbb"), album_request(tmp_path / "b"))
        await _settle()
        producer.release_all()
        await creations.join()
        assert producer.max_in_flight == 3

    async def test_the_setting_raises_the_limit(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer, parts_at_once=5)
        _start(creations, _ALBUM, album_request(tmp_path))
        await _settle()
        producer.release_all()
        await creations.join()
        assert producer.max_in_flight == 5

    async def test_tracks_start_in_ascending_order(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        _start(creations, _ALBUM, album_request(tmp_path))
        await _settle()
        producer.release_all()
        await creations.join()
        assert producer.started == list(range(1, 13))


class TestStart:
    async def test_returns_before_any_track_is_made(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        indices = _start(creations, _ALBUM, request)
        assert (indices, request.store.ready_parts()) == (tuple(range(1, 13)), ())
        creations.shutdown()

    async def test_album_grows_to_twelve(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        producer.release_all()
        await creations.join()
        assert len(request.store.ready_parts()) == 12

    async def test_a_second_start_does_not_duplicate_tracks(
        self, tmp_path: Path
    ) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        assert _start(creations, _ALBUM, request) == ()
        creations.shutdown()


class _OneHeldProducer:
    """Keep track 1 in progress; fail track 2 for as long as ``is_down``."""

    def __init__(self) -> None:
        self.is_down = True
        self.release = asyncio.Event()
        self.titles: list[tuple[int, str]] = []

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        self.titles.append((spec.index, spec.tags.title))
        if spec.index == 1:
            await self.release.wait()
        elif spec.index == 2 and self.is_down:
            raise ProducerTransientError("429 Too Many Requests")
        target.write_bytes(b"audio")
        return Part(target.name, spec.index)


class TestNames:
    async def test_a_track_in_progress_keeps_its_name(self, tmp_path: Path) -> None:
        producer = _OneHeldProducer()
        creations = _creations(producer)
        reels = PromptSet.from_agent("production", ["reel, fiddle lead"] * 12)
        request = album_request(tmp_path, reels)
        _start(creations, _ALBUM, request)
        await until(lambda: creations.held(_ALBUM) == 1)

        producer.is_down = False
        assert _start(creations, _ALBUM, request) == (2,)
        producer.release.set()
        await creations.join()
        names = dict(producer.titles)
        assert len({name.casefold() for name in names.values()}) == 12


class TestCatalogWrites:
    async def test_the_length_is_measured_off_the_event_loop(
        self, tmp_path: Path
    ) -> None:
        threads: set[threading.Thread] = set()
        entry = MadeTrack.entry

        def spy(track: MadeTrack) -> PartEntry:
            threads.add(threading.current_thread())
            return entry(track)

        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        with patch.object(MadeTrack, "entry", spy):
            _start(creations, _ALBUM, album_request(tmp_path))
            await creations.join()
        assert threads
        assert threading.current_thread() not in threads

    async def test_a_finished_track_is_in_the_catalog_at_once(
        self, tmp_path: Path
    ) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        await _settle()
        producer.release(2)
        await until(lambda: [p.index for p in request.store.ready_parts()] == [2])
        creations.shutdown()

    async def test_each_track_keeps_its_prompt(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        producer.release_all()
        await creations.join()
        prompts = [entry.prompt for entry in request.store.manifest().parts]
        assert prompts == [
            spec.prompt for spec in request.specs_for(tuple(range(1, 13)))
        ]

    async def test_a_failed_track_leaves_the_others_playable(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(refused(4)))
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        await creations.join()
        statuses = {e.index: e.status for e in request.store.manifest().parts}
        assert (statuses[4], len(request.store.ready_parts())) == (
            PartStatus.FAILED,
            11,
        )

    async def test_an_outage_fails_nothing_and_a_later_start_makes_the_rest(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(always_transient(4)))
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        await creations.join()
        recovered = _creations(ScriptedProducer(lambda _track, _call: None))
        assert _start(recovered, _ALBUM, request) == (4,)

    async def test_a_shutdown_mid_produce_records_nothing(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        await _settle()
        creations.shutdown()
        await creations.join()
        assert request.store.manifest().parts == ()


class TestUnrecordedTracks:
    """A made track whose manifest write fails is retried, then remembered."""

    async def test_a_write_that_fails_once_is_retried(self, tmp_path: Path) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        request = faulty_record_request(tmp_path, 3, times=1)
        _start(creations, _ALBUM, request)
        await creations.join()
        assert 3 in [part.index for part in request.store.ready_parts()]

    async def test_a_track_that_cannot_be_recorded_is_remembered(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        _start(creations, _ALBUM, faulty_record_request(tmp_path, 3))
        await creations.join()
        (track,) = creations.unrecorded(_ALBUM)
        assert track.describe() == (
            "track 3 was made but not recorded: [Errno 28] No space left on device"
        )

    async def test_an_unrecordable_failure_is_remembered_with_its_reason(
        self, tmp_path: Path
    ) -> None:
        refuse = ScriptedProducer(lambda _t, _c: ProducerBadInputError("bad_prompt"))
        creations = _creations(refuse)
        _start(creations, _ALBUM, faulty_record_request(tmp_path, 2))
        await creations.join()
        (track,) = creations.unrecorded(_ALBUM)
        assert track.describe() == (
            "track 2 failed (bad_prompt) and the failure was not recorded:"
            " [Errno 28] No space left on device"
        )

    async def test_a_manifest_deleted_mid_creation_cancels_no_sibling(
        self, tmp_path: Path
    ) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        request = album_request(tmp_path)
        store = request.store
        assert isinstance(store, FilesystemPartStore)
        _start(creations, _ALBUM, request)
        await _settle()
        (store.directory / "manifest.json").unlink()
        producer.release_all()
        await creations.join()
        unrecorded = [track.index for track in creations.unrecorded(_ALBUM)]
        assert (producer.started, unrecorded) == (
            list(range(1, 13)),
            list(range(1, 13)),
        )

    async def test_a_later_start_does_not_make_it_again(self, tmp_path: Path) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        request = faulty_record_request(tmp_path, 3)
        _start(creations, _ALBUM, request)
        await creations.join()
        assert _start(creations, _ALBUM, request) == ()


class TestRestart:
    """A track made before the daemon stopped is not paid for again."""

    async def test_a_made_but_unrecorded_track_is_recorded_after_a_restart(
        self, tmp_path: Path
    ) -> None:
        first = _creations(ScriptedProducer(lambda _track, _call: None))
        _start(first, _ALBUM, faulty_record_request(tmp_path, 3))
        await first.join()
        (manifest,) = tmp_path.glob("*/manifest.json")
        producer = ScriptedProducer(lambda _track, _call: None)
        second = _creations(producer)  # a new daemon: no memory of the first
        reopened = FilesystemProgramStore(tmp_path).open(manifest.parent.name)
        request = replace(album_request(tmp_path / "scratch"), store=reopened)
        _start(second, _ALBUM, request)
        await second.join()
        assert (
            3 in producer.calls,
            3 in [p.index for p in reopened.ready_parts()],
        ) == (
            False,
            True,
        )

    async def test_recording_a_recovered_track_signals_a_change(
        self, tmp_path: Path
    ) -> None:
        first = _creations(ScriptedProducer(lambda _track, _call: None))
        _start(first, _ALBUM, faulty_record_request(tmp_path, 3))
        await first.join()
        (manifest,) = tmp_path.glob("*/manifest.json")
        second = _creations(ScriptedProducer(lambda _track, _call: None))
        changes = ChangeSignal()
        listener = _CountingListener()
        changes.subscribe(listener)
        second.attach_change_signal(changes)
        reopened = FilesystemProgramStore(tmp_path).open(manifest.parent.name)
        request = replace(album_request(tmp_path / "scratch"), store=reopened)
        _start(second, _ALBUM, request)
        # No track has been made yet: the one change is the recovered record.
        assert listener.count == 1
        await second.join()

    async def test_audio_that_cannot_be_recorded_is_not_made_again(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        request = faulty_record_request(tmp_path, 3)
        target = request.store.write_target(3)
        target.write_bytes(b"audio")
        request.specs_for((3,))[0].tags.write_to(target)
        _start(creations, _ALBUM, request)
        await creations.join()
        assert [t.index for t in creations.unrecorded(_ALBUM)] == [3]


class TestUnhandledError:
    """A bug fails only the track that raised it; the rest stay unmade."""

    async def test_only_the_raising_track_is_recorded_failed(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        request = album_request(tmp_path)
        real = PartAttempts.make

        async def make(
            self: PartAttempts, spec: PartSpec, halted: Callable[[], str | None]
        ) -> str | None:
            if spec.index == 4:
                raise RuntimeError("boom")
            return await real(self, spec, halted)

        with patch.object(PartAttempts, "make", make):
            _start(creations, _ALBUM, request)
            await creations.join()
        failed = {
            e.index: e.reason for e in request.store.manifest().parts if not e.is_ready
        }
        assert (failed, len(request.store.ready_parts())) == (
            {4: "RuntimeError: boom"},
            11,
        )

    async def test_a_creation_that_dies_leaves_tracks_unmade_not_failed(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        request = album_request(tmp_path)
        with patch.object(
            CreationRun, "run", side_effect=RuntimeError("boom"), autospec=True
        ):
            _start(creations, _ALBUM, request)
            await creations.join()
        assert (request.store.manifest().parts, creations.making()) == (
            (),
            frozenset(),
        )

    async def test_a_creation_that_dies_counts_its_tracks_unmade(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        with patch.object(
            CreationRun, "run", side_effect=RuntimeError("boom"), autospec=True
        ):
            _start(creations, _ALBUM, album_request(tmp_path))
            await creations.join()
        assert sorted(creations.unmade(_ALBUM)) == list(range(1, 13))


class TestUnmade:
    """Tracks left after an outage are counted, with the last reason."""

    async def test_an_outage_leaves_the_track_counted_with_its_reason(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(always_transient(4)))
        _start(creations, _ALBUM, album_request(tmp_path))
        await creations.join()
        assert creations.unmade(_ALBUM) == {4: "429 Too Many Requests"}

    async def test_a_later_start_clears_the_count(self, tmp_path: Path) -> None:
        creations = _creations(ScriptedProducer(always_transient(4)))
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        await creations.join()
        _start(creations, _ALBUM, request)
        assert creations.unmade(_ALBUM) == {}
        await creations.join()


class TestUnavailableProvider:
    """A rejected key stops the creation at the first answer, not after 36."""

    async def test_few_requests_are_sent_and_every_track_is_left_unmade(
        self, tmp_path: Path
    ) -> None:
        producer = ScriptedProducer(unavailable)
        creations = _creations(producer)
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        await creations.join()
        assert (
            sum(producer.calls.values()) <= 3,
            len(creations.unmade(_ALBUM)),
            request.store.manifest().parts,
        ) == (True, 12, ())

    async def test_a_later_start_makes_them_once_the_provider_answers(
        self, tmp_path: Path
    ) -> None:
        answering = False

        def script(track: int, call: int) -> Exception | None:
            return None if answering else unavailable(track, call)

        creations = _creations(ScriptedProducer(script))
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        await creations.join()
        answering = True
        _start(creations, _ALBUM, request)
        await creations.join()
        assert len(request.store.ready_parts()) == 12


class TestRepairOfUnrecordedTracks:
    """A track whose write failed is recorded on a later start, not made again."""

    async def test_a_later_start_records_it_once_storage_recovers(
        self, tmp_path: Path
    ) -> None:
        producer = ScriptedProducer(lambda _track, _call: None)
        creations = _creations(producer)
        # The write and its one retry fail; the next write succeeds.
        request = faulty_record_request(tmp_path, 3, times=2)
        _start(creations, _ALBUM, request)
        await creations.join()
        _start(creations, _ALBUM, request)
        await creations.join()
        assert (
            3 in [part.index for part in request.store.ready_parts()],
            creations.unrecorded(_ALBUM),
            producer.calls[3],
        ) == (True, (), 1)

    async def test_while_storage_is_down_it_stays_remembered_and_unmade_again(
        self, tmp_path: Path
    ) -> None:
        producer = ScriptedProducer(lambda _track, _call: None)
        creations = _creations(producer)
        request = faulty_record_request(tmp_path, 3)
        _start(creations, _ALBUM, request)
        await creations.join()
        _start(creations, _ALBUM, request)
        await creations.join()
        assert (len(creations.unrecorded(_ALBUM)), producer.calls[3]) == (1, 1)


class TestLedgerLifetime:
    """Bookkeeping lives only while an album holds a track or a lost one."""

    async def test_a_clean_creation_leaves_no_bookkeeping(self, tmp_path: Path) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        _start(creations, _ALBUM, album_request(tmp_path))
        await creations.join()
        assert creations.tracked() == frozenset()

    async def test_a_full_album_creates_no_bookkeeping(self, tmp_path: Path) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        await creations.join()
        _start(creations, _ALBUM, request)  # nothing left to make
        assert creations.tracked() == frozenset()

    async def test_an_unrecorded_track_keeps_its_album_tracked(
        self, tmp_path: Path
    ) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        _start(creations, _ALBUM, faulty_record_request(tmp_path, 3))
        await creations.join()
        assert creations.tracked() == frozenset({_ALBUM})

    async def test_a_removed_album_is_forgotten(self, tmp_path: Path) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        _start(creations, _ALBUM, faulty_record_request(tmp_path, 3))
        await creations.join()
        creations.forget(_ALBUM)
        assert creations.unrecorded(_ALBUM) == ()


class TestNoTemporaryFolder:
    async def test_the_tracks_are_left_unmade_and_made_by_the_next_creation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        producer = ScriptedProducer(lambda _track, _call: None)
        creations = _creations(producer)
        request = album_request(tmp_path)
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "gone"))
        _start(creations, _ALBUM, request)
        await creations.join()
        reason = (
            "cannot make a temporary folder: "
            "[Errno 2] No such file or directory: <path>"
        )
        assert creations.unmade(_ALBUM) == dict.fromkeys(range(1, 13), reason)
        assert request.store.manifest().failed_parts() == ()
        assert producer.calls == {}  # nothing was asked for, so nothing was paid

        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        _start(creations, _ALBUM, request)
        await creations.join()
        assert len(request.store.ready_parts()) == 12


class TestTemporaryDiskFull:
    async def test_the_tracks_are_left_unmade_and_no_more_are_paid_for(
        self, tmp_path: Path
    ) -> None:
        full = [OSError(28, "No space left on device", str(tmp_path / "001.mp3"))]
        producer = ScriptedProducer(lambda _track, _call: full[0] if full else None)
        creations = _creations(producer)
        request = album_request(tmp_path)
        _start(creations, _ALBUM, request)
        await creations.join()
        reason = (
            "cannot write a track's audio: [Errno 28] No space left on device: <path>"
        )
        assert creations.unmade(_ALBUM) == dict.fromkeys(range(1, 13), reason)
        assert request.store.manifest().failed_parts() == ()
        # Only the three asked for at once: the others would be paid for and lost too.
        assert producer.calls == {1: 1, 2: 1, 3: 1}

        full.clear()
        _start(creations, _ALBUM, request)
        await creations.join()
        assert len(request.store.ready_parts()) == 12


class TestStoreFault:
    async def test_the_other_tracks_are_still_made(self, tmp_path: Path) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        request = faulty_record_request(tmp_path, 1)
        _start(creations, _ALBUM, request)
        await creations.join()
        ready = [part.index for part in request.store.ready_parts()]
        assert ready == list(range(2, 13))

    async def test_every_index_is_released(self, tmp_path: Path) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        _start(creations, _ALBUM, faulty_record_request(tmp_path, 1, 5))
        await creations.join()
        assert creations.making() == frozenset()

    async def test_the_fault_is_logged_with_album_and_index(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        _start(creations, _ALBUM, faulty_record_request(tmp_path, 7))
        with caplog.at_level(logging.ERROR):
            await creations.join()
        messages = [
            r.getMessage() for r in caplog.records if r.levelno == logging.ERROR
        ]
        assert any("track 7" in m and _ALBUM.value in m for m in messages)

    async def test_a_failed_track_is_also_released_on_a_store_fault(
        self, tmp_path: Path
    ) -> None:
        refuse_all = ScriptedProducer(lambda _t, _c: ProducerBadInputError("refused"))
        creations = _creations(refuse_all)
        _start(creations, _ALBUM, faulty_record_request(tmp_path, *range(1, 13)))
        await creations.join()
        assert creations.making() == frozenset()


class TestShutdown:
    async def test_shutdown_releases_queued_indices(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        _start(creations, _ALBUM, album_request(tmp_path))
        await _settle()
        creations.shutdown()
        await creations.join()
        assert creations.making() == frozenset()


class TestACreationThatJustEnded:
    """Its task is over, and its done callback still waits for the event loop."""

    @pytest.mark.parametrize("wait", ["cancel", "join"])
    async def test_waiting_for_it_returns_with_its_tracks_released(
        self, tmp_path: Path, wait: str
    ) -> None:
        creations = _creations(ScriptedProducer(lambda _track, _call: None))
        gather = asyncio.gather
        calls = 0

        def counted(
            *tasks: asyncio.Task[None], return_exceptions: Literal[True]
        ) -> asyncio.Future[list[BaseException | None]]:
            # A wait that never lets the callback run would hang the test here.
            nonlocal calls
            calls += 1
            assert calls < 5, "waits for ever, and blocks the event loop"
            return gather(*tasks, return_exceptions=return_exceptions)

        async def made_after_the_wait() -> frozenset[AlbumId]:
            await (creations.cancel(_ALBUM) if wait == "cancel" else creations.join())
            return creations.making()

        with (
            patch.object(
                CreationRun, "run", side_effect=RuntimeError("boom"), autospec=True
            ),
            patch.object(asyncio, "gather", counted),
        ):
            _start(creations, _ALBUM, album_request(tmp_path))
            # The new task runs right behind the creation's, ahead of its callback.
            making = await asyncio.create_task(made_after_the_wait())

        assert making == frozenset()


class TestIndependence:
    async def test_two_albums_are_made_in_parallel(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        first, second = AlbumId("aaaaaa"), AlbumId("bbbbbb")
        _start(creations, first, album_request(tmp_path / "a"))
        _start(creations, second, album_request(tmp_path / "b"))
        await _settle()
        running = (producer.in_flight, creations.making())
        creations.shutdown()
        # Both are under way, and together they make three tracks at a time.
        assert running == (3, frozenset({first, second}))

    async def test_making_names_albums_being_made(self, tmp_path: Path) -> None:
        producer = GatedProducer()
        creations = _creations(producer)
        _start(creations, _ALBUM, album_request(tmp_path))
        held = creations.making()
        producer.release_all()
        await creations.join()
        assert (held, creations.making()) == (frozenset({_ALBUM}), frozenset())
