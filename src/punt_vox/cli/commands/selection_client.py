"""The two daemon calls the provider, model and voice commands make."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from punt_vox.core.voice_target import RosterClient

if TYPE_CHECKING:
    from punt_vox.core.types.voice_request import SelectionRequest
    from punt_vox.core.types.voice_selection import VoiceSelection

__all__ = ["SelectionClient"]


class SelectionClient(RosterClient, Protocol):
    """The daemon: ``select_voice`` changes the choice, ``voices`` lists a roster."""

    def select_voice(self, request: SelectionRequest, /) -> VoiceSelection:
        """Apply the partial *request* and return the whole choice now held."""
        ...
