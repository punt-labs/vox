"""A voice catalogue shaped like the design's instance, for selection tests.

The instance holds the awkward cases the model names: ``openai`` can hold
credentials and still be unusable (its first model has an empty roster),
``elevenlabs/flash`` has an empty roster, and ``polly``, ``say`` and ``espeak``
have no model. ``elevenlabs/turbo`` is a second model with voices, so a model
change can succeed.
"""

from __future__ import annotations

from typing import Final, Self, final

__all__ = ["ALL_PROVIDERS", "FakeCatalogue"]

ALL_PROVIDERS: Final = ("elevenlabs", "openai", "polly", "say", "espeak")

_MODELS: Final[dict[str, tuple[str, ...]]] = {
    "elevenlabs": ("v3", "flash", "turbo"),
    "openai": ("tts1", "tts1hd"),
    "polly": (),
    "say": (),
    "espeak": (),
}

_ROSTERS: Final[dict[tuple[str, str], tuple[str, ...]]] = {
    ("elevenlabs", "v3"): ("matilda", "roger"),
    ("elevenlabs", "flash"): (),
    ("elevenlabs", "turbo"): ("george", "sarah"),
    ("openai", "tts1"): (),
    ("openai", "tts1hd"): ("nova",),
    ("polly", ""): ("joanna",),
    ("say", ""): ("samantha",),
    ("espeak", ""): ("espeakDefault",),
}


@final
class FakeCatalogue:
    """The design's catalogue with a credential set a test can change."""

    __slots__ = ("_creds",)

    _creds: set[str]

    def __new__(
        cls, creds: frozenset[str] | set[str] = frozenset(ALL_PROVIDERS)
    ) -> Self:
        self = super().__new__(cls)
        self._creds = set(creds)
        return self

    def set_credentials(self, creds: set[str]) -> None:
        self._creds = set(creds)

    def providers(self) -> tuple[str, ...]:
        return ALL_PROVIDERS

    def credentialed(self) -> frozenset[str]:
        return frozenset(self._creds)

    def unmet_reason(self, provider: str) -> str:
        return f"{provider.upper()}_KEY is not set"

    def models(self, provider: str) -> tuple[str, ...]:
        return _MODELS[provider]

    def first_model(self, provider: str) -> str:
        models = _MODELS[provider]
        return models[0] if models else ""

    def resolve_model(self, provider: str, name: str) -> str:
        if name in _MODELS[provider]:
            return name
        msg = f"unknown model {name!r} for provider {provider!r}"
        raise ValueError(msg)

    def roster(self, provider: str, model: str) -> tuple[str, ...]:
        return _ROSTERS[provider, model]
