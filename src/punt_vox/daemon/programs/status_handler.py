"""The ``program_status`` wire handler -- the authoritative status surface.

Reads the daemon's live :class:`ProgramStatus` on every call and returns it,
never a cached copy: a client asking "what is playing?" gets exactly what the
daemon holds, so no server-side shadow can drift. Reading a log is not a
strategy for a client -- both failure surfaces (program-level and per-Part)
cross the wire here.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.creation_notes import CreationNotes

if TYPE_CHECKING:
    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.album_list_reader import AlbumListReader
    from punt_vox.daemon.programs.service import ProgramService

__all__ = ["StatusHandler"]


@final
class StatusHandler:
    """Handle ``program_status``: reply with the daemon's authoritative status."""

    __slots__ = ("_reader", "_service")
    _reader: AlbumListReader
    _service: ProgramService

    def __new__(cls, service: ProgramService, reader: AlbumListReader) -> Self:
        """Create a status handler that lists albums through the shared ``reader``."""
        self = super().__new__(cls)
        self._reader = reader
        self._service = service
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Reply with the current Program status, read fresh."""
        # The notes are awaited first: the playback snapshot is taken after the
        # wait, never before it, so it is as fresh as the reply it travels in.
        notes = await CreationNotes.read(self._reader, self._service)
        status = replace(self._service.status(), creation=notes)
        await websocket.send_json(
            {
                "type": "program_status",
                "id": str(msg.get("id", "")),
                "status": status.to_dict(),
            }
        )
