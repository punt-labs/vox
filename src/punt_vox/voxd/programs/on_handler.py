"""The ``program_on`` wire handler -- start a music creation from authored prompts."""

from __future__ import annotations

from typing import final

from punt_vox.types_programs.prompts import PromptSet
from punt_vox.voxd.programs.command_handler import ProgramCommandHandler

__all__ = ["OnHandler"]


@final
class OnHandler(ProgramCommandHandler):
    """Handle ``program_on``: bind or mint an album and start making its tracks.

    The reply goes out as soon as the creation has started; no track is
    waited for and nothing that plays is touched.
    """

    __slots__ = ()
    _wire_type = "program_on"

    def _run(self, msg: dict[str, object], /) -> None:
        """Parse style/vibe/name/prompts and start the creation."""
        self._service.create(
            style=self._opt_str(msg, "style"),
            vibe=self._opt_str(msg, "vibe"),
            name=self._opt_str(msg, "name"),
            prompts=PromptSet.from_wire(msg),
        )
