"""Which provider models read bracket tags such as ``[whispers]`` as delivery cues."""

from __future__ import annotations

from typing import ClassVar, Final, Self, final

__all__ = ["ExpressiveTags"]


@final
class ExpressiveTags:
    """One provider and model, and whether that pair reads bracket-style tags.

    ElevenLabs is the only provider whose answer depends on the model: eleven_v3
    treats tags like ``[alert]`` and ``[serious]`` as expressive cues rather than
    speaking them as literal words, and every other model strips them before
    synthesis. The ElevenLabs Model API's ``can_use_style`` describes the style
    voice-settings slider, not bracket tags (eleven_v3 reports it False yet reads
    the tags), so no API property answers this; the set is kept by hand.

    A pure lookup: it constructs no provider and touches no SDK, so voxd can
    answer before it takes the lock that guards the provider environment.
    """

    # The model ElevenLabs synthesis uses when none is configured: the
    # highest-quality multilingual model, and the one that reads the tags.
    ELEVENLABS_DEFAULT_MODEL: Final = "eleven_v3"
    _ELEVENLABS_EXPRESSIVE: ClassVar[frozenset[str]] = frozenset({"eleven_v3"})

    __slots__ = ("_model", "_provider")
    _provider: str
    _model: str

    def __new__(cls, provider: str, model: str | None) -> Self:
        """Pair *provider* with *model*; an unset model means its default.

        The default is resolved the way the provider's constructor resolves it.
        """
        self = super().__new__(cls)
        self._provider = provider
        default = cls.ELEVENLABS_DEFAULT_MODEL if provider == "elevenlabs" else ""
        self._model = model or default
        return self

    @property
    def model(self) -> str:
        """Return the effective model; empty for a provider with no default here."""
        return self._model

    def supported(self) -> bool:
        """Return whether this provider and model read bracket tags as cues."""
        return (
            self._provider == "elevenlabs"
            and self._model in self._ELEVENLABS_EXPRESSIVE
        )

    def __repr__(self) -> str:
        return f"ExpressiveTags({self._provider!r}, {self._model!r})"
