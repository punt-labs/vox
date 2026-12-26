"""Custom exception types for punt-vox."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "ConfigValueError",
    "ModelNotAvailableError",
    "VoiceNotFoundError",
]


class ConfigValueError(ValueError):
    """Raised when a value cannot be stored in a config file's frontmatter.

    A ``ValueError`` subclass because the value is what is invalid, but its
    own type so a caller can tell it from the other ``ValueError`` its call
    might raise. That distinction is the difference between a caller's
    mistake -- an out-of-range index, an unroutable key -- and a real value
    that simply cannot be serialized: the first is a bug to log, the second
    is a failure the user asked for and must see answered.
    """


@dataclass(eq=False, repr=False)
class VoiceNotFoundError(ValueError):
    """Raised when a voice name cannot be resolved by a provider."""

    voice_name: str
    available: tuple[str, ...]

    def __str__(self) -> str:
        """Render the message so ``str(exc)`` is user-facing, not a tuple repr."""
        return f"Unknown voice {self.voice_name!r}. Available: {list(self.available)!r}"


@dataclass(eq=False, repr=False)
class ModelNotAvailableError(ValueError):
    """Raised when state pairs a provider with a model the provider does not offer.

    Rejected rather than silently substituted for the provider's default: the
    caller must see the pair the state actually holds. Empty state
    ``model: ""`` is not this case; it means "no model declared", which is a
    permanent and legitimate state for polly, say, and espeak.
    """

    model: str
    provider: str
    available: tuple[str, ...]

    def __str__(self) -> str:
        """Render the message so ``str(exc)`` is user-facing, not a tuple repr."""
        return (
            f"model {self.model!r} is not available for provider "
            f"{self.provider!r} (available: {', '.join(self.available)})"
        )
