"""Synthesis pipeline -- TTS provider orchestration, caching, and direct play."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import nullcontext
from functools import partial
from typing import TYPE_CHECKING, Protocol, Self

from punt_vox.core.types.provider_protocols import SynthesisSpec, TTSProvider
from punt_vox.daemon.call_line import CallDroppedError
from punt_vox.daemon.direct_play import DirectPlayInvocation, DirectPlayResult
from punt_vox.daemon.speech_preparation import SYNTHESIS_REJECTIONS, SpeechPreparation
from punt_vox.daemon.synthesis_result import SynthesisOutcome
from punt_vox.daemon.temp_synthesis import synthesize_to_temp

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from pathlib import Path

    from punt_vox.core.types.direct_play import KeyScope
    from punt_vox.core.types.provider_protocols import AudioRequest, AudioResult
    from punt_vox.daemon.call_line import Admission
    from punt_vox.daemon.playback_result import PlaybackResult

__all__ = [
    "LOCAL_PROVIDERS",
    "SynthesisPipeline",
]

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Providers that synthesize audio directly to the default device. Cloud
# providers are skipped entirely so we don't pay for provider construction
# only to discover they don't implement play_directly.
LOCAL_PROVIDERS: frozenset[str] = frozenset({"espeak", "say"})


# ---------------------------------------------------------------------------
# Ports: what the pipeline asks of the concrete pieces it orders
# ---------------------------------------------------------------------------


class _CacheEntry(Protocol):
    """One request's cache entry: a hit to reuse, or a fresh result to keep."""

    async def outcome(self) -> SynthesisOutcome | None:
        """Return reusable audio, or None on a miss or credential override."""
        ...

    async def store(self, output: SynthesisOutcome) -> Path | None:
        """Keep ``output`` for later requests; None when it was not kept."""
        ...


class _SynthesisBackend(Protocol):
    """The provider, key scope, cache and usage span a synthesis runs through."""

    def provider(self, name: str, model: str | None) -> TTSProvider:
        """Return the named provider; a None model means its default."""
        ...

    def synthesize(
        self, provider: TTSProvider, request: AudioRequest, path: Path
    ) -> AudioResult:
        """Speak ``request`` into ``path``, and pad the end for playback."""
        ...

    def key_scope(self, name: str, api_key: str | None) -> KeyScope:
        """Return the scope holding a caller's key; None leaves the env alone."""
        ...

    def cache(
        self,
        normalized: str,
        spec: SynthesisSpec,
        chars_in: int,
        vibe_tags: str | None,  # None means no cue affects provider audio.
    ) -> _CacheEntry:
        """Return the cache entry for one request's audio-affecting settings."""
        ...

    def span(
        self, provider: str, text: str, *, cached: bool
    ) -> AbstractContextManager[None]:
        """Return the usage span for one synthesis of ``text``."""
        ...

    def direct_result(self, rc: int | None) -> int | None:
        """Record a direct play's exit code (None: it declined) and return it."""
        ...


# ---------------------------------------------------------------------------
# SynthesisPipeline
# ---------------------------------------------------------------------------


