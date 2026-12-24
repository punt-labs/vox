"""Fill the provider, model and voice a speech request leaves unset."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.core.provider_credentials import PROVIDER_KEY_VARS
from punt_vox.core.types.no_voice_error import NoVoiceAvailableError
from punt_vox.core.types.voice_selection import SelectionResult

if TYPE_CHECKING:
    from punt_vox.core.types.synthesis import SynthesisSpec
    from punt_vox.core.types.voice_selection import VoiceSelection, VoiceTriple

__all__ = ["HeldChoices", "SpeechDefaults"]


class HeldChoices(Protocol):
    """What speech reads: the choice held for a request's repo."""

    def saved_for(self, repo: str | None) -> VoiceTriple | None:
        """Read the stored destination without contacting a provider."""
        ...

    def held_for(self, repo: str | None) -> VoiceSelection:
        """Return the whole choice in force for *repo* (``None``: the machine)."""
        ...

    def check_replacement(self, choice: VoiceTriple) -> None:
        """Check a temporary replacement without changing the saved choice."""
        ...


@final
class SpeechDefaults:
    """Speak from the choice the daemon holds for the request's repo.

    A request names a provider, a model and a voice, or leaves each unset. An
    unset field comes from the choice held for the request's repo (the machine
    default when the repo has none), read through the same selector that
    answers ``select_voice``, so one rule decides. A field the request names
    wins for that request and never changes the held choice. A held model and
    voice belong to the held provider: a request naming another provider
    inherits neither, and the provider speaks with its own defaults.
    """

    __slots__ = ("_selector",)

    _selector: HeldChoices

    def __new__(cls, selector: HeldChoices) -> Self:
        """Create defaults read from *selector*."""
        self = super().__new__(cls)
        self._selector = selector
        return self

    async def fill(self, spec: SynthesisSpec) -> SynthesisSpec:
        """Return *spec* with its unset provider, model and voice filled.

        Raises:
            NoVoiceAvailableError: If a field is unset and no provider is usable.
            OSError: If the daemon's store cannot be read or written.
        """
        if all((spec.provider, spec.model is not None, spec.voice)):
            return spec
        if spec.provider or spec.api_key:
            saved = await asyncio.to_thread(self._selector.saved_for, spec.repo)
            if (override := self._override(spec, saved)) is not None:
                return override
        return await self._inherited(spec)

    @staticmethod
    def _override(
        spec: SynthesisSpec, saved: VoiceTriple | None
    ) -> SynthesisSpec | None:
        """Use only a named or saved destination for a caller's own API key.

        The synthesis pipeline checks the provider inside the per-call key
        context. A different named provider needs no fields from the store.
        """
        if saved is None:
            return spec if all((spec.provider, spec.api_key)) else None
        if spec.provider and spec.provider.lower() != saved.provider.lower():
            return spec
        if spec.api_key and saved.provider in PROVIDER_KEY_VARS:
            return SpeechDefaults._filled(spec, saved)
        return None

    async def _inherited(self, spec: SynthesisSpec) -> SynthesisSpec:
        # The read may fetch a roster from a provider's API, so it runs in a thread.
        reply = await asyncio.to_thread(self._selector.held_for, spec.repo)
        held = reply.triple
        if held is None:
            raise NoVoiceAvailableError(reply.message)
        if spec.provider and spec.provider.lower() != held.provider.lower():
            return spec
        filled = self._filled(spec, held)
        if reply.result is SelectionResult.empty_roster:
            await self._check_replacement(filled, held, reply.message)
        elif reply.result not in (SelectionResult.ok, SelectionResult.reselected):
            raise NoVoiceAvailableError(reply.message)
        return filled

    async def _check_replacement(
        self, filled: SynthesisSpec, held: VoiceTriple, refusal: str
    ) -> None:
        """Validate the effective choice if this call replaces a retired field."""
        replacement = replace(held, model=filled.model or "", voice=filled.voice or "")
        if replacement == held:
            raise NoVoiceAvailableError(refusal)
        await asyncio.to_thread(self._selector.check_replacement, replacement)

    @staticmethod
    def _filled(spec: SynthesisSpec, held: VoiceTriple) -> SynthesisSpec:
        """Return *spec* with each unset field taken from *held*."""
        provider = spec.provider or held.provider
        model = spec.model
        if model is None:
            model = held.model or None
        voice = spec.voice
        if voice is None:
            voice = held.voice
        return replace(spec, provider=provider, model=model, voice=voice)
