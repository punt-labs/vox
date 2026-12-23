"""The ElevenLabs voice tuning one synthesis request carries."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Self, final

__all__ = ["VoiceTuning"]


@final
@dataclass(frozen=True, slots=True)
class VoiceTuning:
    """Stability, similarity, style and speaker boost, each unset by default.

    An unset field leaves that setting at the voice's own value. The three
    float settings are fractions in ``[0.0, 1.0]``; :meth:`validate` refuses
    anything outside that range.
    """

    stability: float | None = None
    similarity: float | None = None
    style: float | None = None
    speaker_boost: bool | None = None

    @classmethod
    # Any: the parsed typer options, typed by the CLI option aliases.
    def from_options(cls, options: dict[str, Any]) -> Self:
        """Build the tuning from the four option values, removing them from *options*.

        Raises:
            KeyError: *options* lacks one of the four tuning keys.
        """
        return cls(
            options.pop("stability"),
            options.pop("similarity"),
            options.pop("style"),
            options.pop("speaker_boost"),
        )

    def validate(self) -> None:
        """Check each float setting is within ``[0.0, 1.0]``.

        Raises:
            ValueError: A setting is out of range.
        """
        for name, value in (
            ("stability", self.stability),
            ("similarity", self.similarity),
            ("style", self.style),
        ):
            if value is not None and not 0.0 <= value <= 1.0:
                msg = f"{name} must be between 0.0 and 1.0, got {value}"
                raise ValueError(msg)

    def wire(self) -> dict[str, float | bool]:
        """Return the settings that are set, keyed as the daemon wire names them."""
        fields: dict[str, float | bool | None] = {
            "stability": self.stability,
            "similarity": self.similarity,
            "style": self.style,
            "speaker_boost": self.speaker_boost,
        }
        return {key: value for key, value in fields.items() if value is not None}
