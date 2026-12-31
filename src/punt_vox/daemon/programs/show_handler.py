"""The ``program_show`` wire handler -- one program's parts, and what it lacks."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.control import ProgramSummary
from punt_vox.core.types.programs.program_view import (
    FaultState,
    PartFault,
    PartView,
    ProgramView,
)
from punt_vox.core.types.programs.wire import JsonObject
from punt_vox.daemon._parse import WireMessage
from punt_vox.daemon.programs.audio_tags import AudioTags
from punt_vox.daemon.programs.mp3_file import AUDIO_FAULTS, read_tags
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.album_list_reader import AlbumListReader
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.library import MusicLibrary
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.service import ProgramService

__all__ = ["ShowHandler"]


@final
class ShowHandler:
    """Handle ``program_show``: reply with the parts and the faults of one program.

    It stores nothing: the row is the one ``program_list`` gives, the parts come
    from the album's manifest and the titles from the audio files.
    """

    __slots__ = ("_library", "_reader", "_service")
    _library: MusicLibrary
    _reader: AlbumListReader
    _service: ProgramService

    def __new__(
        cls, service: ProgramService, library: MusicLibrary, reader: AlbumListReader
    ) -> Self:
        """Create a handler that reads the program's row through ``reader``."""
        self = super().__new__(cls)
        self._library = library
        self._reader = reader
        self._service = service
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Find the program by id or name and reply with its parts and faults."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            program = WireMessage(msg).optional_str("program")
            if not program:
                await reply.error("show requires a program")
                return
            view = await self._view(self._library.named(program))
        except (ValueError, LookupError, OSError) as exc:
            await reply.reject_or_fault(exc)
            return
        await reply.send({"type": "program_show", **view.to_wire()})

    async def _view(self, album: Album) -> ProgramView:
        """Return what is known of ``album``; an unreadable one has its row alone.

        Raises:
            ValueError: If the album was removed while it was read.
            OSError: If its manifest cannot be read.
        """
        gone = f"no album named {album.id.value!r}"
        rows = await self._reader.read(self._service, (album,))
        if not rows:
            raise ValueError(gone)
        summary = ProgramSummary.from_wire(JsonObject(dict(rows[0]), "program"))
        if summary.error is not None:
            return ProgramView(summary, (), ())
        try:
            parts, faults = await asyncio.to_thread(self._read, album)
        except LookupError as exc:
            raise ValueError(gone) from exc
        unmade = self._service.creator.unmade(album.id)
        faults += tuple(
            PartFault(i, FaultState.UNMADE, why) for i, why in unmade.items()
        )
        return ProgramView(summary, parts, tuple(sorted(faults, key=_track)))

    def _read(self, album: Album) -> tuple[tuple[PartView, ...], tuple[PartFault, ...]]:
        """Read the finished parts and the failed tracks from disk, blocking."""
        manifest = album.read()
        directory = self._library.album_dir(album)
        ready = [entry for entry in manifest.parts if entry.is_ready]
        parts = (
            PartView(n, entry.index, _title(directory, entry), entry.duration_ms)
            for n, entry in enumerate(ready, start=1)
        )
        failed = (
            PartFault(entry.index, FaultState.FAILED, entry.reason or "")
            for entry in manifest.failed_parts()
        )
        return tuple(parts), tuple(failed)


def _track(fault: PartFault) -> int:
    return fault.track


def _title(directory: Path, entry: PartEntry) -> str:
    """Return the title in the part's file; its number when the file has none."""
    try:
        tags = read_tags(directory / entry.file)
    except AUDIO_FAULTS:
        tags = AudioTags()  # the player logs why; the part is still worth listing
    return tags.track_title(entry.file, entry.index)
