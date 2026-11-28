"""Why a sealed handoff is partial, or that nothing makes it so."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.voxd.voice_call.call_outcome import CallEnd

if TYPE_CHECKING:
    from punt_vox.voxd.voice_call.call_outcome import CallOutcome

__all__ = ["PartialReason"]

_HUNG_UP: Final = "the caller hung up before the agent closed the call"


@final
class PartialReason:
    """The first thing that keeps a call's handoff from being complete."""

    __slots__ = ("_has_unconfirmed", "_is_stored", "_outcome", "_unanswered")
    _outcome: CallOutcome
    _unanswered: list[str]  # The asked questions nobody answered or postponed.
    _has_unconfirmed: bool  # A note was still pending when the call ended.
    _is_stored: bool  # The handoff file holds the latest notes.

    def __new__(
        cls,
        outcome: CallOutcome,
        unanswered: list[str],
        *,
        has_unconfirmed: bool,
        is_stored: bool = True,
    ) -> Self:
        """Weigh how ``outcome`` ended against what the call left unsettled."""
        self = super().__new__(cls)
        self._outcome = outcome
        self._unanswered = unanswered
        self._has_unconfirmed = has_unconfirmed
        self._is_stored = is_stored
        return self

    def text(self) -> str | None:
        """Return the reason for partial, or ``None`` when the handoff is complete."""
        if self._outcome.state == "failed":
            return f"the call failed: {self._outcome.error}"
        if self._outcome.ended_by is not CallEnd.AGENT:
            return _HUNG_UP
        if self._unanswered:
            return f"questions not answered: {', '.join(self._unanswered)}"
        if self._has_unconfirmed:
            return "a note was not confirmed before the call ended"
        if not self._is_stored:
            return "the handoff file could not be written, so its notes may be lost"
        return None
