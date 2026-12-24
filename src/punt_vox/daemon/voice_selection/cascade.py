"""The rules that move a voice choice: set a field, cascade the rest, default."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.provider_errors import UnknownProviderError
from punt_vox.core.types.voice_selection import (
    ModelRef,
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)
from punt_vox.core.voice_choice import VoiceChoice

if TYPE_CHECKING:
    from punt_vox.core.voice_catalogue import VoiceCatalogue
    from punt_vox.daemon.voice_selection.book import SelectionBook

__all__ = ["Transition", "VoiceCascade"]

_SHOWN: Final = 10  # voices or models named in a refusal before "... N total".


@final
@dataclass(frozen=True, slots=True)
class Transition:
    """The choice after a request, how it went, and the sentence to show."""

    choice: VoiceTriple
    result: SelectionResult
    message: str
    is_read: bool = False

    def applied_to(self, book: SelectionBook, repo: str | None) -> SelectionBook:
        """Pin every successful set, including an explicit vote for the default."""
        if self.is_read or self.result is not SelectionResult.ok:
            return book
        return book.with_choice(repo, self.choice)

    def reply(self, *, reselected: bool) -> VoiceSelection:
        """Return the reply: the whole choice, how it went, and the sentence.

        A read that replaced a computed default answers ``reselected``;
        any other request answers its own result and carries the flag.
        """
        result = (
            SelectionResult.reselected if self.is_read and reselected else self.result
        )
        return VoiceSelection(
            triple=self.choice,
            result=result,
            reselected=reselected,
            message=self.message,
        )


@final
class VoiceCascade:
    """Setting a provider picks its first model and voice; a model, its first voice.

    A request naming what is already chosen changes nothing and keeps the
    chosen voice. A refused request returns the choice it was given, so a
    caller never has to tell a refusal from an unchanged choice by comparing.
    """

    __slots__ = ("_catalogue",)

    _catalogue: VoiceCatalogue

    def __new__(cls, catalogue: VoiceCatalogue) -> Self:
        """Create a cascade over *catalogue*."""
        self = super().__new__(cls)
        self._catalogue = catalogue
        return self

    def default(self, creds: frozenset[str]) -> VoiceTriple | None:
        """Return the first usable provider's first model and voice.

        A provider is usable when its credentials work and the roster of its
        first model is not empty. ``None`` means no provider is usable: the
        choice is then absent, which the caller reports as ``nothingUsable``.
        """
        for provider in self._catalogue.providers():
            if provider in creds and (choice := self._cascaded(provider)) is not None:
                return choice
        return None

    @staticmethod
    def keep(current: VoiceTriple) -> Transition:
        """Return *current* unchanged."""
        return Transition(current, SelectionResult.ok, "")

    @staticmethod
    def read(current: VoiceTriple) -> Transition:
        """Return *current* unchanged, for a request that only reads it."""
        return Transition(current, SelectionResult.ok, "", is_read=True)

    def set_provider(
        self, current: VoiceTriple, name: str, creds: frozenset[str]
    ) -> Transition:
        """Move to *name*'s first model and voice, or refuse and keep *current*.

        Raises:
            UnknownProviderError: If *name* is not a provider.
        """
        provider = name.lower()
        if provider not in self._catalogue.providers():
            raise UnknownProviderError.unknown(name, list(self._catalogue.providers()))
        if provider == current.provider:
            return self.keep(current)
        if provider not in creds:
            reason = self._catalogue.unmet_reason(provider)
            msg = f"provider {provider!r} has no working credentials: {reason}"
            return Transition(current, SelectionResult.no_credentials, msg)
        if (choice := self._cascaded(provider)) is None:
            msg = f"provider {provider!r} has no voices for its first model"
            return Transition(current, SelectionResult.empty_roster, msg)
        return Transition(choice, SelectionResult.ok, "")

    def set_model(self, current: VoiceTriple, name: str) -> Transition:
        """Move to model *name* of the current provider and its first voice."""
        provider = current.provider
        if name == current.model:
            return self.keep(current)  # includes "" on a provider with no models
        try:
            model = self._catalogue.resolve_model(ModelRef(provider, name))
        except ValueError:
            models = self._catalogue.models(provider)
            msg = (
                f"unknown model {name!r} for provider {provider!r}; "
                f"available: {self._listed(models)}"
            )
            return Transition(current, SelectionResult.unknown_model, msg)
        if model == current.model:
            return self.keep(current)
        roster = self._catalogue.roster(ModelRef(provider, model))
        if not roster:
            msg = f"model {model!r} of provider {provider!r} has no voices"
            return Transition(current, SelectionResult.empty_roster, msg)
        choice = VoiceChoice(self._catalogue, provider, model, roster[0]).triple()
        return Transition(choice, SelectionResult.ok, "")

    def set_voice(self, current: VoiceTriple, name: str) -> Transition:
        """Move to voice *name* of the current provider and model."""
        roster = self._catalogue.roster(ModelRef(current.provider, current.model))
        voice = next((v for v in roster if v.lower() == name.lower()), None)
        if voice is None:  # None: *name* is not in this roster.
            msg = (
                f"unknown voice {name!r} for provider {current.provider!r}; "
                f"available: {self._listed(roster)}"
            )
            return Transition(current, SelectionResult.unknown_voice, msg)
        choice = VoiceChoice(
            self._catalogue, current.provider, current.model, voice
        ).triple()
        return Transition(choice, SelectionResult.ok, "")

    def nothing_usable(self, creds: frozenset[str]) -> VoiceSelection:
        """Return the reply when no provider can speak: why, one reason per provider."""
        reasons = ", ".join(
            f"{provider}: {self._unusable_reason(provider, creds)}"
            for provider in self._catalogue.providers()
        )
        return VoiceSelection(
            triple=None,
            result=SelectionResult.nothing_usable,
            reselected=False,
            message=f"no voice available: set a provider's credentials ({reasons})",
        )

    def _cascaded(self, provider: str) -> VoiceTriple | None:
        """Return *provider*'s first model and first voice; ``None`` if it has none."""
        model = self._catalogue.first_model(provider)
        roster = self._catalogue.roster(ModelRef(provider, model))
        if not roster:
            return None
        return VoiceChoice(self._catalogue, provider, model, roster[0]).triple()

    def _unusable_reason(self, provider: str, creds: frozenset[str]) -> str:
        if provider not in creds:
            return self._catalogue.unmet_reason(provider)
        return "its first model has no voices"

    @staticmethod
    def _listed(names: tuple[str, ...]) -> str:
        """Return up to ten names joined, with the total when there are more."""
        if not names:
            return "none"
        shown = ", ".join(names[:_SHOWN])
        return shown if len(names) <= _SHOWN else f"{shown} ... ({len(names)} total)"
