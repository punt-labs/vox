"""Anonymous cache lookup and billing-isolation boundaries."""

import asyncio
import hashlib
import json
import shutil
import tempfile
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import BinaryIO
from unittest.mock import patch

import pytest

from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.daemon.outcome_discard import OutcomeDiscard
from punt_vox.daemon.quip_cache import CacheKey
from punt_vox.daemon.synthesis_cache import SynthesisCache
from punt_vox.daemon.synthesis_result import SynthesisOutcome


@pytest.mark.parametrize("fails", [False, True])
async def test_cancelled_cache_store_keeps_audio_until_worker_finishes(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, *, fails: bool
) -> None:
    source = tmp_path / "output.mp3"
    source.write_bytes(b"audio")
    output = SynthesisOutcome(source, False)
    lookup = SynthesisCache(
        CacheKey("hello", SynthesisSpec(voice="", provider="openai")),
        SynthesisSpec(),
        5,
    )
    loop = asyncio.get_running_loop()
    started, discarded = asyncio.Event(), asyncio.Event()
    resume = threading.Event()
    discard_after = OutcomeDiscard.__call__

    def delayed_put(_key: CacheKey, path: Path) -> Path:
        loop.call_soon_threadsafe(started.set)
        assert resume.wait(5), "cache store did not resume"
        assert path.read_bytes() == b"audio"
        if fails:
            raise OSError("cache write denied")
        return path

    def discard_output(discard: OutcomeDiscard, work: asyncio.Future[Path]) -> None:
        discard_after(discard, work)
        discarded.set()

    with (
        patch("punt_vox.daemon.quip_cache.CacheKey.store", delayed_put),
        patch.object(OutcomeDiscard, "__call__", discard_output),
    ):
        store = asyncio.create_task(lookup.store(output))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            store.cancel()
            with pytest.raises(asyncio.CancelledError):
                await store
            assert source.exists()
        finally:
            resume.set()
        await asyncio.wait_for(discarded.wait(), timeout=5)
    assert not source.exists()
    assert (
        "Abandoned cache write failed: OSError: cache write denied" in caplog.text
    ) is fails


@pytest.mark.parametrize("result", ["success", "error", "evicted"])
async def test_cancelled_cache_copy_is_released(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, result: str
) -> None:
    cached = tmp_path / "cached.mp3"
    cached.write_bytes(b"audio")
    loop = asyncio.get_running_loop()
    started: asyncio.Future[Path] = loop.create_future()
    resume = threading.Event()
    collected: asyncio.Future[asyncio.Future[SynthesisOutcome | None]] = (
        loop.create_future()
    )
    copy = shutil.copyfileobj
    copy_cached = SynthesisCache._copy_cached  # pyright: ignore[reportPrivateUsage]
    collect = SynthesisCache._discard_unclaimed  # pyright: ignore[reportPrivateUsage]

    def wait_for_cancel(path: Path) -> None:
        loop.call_soon_threadsafe(started.set_result, path)
        if not resume.wait(timeout=5):
            raise TimeoutError("cache copy did not resume")

    def delayed_copy(source: BinaryIO, dest: BinaryIO) -> None:
        wait_for_cancel(Path(dest.name))
        if result == "error":
            raise OSError("cache copy denied")
        copy(source, dest)

    def copy_after_eviction(path: Path) -> SynthesisOutcome | None:
        if result == "evicted":
            wait_for_cancel(path)
        return copy_cached(path)

    def collect_outcome(work: asyncio.Future[SynthesisOutcome | None]) -> None:
        collect(work)
        collected.set_result(work)

    with (
        patch("punt_vox.daemon.synthesis_cache.shutil.copyfileobj", delayed_copy),
        patch.object(SynthesisCache, "_discard_unclaimed", collect_outcome),
        patch.object(SynthesisCache, "_copy_cached", copy_after_eviction),
    ):
        request = asyncio.create_task(SynthesisCache.snapshot(cached))
        try:
            in_progress = await asyncio.wait_for(started, timeout=2)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            assert in_progress.exists()
            if result == "evicted":
                cached.unlink()
        finally:
            resume.set()
        completed = await asyncio.wait_for(collected, timeout=2)

    if result == "evicted":
        assert completed.result() is None
    else:
        assert not in_progress.exists()
        assert cached.read_bytes() == b"audio"
    warnings = [
        message
        for message in caplog.messages
        if message.startswith("Abandoned cache copy failed:")
    ]
    assert warnings == (
        ["Abandoned cache copy failed: OSError: cache copy denied"]
        if result == "error"
        else []
    )


