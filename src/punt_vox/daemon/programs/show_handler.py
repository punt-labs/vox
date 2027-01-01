"""The ``program_show`` wire handler -- one program's parts, and what it lacks."""

from __future__ import annotations

import asyncio
import logging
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
from punt_vox.daemon.wire_text import SafeText

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.album_list_reader import AlbumListReader
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.library import MusicLibrary
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.service import ProgramService

__all__ = ["ShowHandler"]

logger = logging.getLogger(__name__)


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
        parts = (_part(n, directory, entry) for n, entry in enumerate(ready, start=1))
        failed = (
            PartFault(entry.index, FaultState.FAILED, entry.reason or "")
            for entry in manifest.failed_parts()
        )
        return tuple(parts), tuple(failed)


def _track(fault: PartFault) -> int:
    return fault.track


def _part(number: int, directory: Path, entry: PartEntry) -> PartView:
    """Return the part as its file describes it.

    The manifest gives the prompt where the file has none. A part whose file cannot
    be read is still listed, with the reason.
    """
    tags, unreadable = AudioTags(), ""
    try:
        tags = _tags(directory, entry)
    except AUDIO_FAULTS as exc:
        logger.warning("music: no tags read from %s: %s", entry.file, exc)
        unreadable = _reason(exc)
    return PartView(
        number,
        entry.index,
        tags.track_title(entry.file, entry.index),
        entry.duration_ms,
        tags.prompt or entry.prompt or "",
        tags.origin,
        unreadable,
    )


def _tags(directory: Path, entry: PartEntry) -> AudioTags:
    """Return the tags of the part's file.

    Music from elsewhere may have none. A track with a prompt in the manifest was
    made by vox, which tags its tracks: without tags it lost them, or the disk
    failed when they were written.

    Raises:
        MutagenError: If the tags are damaged.
        OSError: If the file cannot be read.
        ValueError: If a track that vox made has no tags.
    """
    tags = read_tags(directory / entry.file)
    if entry.prompt and tags == AudioTags():
        msg = "the file has no tags"
        raise ValueError(msg)
    return tags


def _reason(exc: Exception) -> str:
    """Return why a file's tags cannot be read, without the path of the file.

    The path is in the text of a disk fault, and in that of a mutagen error that
    wraps one.
    """
    disk = exc if isinstance(exc, OSError) else exc.__context__
    if isinstance(disk, OSError) and disk.strerror:
        return disk.strerror
    return SafeText.scrub(str(exc)) or "the tags are damaged"
