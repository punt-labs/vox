"""Anonymous synthesis cache lookup with per-call billing isolation."""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Self

from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.daemon.escaped_error import EscapedError
from punt_vox.daemon.outcome_discard import OutcomeDiscard
from punt_vox.daemon.quip_cache import CacheKey, cache_get, cache_put
from punt_vox.daemon.synthesis_result import SynthesisOutcome

logger = logging.getLogger(__name__)


class SynthesisCache:
    """Bind a request's cache identity and billing scope for lookup and storage."""

    __slots__ = ("_anonymous", "_chars_in", "_key")

    _anonymous: bool
    _chars_in: int
    _key: CacheKey

    def __new__(cls, key: CacheKey, spec: SynthesisSpec, chars_in: int) -> Self:
        """Create a lookup without reading the cache or retaining credentials."""
        self = super().__new__(cls)
        self._key = key
        self._anonymous = spec.api_key is None
        self._chars_in = chars_in
        return self

    @classmethod
    def for_request(
        cls,
        normalized: str,
        spec: SynthesisSpec,
        chars_in: int,
        *,
        vibe_tags: str | None = None,  # None means no cue affects provider audio.
    ) -> Self:
        """Build the anonymous identity from all audio-affecting settings."""
        key = CacheKey(
            normalized,
            spec.voice or "",
            spec.provider or "",
            rate=spec.rate,
            model=spec.model,
            language=spec.language,
            stability=spec.stability,
            similarity=spec.similarity,
            style=spec.style,
            speaker_boost=spec.speaker_boost,
            vibe_tags=vibe_tags,
        )
        return cls(key, spec, chars_in)

    async def store(self, output: SynthesisOutcome) -> Path | None:
        """Store anonymous audio; discard the output if the store cannot finish."""
        if not self._anonymous:
            return None
        work = asyncio.create_task(asyncio.to_thread(cache_put, self._key, output.path))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            work.add_done_callback(OutcomeDiscard(output, operation="cache write"))
            raise
        except Exception:
            OutcomeDiscard(output).now()
            raise

    async def outcome(self) -> SynthesisOutcome | None:
        """Return reusable audio, or None for a miss or credential override."""
        if not self._anonymous:
            return None
        cached = await asyncio.to_thread(cache_get, self._key)
        if cached is None or (outcome := await self.snapshot(cached)) is None:
            return None
        logger.info(
            "served %d chars from cache",
            self._chars_in,
        )
        return outcome

    @classmethod
    async def snapshot(cls, cached_path: Path) -> SynthesisOutcome | None:
        """Copy a cache hit to consumer-owned temp audio, off the event loop.

        Return ``None`` when the entry was evicted before it could be opened: a
        miss, not a fault. A cancelled caller cannot stop the worker thread, so
        the copy it finishes is removed once it is done.
        """
        work = asyncio.get_running_loop().run_in_executor(
            None, cls._copy_cached, cached_path
        )
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            work.add_done_callback(cls._discard_unclaimed)
            raise

    @staticmethod
    def _copy_cached(cached_path: Path) -> SynthesisOutcome | None:
        """Snapshot a cache hit, or treat eviction before open as a miss."""
        try:
            source = cached_path.open("rb")
        except FileNotFoundError:
            return None
        outcome = None
        try:
            with (
                source,
                tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as dest,
            ):
                outcome = SynthesisOutcome(path=Path(dest.name), cached=True)
                shutil.copyfileobj(source, dest)
        except BaseException:
            if outcome is not None:
                OutcomeDiscard(outcome).now()
            raise
        return outcome

    @staticmethod
    def _discard_unclaimed(work: asyncio.Future[SynthesisOutcome | None]) -> None:
        """Collect the result of a cache copy whose requester was cancelled."""
        if work.cancelled():
            return
        if (exc := work.exception()) is not None:
            logger.warning("Abandoned cache copy failed: %s", EscapedError(exc))
        elif (outcome := work.result()) is not None:
            OutcomeDiscard(outcome).now()
