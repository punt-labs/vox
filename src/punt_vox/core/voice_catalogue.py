"""What a voice selection needs to know about providers, models and rosters."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from punt_vox.core.types.provider import ProviderReadiness
    from punt_vox.core.types.voice_selection import ModelRef

__all__ = ["CredentialSource", "VoiceCatalogue"]


class CredentialSource(Protocol):
    """Which providers can run here, and why one cannot."""

    @property
    def providers(self) -> tuple[str, ...]:
        """Return every provider, lowest preference number (best) first."""
        ...

    def require(self, provider: str) -> None:
        """Raise unless *provider*'s credentials work here."""
        ...

    def report(self, provider: str) -> ProviderReadiness:
        """Return *provider*'s readiness verdict."""
        ...

    def report_all(self) -> tuple[ProviderReadiness, ...]:
        """Return every provider's readiness verdict."""
        ...


class VoiceCatalogue(Protocol):
    """The providers, models and voices a choice is validated against.

    A provider with no user-selectable model has the empty model ``""``, and
    its roster is asked for under that model. ``roster`` may reach a provider's
    API, so a caller asks it only for a provider whose credentials work, and
    whatever it raises is a fault of the fetch, never a verdict on the triple.
    """

    def providers(self) -> tuple[str, ...]:
        """Return every provider, lowest preference number (best) first."""
        ...

    def credentialed(self) -> frozenset[str]:
        """Return the providers whose credentials work right now."""
        ...

    def unmet_reason(self, provider: str) -> str:
        """Return the sentence naming what *provider* lacks to run here."""
        ...

    def models(self, provider: str) -> tuple[str, ...]:
        """Return the provider's models in order; empty when it has none."""
        ...

    def first_model(self, provider: str) -> str:
        """Return the provider's default model, or ``""`` when it has none."""
        ...

    def resolve_model(self, ref: ModelRef) -> str:
        """Return the full model name for the shorthand or full name in *ref*.

        Raises:
            ValueError: If the provider has no model called ``ref.model``.
        """
        ...

    def roster(self, ref: ModelRef) -> tuple[str, ...]:
        """Return the voices of ``ref.provider`` under ``ref.model``, in order."""
        ...
