"""The ``program_on`` wire handler -- start a music creation from authored prompts."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.programs.command_handler import ProgramCommandHandler

if TYPE_CHECKING:
    from punt_vox.core.types.programs.control import CommandOutcome

__all__ = ["OnHandler"]


@final
class OnHandler(ProgramCommandHandler):
    """Handle ``program_on``: bind or mint an album and start making its tracks.

    The reply goes out as soon as the creation has started; no track is
    waited for and nothing that plays is touched. It carries the indices
    started, and when there are none, a refusal saying why.
    """

    __slots__ = ()
    _wire_type = "program_on"

    def _run(self, msg: dict[str, object], /) -> CommandOutcome:
        """Parse style/vibe/name/prompts and start the creation."""
        request = StartRequest(
            style=self._opt_str(msg, "style"),
            vibe=self._opt_str(msg, "vibe"),
            name=self._opt_str(msg, "name"),
            prompts=PromptSet.from_wire(msg),
        )
        creator = self._service.creator
        return creator.create(request).outcome()
