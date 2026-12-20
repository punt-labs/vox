"""The ``program_stop`` wire handler -- stop playback and go idle."""

from __future__ import annotations

from typing import final

from punt_vox.daemon.programs.command_handler import ProgramCommandHandler

__all__ = ["StopHandler"]


@final
class StopHandler(ProgramCommandHandler):
    """Handle ``program_stop``: stop playback; every creation carries on."""

    __slots__ = ()
    _wire_type = "program_stop"

    def _run(self, _msg: dict[str, object], /) -> None:
        """Stop what plays (no fields to parse)."""
        self._service.stop()
