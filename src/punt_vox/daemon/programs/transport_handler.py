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
_NOT_READY: Final = CommandOutcome.rejected(
    "The audio player is not ready; nothing moved."
)
# Why each control that can be refused while something plays, or is about to, was.
_WHILE_PLAYING: Final = {
    _NEXT: CommandOutcome.rejected("No next track."),
    _SKIP_BACK: _NOT_READY,
    _SKIP_FORWARD: _NOT_READY,
}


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
        if self._service.transport.will_play:
            return _WHILE_PLAYING.get(self._wire_type, _NOTHING_PLAYING)
        return _NOTHING_PLAYING
