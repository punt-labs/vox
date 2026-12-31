"""SynthesisBackend -- the provider, key, cache and telemetry a synthesis uses.

``SynthesisPipeline`` decides the order of a request: cache first, then the
environment lock, then the provider, then the store. The concrete pieces it
orders -- the provider registry, the per-call key variable, the on-disk cache
and the usage span -- live here, so the pipeline names none of them and a
test can hand it a stand-in for any one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.core import usage
from punt_vox.daemon._audio import MP3Assembly
from punt_vox.daemon.api_key_env import ApiKeyEnv
from punt_vox.daemon.providers import get_provider
from punt_vox.daemon.synthesis_cache import SynthesisCache

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from pathlib import Path

    from punt_vox.core.types.provider_protocols import (
        AudioRequest,
        AudioResult,
        SynthesisSpec,
        TTSProvider,
    )

__all__ = ["SynthesisBackend"]


@final
class SynthesisBackend:
    """Build each concrete collaborator a synthesis request needs."""

    __slots__ = ()

    @staticmethod
    def provider(name: str, model: str | None) -> TTSProvider:
        """Return the named provider, built with ``model`` when one is set.

        ``model`` is ``None`` when the request names no model, so the provider
        uses its own default.
        """
        return get_provider(name, model=model)

    @staticmethod
    def synthesize(
        provider: TTSProvider, request: AudioRequest, path: Path
    ) -> AudioResult:
        """Speak ``request`` into ``path``, and pad the end for playback."""
        result = provider.synthesize(request, path)
        MP3Assembly(path).export_padded(path)
        return result

    @staticmethod
    def key_scope(name: str, api_key: str | None) -> ApiKeyEnv:
        """Return the scope that holds a caller's key for provider ``name``.

        ``api_key`` is ``None`` when the caller sent no key of its own; the
        scope then leaves the environment alone.
        """
        return ApiKeyEnv(name, api_key)

    @staticmethod
    def cache(
        normalized: str,
        spec: SynthesisSpec,
        chars_in: int,
        vibe_tags: str | None,  # None means no cue affects provider audio.
    ) -> SynthesisCache:
        """Return the cache entry for one request's audio-affecting settings."""
        return SynthesisCache.for_request(
            normalized, spec, chars_in, vibe_tags=vibe_tags
        )

    @staticmethod
    def span(provider: str, text: str, *, cached: bool) -> AbstractContextManager[None]:
        """Return the usage span for one daemon synthesis of ``text``."""
        return usage.span("daemon", provider, text=text, cached=cached)

    @staticmethod
    def direct_result(rc: int | None) -> int | None:
        """Record a direct play's exit code on the open span and return it.

        ``rc`` is ``None`` when the provider declined to play directly; that is
        not a failure.
        """
        return usage.direct_result(rc)