@pytest.mark.parametrize("fail_on_close", [False, True])
async def test_snapshot_errors_leave_no_temp_audio(
    tmp_path: Path, *, fail_on_close: bool
) -> None:
    cached = tmp_path / "cached.mp3"
    cached.write_bytes(b"audio")
    make_temp = tempfile.NamedTemporaryFile

    @contextmanager
    def failing_temp(*, suffix: str, delete: bool) -> Generator[object]:
        if not fail_on_close:
            raise OSError("cannot open temp audio")
        with make_temp(dir=tmp_path, suffix=suffix, delete=delete) as dest:
            yield dest
        raise OSError("cannot close temp audio")

    with (
        patch(
            "punt_vox.daemon.synthesis_cache.tempfile.NamedTemporaryFile", failing_temp
        ),
        pytest.raises(OSError, match=r"cannot (open|close) temp audio"),
    ):
        await SynthesisCache.snapshot(cached)

    assert list(tmp_path.iterdir()) == [cached]
    assert cached.read_bytes() == b"audio"


class TestSynthesisCache:
    """A lookup reads fresh state each time and never crosses billing scopes."""

    async def test_miss_then_hit(self, tmp_path: Path) -> None:
        key = CacheKey("hello", SynthesisSpec(voice="", provider="openai"))
        lookup = SynthesisCache.for_request(
            "hello", SynthesisSpec(provider="openai"), 5
        )
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            assert await lookup.outcome() is None
            path = key.path_in(tmp_path)
            path.write_bytes(b"audio")
            outcome = await lookup.outcome()
        assert outcome is not None
        try:
            assert outcome.path != path
            assert outcome.path.read_bytes() == b"audio"
            assert outcome.cached is True
        finally:
            OutcomeDiscard(outcome).now()
        assert path.read_bytes() == b"audio"

    async def test_empty_entry_is_a_miss(self, tmp_path: Path) -> None:
        key = CacheKey("hello", SynthesisSpec(voice="", provider="openai"))
        path = key.path_in(tmp_path)
        path.touch()
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            assert await SynthesisCache(key, SynthesisSpec(), 5).outcome() is None
        assert not path.exists()

    async def test_override_never_reads_cache(self) -> None:
        spec = SynthesisSpec(api_key="scoped")
        lookup = SynthesisCache(
            CacheKey("hello", SynthesisSpec(voice="", provider="openai")), spec, 5
        )
        with (
            patch("punt_vox.daemon.quip_cache.CacheKey.lookup") as get,
            patch("punt_vox.daemon.quip_cache.CacheKey.store") as put,
        ):
            assert await lookup.outcome() is None
            assert await lookup.outcome() is None
            assert await lookup.store(SynthesisOutcome(Path("unused"), False)) is None
        get.assert_not_called()
        put.assert_not_called()

    async def test_cache_error_propagates(self) -> None:
        lookup = SynthesisCache(
            CacheKey("hello", SynthesisSpec(voice="", provider="openai")),
            SynthesisSpec(),
            5,
        )
        with (
            patch(
                "punt_vox.daemon.quip_cache.CacheKey.lookup",
                side_effect=PermissionError("cache denied"),
            ),
            pytest.raises(PermissionError, match="cache denied"),
        ):
            await lookup.outcome()

    async def test_store_error_removes_output_and_propagates(
        self, tmp_path: Path
    ) -> None:
        source = tmp_path / "output.mp3"
        source.write_bytes(b"audio")
        output = SynthesisOutcome(source, False)
        lookup = SynthesisCache(
            CacheKey("hello", SynthesisSpec(voice="", provider="openai")),
            SynthesisSpec(),
            5,
        )
        denied = PermissionError("cache write denied")
        with (
            patch("punt_vox.daemon.quip_cache.CacheKey.store", side_effect=denied),
            pytest.raises(PermissionError, match="cache write denied") as raised,
        ):
            await lookup.store(output)
        assert raised.value is denied
        assert not source.exists()

    async def test_store_submission_error_removes_output_and_propagates(
        self, tmp_path: Path
    ) -> None:
        source = tmp_path / "output.mp3"
        source.write_bytes(b"audio")
        output = SynthesisOutcome(source, False)
        lookup = SynthesisCache(
            CacheKey("hello", SynthesisSpec(voice="", provider="openai")),
            SynthesisSpec(),
            5,
        )
        failure = RuntimeError("cache executor unavailable")
        with (
            patch.object(
                asyncio.get_running_loop(), "run_in_executor", side_effect=failure
            ),
            pytest.raises(RuntimeError, match="cache executor unavailable") as raised,
        ):
            await lookup.store(output)
        assert raised.value is failure
        assert not source.exists()

    async def test_store_then_lookup(self, tmp_path: Path) -> None:
        lookup = SynthesisCache.for_request(
            "hello", SynthesisSpec(provider="openai"), 5
        )
        source = tmp_path / "source.mp3"
        source.write_bytes(b"audio")
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path / "cache"):
            stored = await lookup.store(SynthesisOutcome(source, False))
            outcome = await lookup.outcome()
        assert outcome is not None
        try:
            assert outcome.path != stored
            assert outcome.path.read_bytes() == b"audio"
        finally:
            OutcomeDiscard(outcome).now()

    async def test_store_empty_source_is_a_miss(self, tmp_path: Path) -> None:
        lookup = SynthesisCache.for_request("hello", SynthesisSpec(), 5)
        source = tmp_path / "empty.mp3"
        source.touch()
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path / "cache"):
            assert await lookup.store(SynthesisOutcome(source, False)) is None
            assert await lookup.outcome() is None


