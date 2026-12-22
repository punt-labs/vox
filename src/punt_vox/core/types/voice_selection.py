"""The values a ``select_voice`` exchange carries: a triple, a result code, a reply."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, final

from punt_vox.core.types.programs.wire import JsonObject

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.models import ModelTable
    from punt_vox.core.types.provider_protocols import TTSProvider

__all__ = ["ModelRef", "SelectionResult", "VoiceSelection", "VoiceTriple"]


class SelectionResult(StrEnum):
    """How the daemon answered a selection request."""

    ok = "ok"
    no_credentials = "noCredentials"
    empty_roster = "emptyRoster"
    unknown_model = "unknownModel"
    unknown_voice = "unknownVoice"
    nothing_usable = "nothingUsable"
    reselected = "reselected"


@final
@dataclass(frozen=True, slots=True)
class ModelRef:
    """A provider and one of its models; the model is empty when it has none."""

    provider: str
    model: str

    def resolved_in(self, table: ModelTable) -> str:
        """Return the full model name for the shorthand or full name in ``model``.

        Raises:
            ValueError: If the provider has no model of that name.
        """
        return table.for_provider(self.provider).resolve(self.model)

    def provider_from(self, factory: Callable[..., TTSProvider]) -> TTSProvider:
        """Return the provider *factory* builds for this model (none when empty)."""
        return factory(self.provider, model=self.model or None)


@final
@dataclass(frozen=True, slots=True)
class VoiceTriple:
    """A provider, a model and a voice, all present.

    The model is empty for a provider with no user-selectable model.
    """

    provider: str
    model: str
    voice: str

    def to_record(self) -> dict[str, object]:
        """Return the three fields as the wire and the store write them."""
        return {"provider": self.provider, "model": self.model, "voice": self.voice}

    @classmethod
    def from_record(cls, record: JsonObject) -> VoiceTriple:
        """Read the three fields of a wire frame or a stored entry.

        Raises:
            ValueError: If a field is missing or not a string.
        """
        return cls(
            record.require_str("provider"),
            record.require_str("model"),
            record.require_str("voice"),
        )


@final
@dataclass(frozen=True, slots=True)
class VoiceSelection:
    """The daemon's reply: the whole triple now held, and what happened.

    ``triple`` is absent only for ``nothingUsable``: with no usable provider
    there is nothing to hold. ``reselected`` is true when the daemon found the
    held provider had lost its credentials and chose a default again before
    answering. ``message`` is the sentence a client shows for a refusal.
    """

    triple: VoiceTriple | None  # None: nothing usable, so no voice is held.
    result: SelectionResult
    reselected: bool
    message: str

    def to_wire(self) -> dict[str, object]:
        """Return the reply frame body; a missing triple writes no triple fields."""
        body: dict[str, object] = {
            "type": "voice_selection",
            "result": self.result.value,
            "reselected": self.reselected,
            "message": self.message,
        }
        if self.triple is not None:
            body.update(self.triple.to_record())
        return body

    @classmethod
    def from_wire(cls, reply: JsonObject) -> VoiceSelection:
        """Read a reply frame.

        Raises:
            ValueError: If a field is missing or malformed, or the result code
                is not one the daemon answers with.
        """
        result = SelectionResult(reply.require_str("result"))
        triple = (
            None
            if reply.opt_str("provider") is None
            else VoiceTriple.from_record(reply)
        )
        return cls(
            triple,
            result,
            reply.require_bool("reselected"),
            reply.require_str("message"),
        )