class SynthesisPipeline:
    """Coordinate TTS synthesis, caching, and direct-play dispatch."""

    __slots__ = ("_backend", "_discards", "_env_lock", "_playback_mutex")

    _backend: _SynthesisBackend
    _discards: Callable[[Path], Callable[[asyncio.Future[AudioResult]], object]]
    _env_lock: asyncio.Lock
    _playback_mutex: asyncio.Lock

    def __new__(
        cls,
        *,
        backend: _SynthesisBackend,
        playback_mutex: asyncio.Lock,
        discards: Callable[[Path], Callable[[asyncio.Future[AudioResult]], object]],
    ) -> Self:
        """Create a synthesis pipeline.

        *backend* supplies the provider, key scope, cache and usage span.
        *discards* builds the callback that removes a cancelled request's output
        once its worker thread finishes.
        """
        self = super().__new__(cls)
        self._backend = backend
        self._discards = discards
        self._env_lock = asyncio.Lock()
        self._playback_mutex = playback_mutex
        return self

    @property
    def env_lock(self) -> asyncio.Lock:
        """Return the lock held while a caller's API key is in the environment."""
        return self._env_lock

    # -- Instance methods --------------------------------------------------

    async def synthesize_to_file(
        self,
        text: str,
        spec: SynthesisSpec,
    ) -> SynthesisOutcome:
        """Synthesize to a file, raising on failure; report cache reuse separately.

        Handles API key injection, provider construction, and caching. Per-call
        credentials bypass lookup and store for billing isolation.
        """
        name = spec.provider or ""
        request = SpeechPreparation(text, spec).audio_request()

        # Anonymous cache only; credentials are deliberately excluded from identity.
        backend = self._backend
        lookup = backend.cache(request.text, spec, len(text), request.vibe_tags)
        if (cached := await lookup.outcome()) is not None:
            with backend.span(name, text, cached=True):
                return cached

        # Serialize env mutation + synthesis to avoid concurrent os.environ races.
        async with self._env_lock:
            cached = await lookup.outcome()
            with backend.span(name, text, cached=cached is not None):
                if cached is not None:
                    return cached
                with backend.key_scope(name, spec.api_key).applied():
                    speak = partial(
                        backend.synthesize, backend.provider(name, spec.model)
                    )
                    path = await synthesize_to_temp(
                        speak, request, len(text), self._discards
                    )
                    outcome = SynthesisOutcome(path=path, cached=False)
                    # ``store`` removes the audio itself when it fails or is cancelled.
                    suffix = ", cached" if await lookup.store(outcome) else ""
                    logger.info("synthesized %d chars%s", len(text), suffix)
                    return outcome

    async def try_direct_play(
        self,
        text: str,
        spec: SynthesisSpec,
        *,
        admission: Admission,
        record_result: Callable[[PlaybackResult], object],
    ) -> int | Exception | None:
        """Attempt direct-to-device playback via the provider.

        Returns one of:
          * an ``int`` exit code (0 on success) when ``play_directly`` ran,
          * ``None`` when the provider opts out of direct play, or
          * a :class:`CallDroppedError` when a call overtook the request while it
            waited for the output, so nothing played, or
          * an ``Exception`` instance when provider construction or playback
            raised. The caller is responsible for translating the exception
            into a websocket error response.

        The ``_env_lock`` is only acquired when an API key needs to be
        injected. Local providers (espeak, say) take a fast path with no
        cross-request blocking. Audio playback never holds the lock.
        """
        provider_name = spec.provider or ""
        backend = self._backend

        def _factory() -> TTSProvider:
            return backend.provider(provider_name, spec.model)

        start = time.monotonic()
        try:
            request = SpeechPreparation(text, spec).audio_request()
            with backend.span(provider_name, text, cached=False):
                invocation = DirectPlayInvocation(
                    backend.key_scope(provider_name, spec.api_key),
                    _factory,
                    request,
                )
                rc = backend.direct_result(
                    await self._run_direct_play(invocation, admission)
                )
        except Exception as exc:
            if not isinstance(exc, (*SYNTHESIS_REJECTIONS, CallDroppedError)):
                logger.exception("Direct-play raised")
            return exc

        if rc is None:
            return None

        DirectPlayResult(
            provider=provider_name,
            chars=len(text),
            elapsed=time.monotonic() - start,
            rc=rc,
        ).publish(record_result)
        return rc

    async def _run_direct_play(
        self, invocation: DirectPlayInvocation, admission: Admission
    ) -> int | None:
        """Run ``play_directly`` under the playback mutex.

        The ``_env_lock`` is added only when an API key must be injected into the
        environment; local providers take the fast, single-mutex path. The
        ``_playback_mutex`` serializes audible output across every path -- the
        queue consumer holds it too -- so two hooks firing at once cannot overlap
        even though direct play bypasses the queue.
        """
        # Asked before the waits too: a request admitted just before a call must
        # not queue behind the whole call for a turn it will be refused.
        if admission.declined("speech direct play"):
            raise CallDroppedError
        env_guard: asyncio.Lock | nullcontext[None] = nullcontext()
        if invocation.key_env.injects:
            env_guard = self._env_lock
        async with env_guard, self._playback_mutex:
            if admission.declined("speech direct play"):
                raise CallDroppedError
            return await asyncio.to_thread(invocation.run)
