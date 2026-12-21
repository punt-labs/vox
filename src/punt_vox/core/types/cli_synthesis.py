"""The voice settings the speech and recording CLI verbs share."""

from __future__ import annotations

from dataclasses import dataclass

from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_tuning import VoiceTuning

__all__ = ["VoiceSettings"]


@dataclass(frozen=True, slots=True)
class VoiceSettings:
    """The voice options one ``vox say`` or ``vox rec new`` call was given."""

    voice: str | None  # Unset inherits the session or provider voice.
    language: str | None  # Unset leaves language selection to the provider.
    rate: int
    provider: str | None  # Unset inherits the session provider.
    model: str | None  # Unset inherits the session or provider model.
    tuning: VoiceTuning  # An unset setting leaves the provider's own value.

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
            tuning=self.tuning,
            api_key=api_key,
        )
