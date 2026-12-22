"""A voice catalogue shaped like the design's instance, for selection tests.

The instance holds the awkward cases the model names: ``openai`` can hold
credentials and still be unusable (its first model has an empty roster),
``elevenlabs/flash`` has an empty roster, and ``polly``, ``say`` and ``espeak``
have no model. ``elevenlabs/turbo`` is a second model with voices, so a model
change can succeed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.provider_errors import ProviderUnavailableError

if TYPE_CHECKING:
    from punt_vox.core.types.voice_selection import ModelRef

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
class _Unmet:
    """The credential requirement the fake catalogue's gate reports as unmet."""

    __slots__ = ("_catalogue",)

    _catalogue: FakeCatalogue

    def __new__(cls, catalogue: FakeCatalogue) -> Self:
        self = super().__new__(cls)
        self._catalogue = catalogue
        return self

    def unmet_message(self, provider: str) -> str:
        return self._catalogue.unmet_reason(provider)


@final
class FakeCatalogue:
    """The design's catalogue with a credential set a test can change."""

    __slots__ = ("_creds", "_emptied", "_faults")

    _creds: set[str]
    _emptied: set[tuple[str, str]]
    _faults: dict[tuple[str, str], Exception]

    def __new__(
        cls, creds: frozenset[str] | set[str] = frozenset(ALL_PROVIDERS)
    ) -> Self:
        self = super().__new__(cls)
        self._creds = set(creds)
        self._faults = {}
        self._emptied = set()
        return self

    def fail_roster(self, provider: str, model: str, fault: Exception) -> None:
        """Make the roster of *provider* and *model* raise *fault*."""
        self._faults[provider, model] = fault

    def empty_roster(self, provider: str, model: str) -> None:
        """Make the roster of *provider* and *model* offer no voice."""
        self._emptied.add((provider, model))

    def heal_rosters(self) -> None:
        """Stop every roster from raising."""
        self._faults.clear()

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

    def resolve_model(self, ref: ModelRef) -> str:
        if ref.model in _MODELS[ref.provider]:
            return ref.model
        msg = f"unknown model {ref.model!r} for provider {ref.provider!r}"
        raise ValueError(msg)

    def roster(self, ref: ModelRef) -> tuple[str, ...]:
        # The real catalogue builds the provider to list its voices, and the
        # provider gate refuses one whose credentials are gone.
        if ref.provider not in self._creds:
            raise ProviderUnavailableError.missing(ref.provider, _Unmet(self))
        if (fault := self._faults.get((ref.provider, ref.model))) is not None:
            raise fault
        if (ref.provider, ref.model) in self._emptied:
            return ()
        return _ROSTERS[ref.provider, ref.model]
