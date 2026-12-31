"""The ``program_create`` wire handler -- start a creation from authored prompts."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.daemon.programs.command_handler import ProgramCommandHandler

if TYPE_CHECKING:
    from punt_vox.core.types.programs.control import CommandOutcome

__all__ = ["CreateHandler"]


@final
class CreateHandler(ProgramCommandHandler):
    """Handle ``program_create``: bind or mint an album and start making its tracks.

    The reply goes out as soon as the creation has started; no track is
    waited for and nothing that plays is touched. It carries the indices
    started, and when there are none, a refusal saying why.
    """

    __slots__ = ()
    _wire_type = "program_create"

    def _run(self, msg: dict[str, object], /) -> CommandOutcome:
        """Read the script out of the message and start the creation."""
        creator = self._service.creator
        return creator.create(StartRequest.from_wire(msg)).outcome()
