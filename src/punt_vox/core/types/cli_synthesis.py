"""The voice settings the speech and recording CLI verbs share."""

from __future__ import annotations

from dataclasses import dataclass

from punt_vox.core.types.synthesis import SynthesisSpec

__all__ = ["VoiceSettings"]


@dataclass(frozen=True, slots=True)
class VoiceSettings:
    """The voice options one ``vox say`` or ``vox rec new`` call was given."""

    voice: str | None  # Unset inherits the session or provider voice.
    language: str | None  # Unset leaves language selection to the provider.
    rate: int
    provider: str | None  # Unset inherits the session provider.
    model: str | None  # Unset inherits the session or provider model.
    stability: float | None  # Unset leaves the provider's stability unchanged.
    similarity: float | None  # Unset leaves the provider's similarity unchanged.
    style: float | None  # Unset leaves the provider's style unchanged.
    speaker_boost: bool | None  # Unset leaves the provider's speaker boost.

    def spec(self, api_key: str | None) -> SynthesisSpec:
        """Return the unvalidated synthesis spec these settings ask for.

        *api_key* is absent when the call uses the provider's configured key.
        """
        return SynthesisSpec(
            voice=self.voice,
            language=self.language,
            rate=self.rate,
            provider=self.provider,
            model=self.model,
            stability=self.stability,
            similarity=self.similarity,
            style=self.style,
            speaker_boost=self.speaker_boost,
            api_key=api_key,
        )
