"""The voice catalogue the daemon answers from: its providers and credentials."""

from __future__ import annotations

from operator import attrgetter
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.models import MODEL_TABLE
from punt_vox.daemon.providers import ProviderRegistry, get_provider

if TYPE_CHECKING:
    from punt_vox.core.types.voice_selection import ModelRef
    from punt_vox.core.voice_catalogue import CredentialSource


@final
class ProviderCatalogue:
    """The providers, models and rosters of this machine, read when asked.

    Credentials are read from the environment on every call, so a key added
    or removed while the daemon runs changes the answer at the next request.
    A roster is the provider's own list for the model, fetched when asked.
    """

    __slots__ = ("_credentials",)

    _credentials: CredentialSource

    def __new__(cls, credentials: CredentialSource) -> Self:
        """Create a catalogue over *credentials*."""
        self = super().__new__(cls)
        self._credentials = credentials
        return self

    @classmethod
    def installed(cls) -> Self:
        """Return the catalogue over the credentials the daemon's providers use."""
        return cls(ProviderRegistry.installed_credentials())

    def providers(self) -> tuple[str, ...]:
        """Return every provider in preference order."""
        return self._credentials.providers

    def credentialed(self) -> frozenset[str]:
        """Return the providers whose credentials work now."""
        ready = filter(attrgetter("ready"), self._credentials.report_all())
        return frozenset(map(attrgetter("name"), ready))

    def unmet_reason(self, provider: str) -> str:
        """Return what *provider* lacks, as the credential check words it."""
        return (row := self._credentials.report(provider)).detail or row.reason

    @staticmethod
    def models(provider: str) -> tuple[str, ...]:
        """Return the provider's models in order; empty when it has none."""
        return MODEL_TABLE.available(provider)

    @staticmethod
    def first_model(provider: str) -> str:
        """Return the provider's first model, or ``""`` when it has none."""
        return next(iter(MODEL_TABLE.available(provider)), "")

    @staticmethod
    def resolve_model(ref: ModelRef) -> str:
        """Return the full model name for the shorthand or full name in *ref*.

        Raises:
            ValueError: If the provider has no model called ``ref.model``.
        """
        return ref.resolved_in(MODEL_TABLE)

    @staticmethod
    def roster(ref: ModelRef) -> tuple[str, ...]:
        """Return the voices ``ref.provider`` offers under ``ref.model``.

        The provider's own default voice comes first, because a cascade speaks
        with a roster's first voice. espeak lists every language alphabetically,
        so without this a request that names no voice would speak Afrikaans.
        """
        provider = get_provider(ref.provider, model=ref.model or None)
        voices = provider.list_voices()
        default = provider.default_voice.lower()
        # sorted is stable: False (the default) sorts first, the rest keep order.
        return tuple(sorted(voices, key=lambda v: v.lower() != default))