class TestCacheIdentityIsEffectiveAudio:
    """A setting the provider does not apply never splits a cache entry."""

    @staticmethod
    async def _hits(
        tmp_path: Path, stored: SynthesisSpec, asked: SynthesisSpec
    ) -> bool:
        key = CacheKey("hello", stored)
        lookup = SynthesisCache.for_request("hello", asked, 5)
        with patch("punt_vox.daemon.quip_cache.CACHE_DIR", tmp_path):
            key.path_in(tmp_path).write_bytes(b"audio")
            outcome = await lookup.outcome()
        if outcome is None:
            return False
        OutcomeDiscard(outcome).now()
        return True

    @pytest.mark.parametrize("model", ["eleven_v3", "eleven_v4"])
    @pytest.mark.parametrize("rate", [70, 90, 100, 120, 250])
    async def test_a_model_without_speed_shares_one_entry_across_rates(
        self, tmp_path: Path, model: str, rate: int
    ) -> None:
        stored = SynthesisSpec(provider="elevenlabs", model=model)
        asked = SynthesisSpec(provider="elevenlabs", model=model, rate=rate)
        assert await self._hits(tmp_path, stored, asked)

    async def test_a_speed_model_keeps_distinct_rates_apart(
        self, tmp_path: Path
    ) -> None:
        slow = SynthesisSpec(provider="elevenlabs", model="eleven_flash_v2_5", rate=90)
        fast = SynthesisSpec(provider="elevenlabs", model="eleven_flash_v2_5", rate=120)
        assert not await self._hits(tmp_path, slow, fast)

    async def test_a_speed_model_shares_an_entry_between_equal_applied_rates(
        self, tmp_path: Path
    ) -> None:
        flash = "eleven_flash_v2_5"
        normal = SynthesisSpec(provider="elevenlabs", model=flash, rate=100)
        unset = SynthesisSpec(provider="elevenlabs", model=flash)
        low = SynthesisSpec(provider="elevenlabs", model=flash, rate=50)
        clamped = SynthesisSpec(provider="elevenlabs", model=flash, rate=70)
        assert await self._hits(tmp_path, unset, normal)
        assert await self._hits(tmp_path, clamped, low)

    async def test_another_provider_still_keys_on_its_rate(
        self, tmp_path: Path
    ) -> None:
        stored = SynthesisSpec(provider="openai")
        asked = SynthesisSpec(provider="openai", rate=120)
        assert not await self._hits(tmp_path, stored, asked)


def test_a_speed_model_never_replays_audio_cached_before_it_sent_speed() -> None:
    """Entries stored while ElevenLabs ignored the rate must not satisfy a lookup."""
    spec = SynthesisSpec(provider="elevenlabs", model="eleven_flash_v2_5", rate=90)
    old_payload = json.dumps(
        {
            "version": 3,
            "text": "hello",
            "voice": "",
            "provider": "elevenlabs",
            "rate": 90,
            "model": "eleven_flash_v2_5",
            "language": None,
            "tuning": asdict(spec.tuning),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    old_name = f"{hashlib.md5(old_payload, usedforsecurity=False).hexdigest()}.mp3"
    assert CacheKey("hello", spec).filename != old_name
