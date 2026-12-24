"""A client's ``select_voice`` request, as the daemon applies it to a choice."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.voice_request import (
    InvalidSelectionRequestError,
    SelectionRequest,
    VoiceField,
)
from punt_vox.daemon._parse import WireMessage

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.types.voice_selection import VoiceTriple
    from punt_vox.daemon.voice_selection.cascade import Transition, VoiceCascade

__all__ = ["VoiceRequest"]

type _Move = Callable[[VoiceCascade, VoiceTriple, str, frozenset[str]], Transition]

# One move of the cascade for each field a request can name.
_MOVES: Final[dict[VoiceField, _Move]] = {
    VoiceField.read: lambda cascade, current, _name, _creds: cascade.read(current),
    VoiceField.provider: lambda cascade, current, name, creds: cascade.set_provider(
        current, name, creds
    ),
    VoiceField.model: lambda cascade, current, name, _creds: cascade.set_model(
        current, name
    ),
    VoiceField.voice: lambda cascade, current, name, _creds: cascade.set_voice(
        current, name
    ),
}


@final
class VoiceRequest:
    """A :class:`SelectionRequest` the daemon turns into a move of one choice."""

    __slots__ = ("_request",)

    _request: SelectionRequest

    def __new__(cls, request: SelectionRequest) -> Self:
        """Create a daemon request over the client's *request*."""
        self = super().__new__(cls)
        self._request = request
        return self

    @classmethod
    def from_wire(cls, msg: dict[str, object]) -> Self:
        """Read the optional fields of a ``select_voice`` frame.

        Raises:
            InvalidSelectionRequestError: If a field is not a string, more than
                one choice field is named, or the repo is empty.
        """
        frame = WireMessage(msg)
        try:
            return cls(
                SelectionRequest(
                    provider=frame.present_str("provider"),
                    model=frame.present_str("model"),
                    voice=frame.present_str("voice"),
                    repo=frame.present_str("repo"),
                )
            )
        except InvalidSelectionRequestError:
            raise
        except ValueError as exc:  # a field that is not a string
            raise InvalidSelectionRequestError(str(exc)) from exc

    @property
    def repo(self) -> str | None:  # None: the machine default.
        """Return the repo root the request comes from, if it names one."""
        return self._request.root

    def switches_from(self, current: VoiceTriple) -> bool:
        """Return whether the user explicitly chose a different destination."""
        provider = self._request.provider
        return provider is not None and provider.lower() != current.provider

    def replaces_voice(self, current: VoiceTriple) -> bool:
        """Allow a valid new model or voice to repair a withdrawn selection."""
        field = self._request.field
        if field is VoiceField.model:
            return self._request.name != current.model
        return field is VoiceField.voice

    def transition(
        self, cascade: VoiceCascade, current: VoiceTriple, creds: frozenset[str]
    ) -> Transition:
        """Apply the one named field to *current* under *creds*."""
        move = _MOVES[self._request.field]
        return move(cascade, current, self._request.name, creds)
