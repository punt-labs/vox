"""Identify a voice roster by provider and optional model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, final, runtime_checkable


@runtime_checkable
class RosterClient(Protocol):
    """The daemon read shared by clients that list voices."""

    def voices(self, target: VoiceTarget, /) -> list[str]:
        """List voices for the explicitly selected provider and model."""
        ...


@final
@dataclass(frozen=True, slots=True)
class VoiceTarget:
    """Select a provider and optionally a model within it."""

    provider: str
    model: str | None = None

    @property
    def model_field(self) -> str:
        """Return the model's frontmatter value (empty clears it)."""
        return self.model or ""

    def request(self) -> dict[str, object]:
        """Build the roster request, omitting a blank or absent model."""
        message: dict[str, object] = {"type": "voices", "provider": self.provider}
        if model := self.model_field.strip():
            message["model"] = model
        return message

    @classmethod
    def for_listing(
        cls, override: str, active: str | None, model: str | None
    ) -> VoiceTarget:
        """Use the configured model only when listing its own provider."""
        if override.lower() == (active or "").lower():
            return cls(override, model)
        return cls(override)
