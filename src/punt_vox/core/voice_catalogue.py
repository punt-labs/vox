"""What a voice selection needs to know about providers, models and rosters."""

from __future__ import annotations

from typing import Protocol

__all__ = ["VoiceCatalogue"]


class VoiceCatalogue(Protocol):
    """The providers, models and voices a choice is validated against.

    A provider with no user-selectable model has the empty model ``""``, and
    its roster is asked for under that model. ``roster`` may reach a provider's
    API, so a caller asks it only for a provider whose credentials work.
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

    def resolve_model(self, provider: str, name: str) -> str:
        """Return the full model name for a shorthand or a full *name*.

        Raises:
            ValueError: If the provider has no model called *name*.
        """
        ...

    def roster(self, provider: str, model: str) -> tuple[str, ...]:
        """Return the voices of *provider* under *model*, in order."""
        ...
