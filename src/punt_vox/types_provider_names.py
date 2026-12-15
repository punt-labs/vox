"""The closed set of TTS provider names every surface offers."""

from __future__ import annotations

from typing import Final, Literal

__all__ = ["PROVIDER_NAMES", "ProviderName"]

# Adding a provider is a code change, not a discovery at runtime, so the Literal
# narrows the ``mic:provider`` schema and FastMCP rejects an unknown name before
# dispatch. The tuple's order is the order every picker lists them in.
ProviderName = Literal["elevenlabs", "openai", "polly", "say", "espeak"]

PROVIDER_NAMES: Final[tuple[ProviderName, ...]] = (
    "elevenlabs",
    "openai",
    "polly",
    "say",
    "espeak",
)
