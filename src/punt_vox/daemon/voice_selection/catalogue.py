"""The voice catalogue the daemon answers from: its providers and credentials."""

from __future__ import annotations

from typing import Self, final

from punt_vox.core.models import MODEL_TABLE
from punt_vox.core.provider_credentials import ProviderCredentials
from punt_vox.daemon.providers import get_provider


@final
class ProviderCatalogue:
    """The providers, models and rosters of this machine, read when asked.

    Credentials are read from the environment on every call, so a key added
    or removed while the daemon runs changes the answer at the next request.
    A roster is the provider's own list for the model, fetched when asked.
    """

    __slots__ = ("_credentials",)

    _credentials: ProviderCredentials

    def __new__(cls, credentials: ProviderCredentials | None = None) -> Self:
        """Create a catalogue over *credentials*, the daemon's own by default."""
        self = super().__new__(cls)
        self._credentials = credentials or ProviderCredentials()
        return self

    def providers(self) -> tuple[str, ...]:
        """Return every provider in preference order."""
        return self._credentials.providers

    def credentialed(self) -> frozenset[str]:
        """Return the providers whose credentials work now."""
        return frozenset(r.name for r in self._credentials.report_all() if r.ready)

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
    def resolve_model(provider: str, name: str) -> str:
        """Return the full model name for a shorthand or a full *name*.

        Raises:
            ValueError: If the provider has no model called *name*.
        """
        return MODEL_TABLE.for_provider(provider).resolve(name)

    @staticmethod
    def roster(provider: str, model: str) -> tuple[str, ...]:
        """Return the voices *provider* offers under *model*."""
        return tuple(get_provider(provider, model=model or None).list_voices())
