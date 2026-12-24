"""Fill the provider, model and voice a speech request leaves unset."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.core.types.no_voice_error import NoVoiceAvailableError
from punt_vox.core.types.voice_selection import SelectionResult

if TYPE_CHECKING:
    from punt_vox.core.types.synthesis import SynthesisSpec
    from punt_vox.core.types.voice_selection import VoiceSelection, VoiceTriple

__all__ = ["HeldChoices", "SpeechDefaults"]


class HeldChoices(Protocol):
    """What speech reads: the choice held for a request's repo."""

    def held_for(self, repo: str | None) -> VoiceSelection:
        """Return the whole choice in force for *repo* (``None``: the machine)."""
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
        if spec.provider and spec.model is not None and spec.voice:
            return spec
        # The read may fetch a roster from a provider's API, so it runs in a thread.
        reply = await asyncio.to_thread(self._selector.held_for, spec.repo)
        held = reply.triple
        if held is None:
            raise NoVoiceAvailableError(reply.message)
        if spec.provider and spec.provider.lower() != held.provider.lower():
            return spec
        self._require_ready(reply)
        return SpeechDefaults._filled(spec, held)

    @staticmethod
    def _require_ready(reply: VoiceSelection) -> None:
        """Reject an unavailable saved destination before sending any speech."""
        if reply.result not in (SelectionResult.ok, SelectionResult.reselected):
            raise NoVoiceAvailableError(reply.message)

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
