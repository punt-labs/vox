"""Fetch WebSocket handler: stream a store file to a remote client in chunks.

``get`` retrieves a store file -- a recording, or one part of a music album -- of
arbitrary total size in bounded per-frame memory. The reference is resolved and
containment-checked *once*, before any byte, then handed to :class:`ChunkedTransfer`
which streams ``fetch_begin`` -> ``chunk``* -> ``fetch_end`` (or an ``error``
terminal on a mid-stream fault). A recording is addressed by a bare ``ref``; a
music part by a catalog ``album`` id plus a bare ``part`` name, resolved inside the
catalog-resolved album directory. A hostile ref/part is refused before the first
byte and audit-logged.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self

from punt_vox.daemon._parse import WireMessage
from punt_vox.daemon.chunked_fetch import ChunkedTransfer
from punt_vox.daemon.containment import ContainmentRoot
from punt_vox.daemon.fetch_digest import FetchDigest
from punt_vox.daemon.path_status import PathStatus
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.types import MessageHandler
from punt_vox.daemon.wire_reply import WireReply

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.library import MusicLibrary
    from punt_vox.daemon.record_store import RecordStore

__all__ = ["FetchHandler"]

logger = logging.getLogger(__name__)


class FetchHandler(MessageHandler):
    """Handle 'fetch' messages: resolve a recording or album part, then stream it."""

    __slots__ = ("_digest", "_music", "_store")

    _digest: FetchDigest
    _store: RecordStore
    _music: MusicLibrary

    def __new__(cls, *, store: RecordStore, music: MusicLibrary) -> Self:
        """Create a fetch handler."""
        self = super().__new__(cls)
        self._store = store
        self._music = music
        self._digest = FetchDigest()
        return self

    async def __call__(self, msg: dict[str, object], websocket: WebSocket) -> None:
        """Resolve the reference once (containment-checked), then stream in chunks."""
        reply = WireReply(websocket, str(msg.get("id", "")))
        try:
            path, label = self._resolve_existing(msg)
        except ValueError as exc:
            await reply.error(exc)
            return
        except OSError as exc:
            # A stat fault (EACCES/EIO) on the already-contained path is a
            # server-side fault, not a missing recording: PathStatus.of lets
            # ENOENT read as absent but propagates any other OSError, so a
            # genuine access failure never masquerades as "no such recording".
            # logger.exception records the traceback; SafeFault.from_exception
            # then puts the cause on the audit line too (and relativizes an
            # in-jail store path), never leaving the failure silent.
            logger.exception("fetch op failed id=%r", reply.request_id)
            await reply.fault(exc)
            return
        await ChunkedTransfer(reply, self._digest).stream(path, label)

    def _resolve_existing(self, msg: dict[str, object]) -> tuple[Path, str]:
        """Return ``(path, echo_ref)`` for an existing regular file, or raise.

        The album library already requires a contained regular part. A recording
        reference is resolved within the store and classified separately so a
        missing recording is a client error, but an access fault propagates.
        """
        album = WireMessage(msg).optional_str("album")
        if album is not None:
            part = WireMessage(msg).optional_str("part")
            if not part:
                raise ValueError("fetch of an album requires a part")
            location = self._music.locate_part(AlbumId(album), part)
            return ContainmentRoot.part_file(location), part
        return self._resolve_recording(msg)

    def _resolve_recording(self, msg: dict[str, object]) -> tuple[Path, str]:
        ref = WireMessage(msg).optional_str("ref")
        if not ref:
            raise ValueError("fetch requires a ref or an album and part")
        path = self._store.resolve_ref(ref)
        if not PathStatus.of(path, follow_symlinks=False).is_regular_file:
            raise ValueError(f"no recording named {ref!r}")
        return path, ref
