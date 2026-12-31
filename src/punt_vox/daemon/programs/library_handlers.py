"""Wire handlers that export and delete a saved album.

Each is a thin adapter over :class:`MusicLibrary`: parse the album, drive the one
library call, and reply through :class:`WireReply` so every rejection is
id-stamped and audit-logged at WARNING. The album is the message's ``program``, by
id or by name; it is a key of the catalog, never treated as a path.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon._parse import WireMessage
from punt_vox.daemon.programs.album_export_reader import AlbumExportReader
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.library import MusicLibrary

__all__ = ["GetHandler", "RemoveHandler"]

# The library failures a handler turns into a clean wire reply rather than a torn
# socket. They split by fault-vs-error: a bad request/precondition (ValueError)
# is a client rejection audited as ``error``; a deleted album dir (LookupError)
# or a filesystem fault (OSError) is a server-side operational failure audited as
# ``fault``. ``WireReply.reject_or_fault`` applies that split in one place so both
# handlers classify identically.
_LIBRARY_FAILURES = (ValueError, LookupError, OSError)


@final
class GetHandler:
    """Handle ``program_get``: describe the parts of the album to copy."""

    __slots__ = ("_library",)
    _library: MusicLibrary

    def __new__(cls, library: MusicLibrary) -> Self:
        """Create a get handler over *library*."""
        self = super().__new__(cls)
        self._library = library
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Catalog-resolve the album id and reply with its on-disk name and parts."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            program = WireMessage(msg).optional_str("program")
            if not program:
                await reply.error("get requires a program")
                return
            album_id = self._library.named(program).id
            contents = await AlbumExportReader(self._library).export(album_id)
        except _LIBRARY_FAILURES as exc:
            await reply.reject_or_fault(exc)
            return
        await reply.send(contents.wire())


@final
class RemoveHandler:
    """Handle ``program_remove``: delete an album, whatever is using it."""

    __slots__ = ("_forget", "_library", "_release")
    _library: MusicLibrary
    _release: Callable[[Album], Awaitable[None]]
    _forget: Callable[[AlbumId], None]

    def __new__(
        cls,
        library: MusicLibrary,
        release: Callable[[Album], Awaitable[None]],
        forget: Callable[[AlbumId], None],
    ) -> Self:
        """Create a remove handler.

        Args:
            library: Deletes the album.
            release: Stops whatever uses the album, before it is deleted.
            forget: Drops what is kept in memory for it, once it is deleted.
        """
        self = super().__new__(cls)
        self._library = library
        self._release = release
        self._forget = forget
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Catalog-resolve the album id, stop its making and playing, delete it."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            program = WireMessage(msg).optional_str("program")
            if not program:
                await reply.error("remove requires a program")
                return
            found = self._library.named(program)
            album_id = found.id
            await self._release(found)
            self._library.remove(album_id)
            self._forget(album_id)
        except _LIBRARY_FAILURES as exc:
            await reply.reject_or_fault(exc)
            return
        await reply.send({"type": "removed", "album_id": album_id.value})
