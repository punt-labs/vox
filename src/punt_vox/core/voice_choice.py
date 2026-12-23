"""The provider, model and voice a speaker uses, valid as a whole or not at all."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.voice_selection import ModelRef, VoiceTriple

if TYPE_CHECKING:
    from punt_vox.core.voice_catalogue import VoiceCatalogue

__all__ = ["UnbackedChoiceError", "VoiceChoice"]


class UnbackedChoiceError(ValueError):
    """A triple the catalogue cannot back: a verdict on the triple itself.

    Raised only when the catalogue answered and the answer says no. A fault in
    fetching a roster is not this: it is the catalogue's own exception, so a
    caller can tell "this triple is withdrawn" from "the provider did not
    answer".
    """


@final
class VoiceChoice:
    """One coherent provider, model and voice.

    Construction checks the whole triple against the catalogue, so a choice
    that exists is usable: its provider can form a complete triple from its
    first model, its model belongs to the provider (the empty model for a
    provider with none), and its voice belongs to that roster. The three
    fields change together, by building a new choice.
    """

    __slots__ = ("_model", "_provider", "_voice")

    _provider: str
    _model: str
    _voice: str

    def __new__(
        cls, catalogue: VoiceCatalogue, provider: str, model: str, voice: str
    ) -> Self:
        """Create a choice, refusing a triple the catalogue cannot back.

        Raises:
            UnbackedChoiceError: If the provider is unknown or has no voices for its
                first model, the model is not the provider's, or the voice is
                not in the roster of that provider and model.
        """
        if provider not in catalogue.providers():
            msg = f"unknown provider {provider!r}"
            raise UnbackedChoiceError(msg)
        first = catalogue.first_model(provider)
        first_roster = catalogue.roster(ModelRef(provider, first))
        if not first_roster:
            msg = f"provider {provider!r} has no voices for its first model {first!r}"
            raise UnbackedChoiceError(msg)
        if model not in (*catalogue.models(provider), first):
            msg = f"model {model!r} does not belong to provider {provider!r}"
            raise UnbackedChoiceError(msg)
        roster = (
            first_roster
            if model == first
            else catalogue.roster(ModelRef(provider, model))
        )
        if voice not in roster:
            msg = f"voice {voice!r} is not in the roster of {provider!r} {model!r}"
            raise UnbackedChoiceError(msg)
        self = super().__new__(cls)
        self._provider = provider
        self._model = model
        self._voice = voice
        return self

    @classmethod
    def from_triple(cls, catalogue: VoiceCatalogue, triple: VoiceTriple) -> Self:
        """Create the choice *triple* names, refusing one the catalogue cannot back.

        Raises:
            UnbackedChoiceError: As :meth:`__new__`.
        """
        return cls(catalogue, triple.provider, triple.model, triple.voice)

    @property
    def provider(self) -> str:
        """Return the provider."""
        return self._provider

    @property
    def model(self) -> str:
        """Return the model; empty for a provider with none."""
        return self._model

    @property
    def voice(self) -> str:
        """Return the voice."""
        return self._voice

    def triple(self) -> VoiceTriple:
        """Return the choice as the plain value that crosses the wire."""
        return VoiceTriple(self._provider, self._model, self._voice)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, VoiceChoice):
            return NotImplemented
        return (self._provider, self._model, self._voice) == (
            other._provider,
            other._model,
            other._voice,
        )

    def __hash__(self) -> int:
        return hash((VoiceChoice, self._provider, self._model, self._voice))

    def __repr__(self) -> str:
        return (
            f"VoiceChoice(provider={self._provider!r}, "
            f"model={self._model!r}, voice={self._voice!r})"
        )
