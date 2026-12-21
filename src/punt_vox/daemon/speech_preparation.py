"""Speech preparation -- turn request text into a provider-ready audio request."""

from __future__ import annotations

import functools
from typing import Final, Self

from punt_vox.core.types.caller_errors import CALLER_ERRORS
from punt_vox.core.types.expressive_tags import ExpressiveTags
from punt_vox.core.types.provider_protocols import (
    AudioProviderId,
    AudioRequest,
    SynthesisSpec,
)
from punt_vox.daemon.speech.normalize import SpeechText

__all__ = ["SYNTHESIS_REJECTIONS", "EmptyNormalizedTextError", "SpeechPreparation"]

# Recent texts whose normalized speech is reused; each is one request frame,
# which the server caps at 256 KiB.
_SPEECH_BODY_CACHE_SIZE: Final = 16


class EmptyNormalizedTextError(ValueError):
    """The requested model leaves no text to synthesize after normalization."""


# Errors that reject the caller's request rather than signal a daemon fault.
SYNTHESIS_REJECTIONS: Final[tuple[type[ValueError], ...]] = (
    *CALLER_ERRORS,
    EmptyNormalizedTextError,
)


class SpeechPreparation:
    """Normalize request text and gate vibe tags for the requested model."""

    __slots__ = ("_spec", "_text")
    _text: str
    _spec: SynthesisSpec

    def __new__(cls, text: str, spec: SynthesisSpec) -> Self:
        """Prepare *text* for the provider named in *spec*."""
        self = super().__new__(cls)
        self._text = text
        self._spec = spec
        return self

    @staticmethod
    def model_supports_expressive_tags(provider_name: str, model: str | None) -> bool:
        """Whether the given provider+model combo interprets bracket-style tags.

        Pure lookup: does NOT construct the provider or touch any SDK client,
        so it can run before voxd enters the env-mutation lock that the real
        synthesize path needs.
        """
        return ExpressiveTags(provider_name, model).supported()

    def audio_request(self) -> AudioRequest:
        """Normalize and validate text before preparing a provider request."""
        spec = self._spec
        body, vibe_tags = self._normalize()
        if not body:
            raise EmptyNormalizedTextError("empty text after normalization")
        provider_id = spec.provider or ""
        return AudioRequest(
            text=body,
            voice=spec.voice,
            language=spec.language,
            rate=spec.rate,
            tuning=spec.tuning,
            provider=AudioProviderId.__members__.get(provider_id),
            vibe_tags=vibe_tags,
        )

    def _normalize(
        self,
    ) -> tuple[str, str | None]:  # Cue is None when blank, unset, or unsupported.
        spec = self._spec
        expressive = SpeechPreparation.model_supports_expressive_tags(
            spec.provider or "", spec.model
        )
        body = self._speech_body(self._text, expressive=expressive)
        vibe_tags = spec.vibe_tags.strip() if expressive and spec.vibe_tags else ""
        return body, vibe_tags or None

    @staticmethod
    @functools.lru_cache(maxsize=_SPEECH_BODY_CACHE_SIZE)
    def _speech_body(raw_text: str, *, expressive: bool) -> str:
        """Normalize text once while it stays recent.

        Normalization is CPU-bound and runs on the event loop before the first
        cache read, so a burst of hits for one long text would otherwise stall
        every other request for the full pass each time.
        """
        return SpeechText.for_synthesis(raw_text, expressive=expressive)
