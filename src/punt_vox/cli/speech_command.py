"""Typer commands that carry the voice settings and the API-key sources.

``vox say`` and ``vox rec new`` take the same nine voice options, and
``vox say`` also takes three ways to pass a per-call API key. On each verb's
signature they push it far past the parameter cap. :class:`SpeechCommand`
adds the voice options to the verb and hands it one
:class:`~punt_vox.core.types.cli_synthesis.VoiceSettings`;
:class:`KeyedSpeechCommand` also hands it one
:class:`~punt_vox.cli.api_key_resolver.ApiKeyResolver`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, override

from punt_vox.cli.api_key_resolver import ApiKeyResolver
from punt_vox.cli.option_bundle import OptionBundle
from punt_vox.cli.options import (
    ApiKeyFileOpt,
    ApiKeyOpt,
    ApiKeyStdinFlag,
    LanguageOpt,
    ModelOpt,
    ProviderOpt,
    RateOpt,
    SimilarityOpt,
    SpeakerBoostFlag,
    StabilityOpt,
    StyleOpt,
    VoiceOpt,
)
from punt_vox.cli.output_command import OutputCommand
from punt_vox.core.types.cli_synthesis import VoiceSettings
from punt_vox.core.types.voice_tuning import VoiceTuning

if TYPE_CHECKING:
    from typer._click import Context

__all__ = ["KeyedSpeechCommand", "SpeechCommand"]


class SpeechCommand(OutputCommand):
    """A verb that takes the output flags and the voice settings."""

    __slots__ = ()  # Stores nothing of its own; the settings live in the context.

    _SETTINGS_KEY: ClassVar[str] = "punt_vox.speech.settings"

    @staticmethod
    def settings(ctx: Context) -> VoiceSettings:
        """Return the voice settings this command parsed for *ctx*.

        Raises:
            TypeError: The verb is not registered with ``SpeechCommand``.
        """
        settings = ctx.meta.get(SpeechCommand._SETTINGS_KEY)
        if not isinstance(settings, VoiceSettings):
            msg = f"verb {ctx.info_name!r} reads voice settings but is not speech"
            raise TypeError(msg)
        return settings

    @override
    def _added(self) -> tuple[OptionBundle, ...]:
        voice = OptionBundle(
            SpeechCommand._store, SpeechCommand._choice, SpeechCommand._tuning
        )
        return (*super()._added(), voice)

    @staticmethod
    # Any: the parsed voice options, typed by VoiceSettings' fields.
    def _store(ctx: Context, values: dict[str, Any]) -> None:
        """Keep the parsed voice options in *ctx* as one VoiceSettings."""
        tuning = VoiceTuning.from_options(values)
        ctx.meta[SpeechCommand._SETTINGS_KEY] = VoiceSettings(tuning=tuning, **values)

    @staticmethod
    def _choice(
        *,
        voice: VoiceOpt = None,
        language: LanguageOpt = None,
        rate: RateOpt = 90,
        provider: ProviderOpt = None,
        model: ModelOpt = None,
    ) -> None:
        """Declare which voice speaks; never called, only read for its options."""

    @staticmethod
    def _tuning(
        *,
        stability: StabilityOpt = None,
        similarity: SimilarityOpt = None,
        style: StyleOpt = None,
        speaker_boost: SpeakerBoostFlag = None,
    ) -> None:
        """Declare how the voice is tuned; never called, only read for its options."""


class KeyedSpeechCommand(SpeechCommand):
    """A speech verb that also takes a per-call API key from one of its sources."""

    __slots__ = ()  # Stores nothing of its own; the resolver lives in the context.

    _RESOLVER_KEY: ClassVar[str] = "punt_vox.speech.key_resolver"

    @staticmethod
    def key_resolver(ctx: Context) -> ApiKeyResolver:
        """Return the API-key resolver this command built for *ctx*.

        Raises:
            TypeError: The verb is not registered with ``KeyedSpeechCommand``.
        """
        resolver = ctx.meta.get(KeyedSpeechCommand._RESOLVER_KEY)
        if not isinstance(resolver, ApiKeyResolver):
            msg = f"verb {ctx.info_name!r} reads an API key but is not keyed"
            raise TypeError(msg)
        return resolver

    @override
    def _added(self) -> tuple[OptionBundle, ...]:
        key = OptionBundle(KeyedSpeechCommand._resolve, KeyedSpeechCommand._sources)
        return (*super()._added(), key)

    @staticmethod
    # Any: the parsed key sources, typed by ApiKeyResolver's parameters.
    def _resolve(ctx: Context, values: dict[str, Any]) -> None:
        """Keep a resolver for the parsed API-key sources in *ctx*."""
        ctx.meta[KeyedSpeechCommand._RESOLVER_KEY] = ApiKeyResolver(ctx, **values)

    @staticmethod
    def _sources(
        *,
        api_key: ApiKeyOpt = None,
        api_key_file: ApiKeyFileOpt = None,
        api_key_stdin: ApiKeyStdinFlag = False,
    ) -> None:
        """Declare the API-key sources; never called, only read for its options."""
