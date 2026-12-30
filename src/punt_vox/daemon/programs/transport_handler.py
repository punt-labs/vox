"""One fieldless wire adapter for next, prev, pause, resume and the skips."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.types.programs.control import CommandOutcome
from punt_vox.daemon.programs.command_handler import ProgramCommandHandler

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.service import ProgramService

__all__ = ["TransportHandler"]

_NEXT: Final = "program_next"
_SKIP_BACK: Final = "program_skip_back"
_SKIP_FORWARD: Final = "program_skip_forward"
_NOTHING_PLAYING: Final = CommandOutcome.rejected("Nothing playing.")
_NO_NEXT: Final = CommandOutcome.rejected("No next track.")


@final
class TransportHandler(ProgramCommandHandler):
    """Adapt fieldless playback controls to the same wire result."""

    __slots__ = ("_action", "_wire_type")
    _action: Callable[[], bool]

    def __new__(
        cls, service: ProgramService, *, wire_type: str, action: Callable[[], bool]
    ) -> Self:
        """Bind a command to its wire type and its service operation."""
        self = super().__new__(cls, service)
        self._wire_type = wire_type
        self._action = action
        return self

    @classmethod
    def handlers(cls, service: ProgramService) -> dict[str, TransportHandler]:
        """Build the handler table for fieldless transport commands."""
        return {
            wire_type: cls(service, wire_type=wire_type, action=action)
            for wire_type, action in (
                (_NEXT, service.advance),
                ("program_prev", service.prev),
                ("program_pause", service.pause),
                ("program_resume", service.resume),
                (_SKIP_BACK, service.skip_back),
                (_SKIP_FORWARD, service.skip_forward),
            )
        }

    # None preserves the bare wire acknowledgement for an accepted command.
    def _run(self, _msg: dict[str, object], /) -> CommandOutcome | None:
        """Issue the bound transport command."""
        if self._action():
            return None
        # Next and the skips alone are refused while something plays, or is about to.
        if self._service.transport.will_play:
            if self._wire_type == _NEXT:
                return _NO_NEXT
            if self._wire_type in (_SKIP_BACK, _SKIP_FORWARD):
                return CommandOutcome.rejected(self._service.status().skip_refusal)
        return _NOTHING_PLAYING
