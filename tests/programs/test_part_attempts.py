"""Tests for one part's attempts: three tries, every failure counted, outcome kept."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.programs.creation.part_attempts import ATTEMPTS, PartAttempts
from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrackError
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.producer_errors import (
    ProducerTransientError,
    ProducerUnavailableError,
)
from punt_vox.daemon.wire_text import SafeText

from .audio_files import SilentProducer
from .conftest import FakeSleeper
from .creation_fakes import (
    FaultyRecordStore,
    ScriptedProducer,
    album_request,
    always_transient,
    refused,
    unavailable,
)

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.creation import AlbumRequest
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.producer import Producer
    from punt_vox.daemon.programs.store import PartStore


def _entry(request: AlbumRequest, index: int) -> PartEntry:
    (entry,) = (e for e in request.store.manifest().parts if e.index == index)
    return entry


async def _make(
    tmp_path: Path, producer: Producer, sleeper: FakeSleeper | None = None
) -> AlbumRequest:
    request = album_request(tmp_path)
    attempts = PartAttempts(
        producer, sleeper or FakeSleeper(), request.store, SafeText.scrub
    )
    await attempts.make(request.specs_for((1,))[0])
    return request


class TestFinishedPart:
    async def test_is_written_ready_with_its_prompt(self, tmp_path: Path) -> None:
        request = await _make(tmp_path, ScriptedProducer(lambda _i, _c: None))
        entry = _entry(request, 1)
        assert (entry.status, entry.prompt) == (
            PartStatus.READY,
            request.specs_for((1,))[0].prompt,
        )

    async def test_is_written_with_its_measured_length(self, tmp_path: Path) -> None:
        request = await _make(tmp_path, SilentProducer(ms=2_000))
        length = _entry(request, 1).duration_ms
        assert length == pytest.approx(2_000, abs=60)

    async def test_a_length_that_cannot_be_read_is_logged_and_left_out(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        request = await _make(tmp_path, ScriptedProducer(lambda _i, _c: None))
        assert _entry(request, 1).duration_ms is None
        assert "no length recorded for 001.mp3" in caplog.text

    async def test_two_transient_failures_then_success_is_ready(
        self, tmp_path: Path
    ) -> None:
        def script(_index: int, call: int) -> Exception | None:
            return ProducerTransientError("503") if call < ATTEMPTS else None

        request = await _make(tmp_path, ScriptedProducer(script))
        assert _entry(request, 1).status is PartStatus.READY


class TestFailedPart:
    async def test_three_transient_failures_leave_the_part_unmade(
        self, tmp_path: Path
    ) -> None:
        request = await _make(tmp_path, ScriptedProducer(always_transient(1)))
        assert request.store.manifest().parts == ()

    async def test_exactly_three_requests_are_sent(self, tmp_path: Path) -> None:
        producer = ScriptedProducer(always_transient(1))
        await _make(tmp_path, producer)
        assert (producer.calls[1], ATTEMPTS) == (3, 3)

    async def test_waits_double_between_attempts(self, tmp_path: Path) -> None:
        sleeper = FakeSleeper()
        await _make(tmp_path, ScriptedProducer(always_transient(1)), sleeper)
        assert sleeper.sleeps == [2.0, 4.0]

    async def test_a_refusal_fails_at_once(self, tmp_path: Path) -> None:
        producer = ScriptedProducer(refused(1))
        request = await _make(tmp_path, producer)
        assert (producer.calls[1], _entry(request, 1).reason) == (1, "bad_prompt")

    async def test_an_unexpected_error_is_recorded_not_lost(
        self, tmp_path: Path
    ) -> None:
        def script(_index: int, _call: int) -> Exception | None:
            return RuntimeError("bug")

        request = await _make(tmp_path, ScriptedProducer(script))
        assert _entry(request, 1).status is PartStatus.FAILED

    async def test_an_unexpected_failure_names_its_type(self, tmp_path: Path) -> None:
        def script(_index: int, _call: int) -> Exception | None:
            return KeyError("voice")

        request = await _make(tmp_path, ScriptedProducer(script))
        assert _entry(request, 1).reason == "KeyError: 'voice'"

    async def test_a_failed_attempt_is_logged_as_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO)
        await _make(tmp_path, ScriptedProducer(always_transient(1)))
        attempts = [r for r in caplog.records if "attempt" in r.getMessage()]
        assert {r.levelno for r in attempts} == {logging.WARNING}

    async def test_failed_part_keeps_its_prompt(self, tmp_path: Path) -> None:
        request = await _make(tmp_path, ScriptedProducer(refused(1)))
        assert _entry(request, 1).prompt == request.specs_for((1,))[0].prompt

    async def test_failed_part_is_never_playable(self, tmp_path: Path) -> None:
        request = await _make(tmp_path, ScriptedProducer(refused(1)))
        assert request.store.ready_parts() == ()


class TestUnmadePart:
    async def test_exhausted_retries_report_why_the_part_was_left(
        self, tmp_path: Path
    ) -> None:
        request = album_request(tmp_path)
        attempts = PartAttempts(
            ScriptedProducer(always_transient(1)),
            FakeSleeper(),
            request.store,
            SafeText.scrub,
        )
        assert (
            await attempts.make(request.specs_for((1,))[0]) == "429 Too Many Requests"
        )

    async def test_a_halted_creation_sends_no_further_request(
        self, tmp_path: Path
    ) -> None:
        request = album_request(tmp_path)
        producer = ScriptedProducer(always_transient(1))
        attempts = PartAttempts(producer, FakeSleeper(), request.store, SafeText.scrub)
        reason = await attempts.make(
            request.specs_for((1,))[0], lambda: "invalid api key"
        )
        assert (reason, producer.calls[1], request.store.manifest().parts) == (
            "invalid api key",
            1,
            (),
        )

    async def test_a_settled_part_reports_nothing(self, tmp_path: Path) -> None:
        request = album_request(tmp_path)
        attempts = PartAttempts(
            ScriptedProducer(lambda _i, _c: None),
            FakeSleeper(),
            request.store,
            SafeText.scrub,
        )
        assert await attempts.make(request.specs_for((1,))[0]) is None


class TestUnavailableProvider:
    """A rejected key or an empty plan fails every track: no retry, no verdict."""

    async def test_it_is_raised_after_one_request(self, tmp_path: Path) -> None:
        request = album_request(tmp_path)
        producer = ScriptedProducer(unavailable)
        attempts = PartAttempts(producer, FakeSleeper(), request.store, SafeText.scrub)
        with pytest.raises(ProducerUnavailableError, match="401"):
            await attempts.make(request.specs_for((1,))[0])
        assert (producer.calls[1], request.store.manifest().parts) == (1, ())


class TestUnrecordedPart:
    async def test_the_write_error_shown_to_clients_names_no_host_path(
        self, tmp_path: Path
    ) -> None:
        request = album_request(tmp_path)
        store = FaultyRecordStore(request.store, 1, message="/home/jim/music/m.json")
        attempts = PartAttempts(
            ScriptedProducer(lambda _i, _c: None),
            FakeSleeper(),
            store,
            SafeText.scrub,
        )
        with pytest.raises(UnrecordedTrackError) as caught:
            await attempts.make(request.specs_for((1,))[0])
        assert "/home/jim" not in caught.value.track.describe()

    async def test_a_host_path_with_a_space_leaks_no_part_of_itself(
        self, tmp_path: Path
    ) -> None:
        request = album_request(tmp_path)
        store = FaultyRecordStore(
            request.store, 1, filename="/home/jim/my secret music/m.json"
        )
        attempts = PartAttempts(
            ScriptedProducer(lambda _i, _c: None),
            FakeSleeper(),
            store,
            SafeText.scrub,
        )
        with pytest.raises(UnrecordedTrackError) as caught:
            await attempts.make(request.specs_for((1,))[0])
        reply = caught.value.track.describe()
        assert [word for word in ("jim", "secret", "music") if word in reply] == []

    async def test_a_second_filename_leaks_no_part_of_itself(
        self, tmp_path: Path
    ) -> None:
        request = album_request(tmp_path)
        store = FaultyRecordStore(
            request.store,
            1,
            filename="/srv/a b/m.json.tmp",
            filename2="/srv/a b/m.json",
        )
        reply = await _unrecorded_reply(request, store)
        assert "/srv" not in reply

    async def test_a_message_naming_the_album_root_with_a_space_leaks_it(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "my music"
        request = album_request(root)
        album = request.store.write_target(1).parent
        store = FaultyRecordStore(
            request.store, 1, raises=ValueError(f"bad manifest in {album}/m.json")
        )
        reply = await _unrecorded_reply(request, store)
        assert [w for w in ("my", "music", tmp_path.name) if w in reply] == []


async def _unrecorded_reply(request: AlbumRequest, store: PartStore) -> str:
    """Return the text a client reads about a track that could not be written."""
    attempts = PartAttempts(
        ScriptedProducer(lambda _i, _c: None), FakeSleeper(), store, SafeText.scrub
    )
    with pytest.raises(UnrecordedTrackError) as caught:
        await attempts.make(request.specs_for((1,))[0])
    return caught.value.track.describe()
