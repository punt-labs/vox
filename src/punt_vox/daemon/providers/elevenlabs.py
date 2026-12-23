"""ElevenLabs TTS provider."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self, override

from punt_vox.core.types.caller_errors import ProviderConfigError
from punt_vox.core.types.elevenlabs_speed import ElevenLabsSpeed
from punt_vox.core.types.expressive_tags import ExpressiveTags
from punt_vox.core.types.provider_protocols import (
    AudioProviderId,
    AudioRequest,
    AudioResult,
    HealthCheck,
    TTSProvider,
)
from punt_vox.daemon.output import OutputResolver
from punt_vox.daemon.providers.chunked import ChunkedSynthesis
from punt_vox.daemon.providers.elevenlabs_catalog import ElevenLabsCatalog
from punt_vox.daemon.providers.elevenlabs_client import ElevenLabsClient, VoiceSettings
from punt_vox.daemon.speech.normalize import strip_vibe_tags

if TYPE_CHECKING:
    from punt_vox.daemon.providers.elevenlabs_client import ElevenLabs

logger = logging.getLogger(__name__)

__all__ = ["ElevenLabsProvider"]

# Default model. State (or an explicit ``model=`` kwarg) is the sole
# authority: no environment variable may substitute a model for the one
# the user's state names. ExpressiveTags owns the default because
# it is also the model that decides whether bracket tags are kept.
# Users wanting a different model set it in ``vox.md``.
_DEFAULT_MODEL = ExpressiveTags.ELEVENLABS_DEFAULT_MODEL

# Character limits per model (from ElevenLabs docs).
_MODEL_CHAR_LIMITS: dict[str, int] = {
    "eleven_v3": 5_000,
    "eleven_flash_v2_5": 40_000,
    "eleven_turbo_v2_5": 10_000,
    "eleven_turbo_v2": 10_000,
    "eleven_multilingual_v2": 10_000,
    "eleven_monolingual_v1": 10_000,
}
_DEFAULT_CHAR_LIMIT = 10_000


class ElevenLabsProvider(TTSProvider):
    """ElevenLabs TTS provider.

    Implements the TTSProvider protocol using the ElevenLabs SDK.
    Defaults to eleven_v3 for best voice quality. eleven_v3 interprets
    bracket-style expressive tags natively, so tags are preserved for
    that model. Other models strip tags before synthesis. A different
    model comes from ``vox.md`` (or an explicit ``model=`` kwarg),
    never from the environment: the ``TTS_MODEL`` env-var probe was
    the same substitution defect the provider gate closes, one field
    over (design §3.9).
    """

    _model: str
    _client: ElevenLabsClient
    _voices: ElevenLabsCatalog

    def __new__(
        cls,
        *,
        model: str | None = None,
        # The test seam: absent, the real SDK client is built on first use.
        client: ElevenLabs | None = None,
    ) -> Self:
        """Create an eleven labs provider."""
        self = super().__new__(cls)
        self._model = model or _DEFAULT_MODEL
        self._client = ElevenLabsClient(sdk=client)
        self._voices = ElevenLabsCatalog(self._client)
        return self

    @property
    def name(self) -> str:
        """Return the provider identifier."""
        return "elevenlabs"

    @property
    def default_voice(self) -> str:
        """Return the provider's default voice name."""
        return self._voices.default_name

    @property
    def _char_limit(self) -> int:
        return _MODEL_CHAR_LIMITS.get(self._model, _DEFAULT_CHAR_LIMIT)

    @property
    def supports_expressive_tags(self) -> bool:
        """Return whether the selected model supports expressive tags."""
        return ExpressiveTags(self.name, self._model).supported()

    @classmethod
    def model_supports_expressive_tags(cls, model: str | None) -> bool:
        """Return whether *model*, or the default when unset, reads expressive tags.

        Pure: does not construct the provider or touch the ElevenLabs SDK.
        """
        return ExpressiveTags("elevenlabs", model).supported()

    def generate_audio(self, request: AudioRequest) -> AudioResult:
        """Synthesize the request into its resolved output path."""
        output_path = OutputResolver.resolve(request)
        return self.synthesize(request, output_path)

    def synthesize(self, request: AudioRequest, output_path: Path) -> AudioResult:
        """Synthesize text to an MP3 file using ElevenLabs."""
        # Strip expressive tags for models that don't interpret them,
        # so the TTS engine doesn't speak "[serious]" as a literal word.
        if not self.supports_expressive_tags:
            request = replace(
                request, text=strip_vibe_tags(request.text), vibe_tags=None
            )

        display_voice, voice_id = self._voices.resolve(
            request.voice or self.default_voice
        )
        self._synthesize_text(request, output_path, voice_id)

        logger.info("Wrote %s", output_path)
        return request.result(
            output_path, request.text, AudioProviderId.elevenlabs, display_voice
        )

    @override
    def resolve_voice(self, name: str, language: str | None = None) -> str:
        """Validate and resolve a voice name to its canonical form.

        Language is accepted but not validated — ElevenLabs voices are
        multilingual (70+ languages with eleven_v3).
        """
        canonical, _ = self._voices.resolve(name)
        return canonical

    def check_health(self) -> list[HealthCheck]:
        """Check the ElevenLabs API key, then the account's subscription."""
        key = self._client.key_check()
        if not key.passed:
            return [key]
        return [key, self._client.subscription_check()]

    @override
    def get_default_voice(self, language: str) -> str:
        """Get the default ElevenLabs voice for a language.

        ElevenLabs voices are multilingual; always returns 'matilda'.
        """
        return self.default_voice

    @override
    def list_voices(self, language: str | None = None) -> list[str]:
        """List available voices.

        ElevenLabs voices are multilingual; language filter is accepted
        but all voices are returned regardless. Only short names (without
        descriptions) are included.
        """
        return self._voices.short_names()

    @override
    def infer_language_from_voice(self, voice: str) -> str | None:
        """Infer language from a voice name.

        ElevenLabs voices are multilingual; always returns None.
        """
        return None

    # -- Private helpers --------------------------------------------------

    def _synthesize_text(
        self, request: AudioRequest, output_path: Path, voice_id: str
    ) -> None:
        tags = (request.vibe_tags or "").strip()
        prefix = f"{tags} " if tags else ""
        body_limit = self._char_limit - len(prefix)
        if body_limit < min(len(prefix), max(1, len(request.text))):
            msg = (
                "ElevenLabs vibe cue leaves too little room for speech "
                f"within {self._char_limit} characters"
            )
            raise ProviderConfigError(msg)

        def synthesize_chunk(chunk: str, path: Path) -> None:
            self._single_synthesize(
                replace(request, text=prefix + chunk), path, voice_id
            )

        if len(request.text) > body_limit:
            ChunkedSynthesis(body_limit).synthesize(
                request.text, synthesize_chunk, output_path
            )
        else:
            synthesize_chunk(request.text, output_path)

    def _build_voice_settings(self, request: AudioRequest) -> VoiceSettings | None:
        """Build VoiceSettings from request fields, or None for defaults.

        None is the "use the voice's own settings" contract: the request set no
        tuning field and no speed the model applies, so the call sends no
        settings object at all.
        """
        settings = {
            "speed": ElevenLabsSpeed(self._model, request.rate).speed,
            "stability": request.tuning.stability,
            "similarity_boost": request.tuning.similarity,
            "style": request.tuning.style,
            "use_speaker_boost": request.tuning.speaker_boost,
        }
        # Only the fields the request set: an unset field stays unset on the
        # model, so the voice keeps its own value for it.
        chosen = {key: value for key, value in settings.items() if value is not None}
        if not chosen:
            return None
        return VoiceSettings.model_validate(chosen)

    def _single_synthesize(
        self,
        request: AudioRequest,
        output_path: Path,
        voice_id: str,
    ) -> None:
        """Synthesize a single chunk to a file.

        :class:`ElevenLabsClient` translates what the SDK raises: a 401 or 403
        becomes the :class:`ProviderAuthError` the wire sends the caller verbatim, a
        transport failure one of the errors ``TransportFaults`` answers. Other
        statuses (429, 500, 400) are upstream faults: a ``ProviderStatusError``,
        which the wire keeps on the opaque fault path.
        """
        voice_settings = self._build_voice_settings(request)

        kwargs: dict[str, Any] = {
            "voice_id": voice_id,
            "text": request.text,
            "model_id": self._model,
            "output_format": "mp3_44100_128",
        }
        if voice_settings is not None:
            kwargs["voice_settings"] = voice_settings

        self._client.stream_to(
            output_path, lambda sdk: sdk.text_to_speech.stream(**kwargs)
        )

        logger.info(
            "API call: provider=elevenlabs, voice=%s, chars=%d",
            voice_id,
            len(request.text),
        )
