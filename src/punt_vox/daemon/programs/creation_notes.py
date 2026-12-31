"""Build the creation lines ``music status`` shows from the album list rows."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_list_reader import AlbumListReader
    from punt_vox.daemon.programs.service import ProgramService
    from punt_vox.daemon.programs.types import AlbumListRow

__all__ = ["NOTES_WAIT_SECONDS", "CreationNotes"]

logger = logging.getLogger(__name__)

NOTES_WAIT_SECONDS: Final = 1.0
"""Longest a status call waits for the catalog scan behind its creation notes."""


@final
class CreationNotes:
    """Say which albums are being made and which hold failed or lost tracks."""

    __slots__ = ("_reader", "_service")
    _reader: AlbumListReader
    _service: ProgramService

    def __new__(cls, reader: AlbumListReader, service: ProgramService) -> Self:
        """Create the notes for the catalog ``reader`` lists, given the ``service``."""
        self = super().__new__(cls)
        self._reader = reader
        self._service = service
        return self

    async def read(self) -> tuple[str, ...]:
        """Return the notes for the catalog, or none when it cannot be read.

        The notes are extra: a fault reading them, or a scan that takes longer
        than ``NOTES_WAIT_SECONDS``, must not take playback status away from a
        client, so it is logged and the status goes out without them.
        """
        try:
            async with asyncio.timeout(NOTES_WAIT_SECONDS):
                return self.of(await self._reader.read(self._service))
        except TimeoutError:
            logger.warning(
                "music status: still reading the catalog after %.1fs;"
                " creation notes skipped",
                NOTES_WAIT_SECONDS,
            )
            return ()
        except Exception:
            logger.exception("music status: creation notes unavailable")
            return ()

    @classmethod
    def of(cls, rows: list[AlbumListRow]) -> tuple[str, ...]:
        """Return one line per fault or creation under way, albums in list order."""
        return tuple(line for row in rows for line in cls._lines(row))

    @classmethod
    def _lines(cls, row: AlbumListRow) -> list[str]:
        """Return the lines one album contributes, each led by its handle."""
        handle = row["name"] or f"{row['style']}--{row['vibe']}"
        found = (
            cls._making(row, handle),
            cls._unreadable(row, handle),
            cls._failed(row, handle),
            cls._unmade(row, handle),
        )
        return [line for line in found if line] + [
            f"{handle}: {line}" for line in row["unrecorded"]
        ]

    @staticmethod
    def _making(row: AlbumListRow, handle: str) -> str:
        """Return the line for an album being made, or nothing."""
        return f"making: {handle}" if row["making"] else ""

    @staticmethod
    def _unreadable(row: AlbumListRow, handle: str) -> str:
        """Return the line for an album whose manifest cannot be read, or nothing."""
        error = row["error"]
        return "" if error is None else f"{handle}: unreadable: {error}"

    @staticmethod
    def _failed(row: AlbumListRow, handle: str) -> str:
        """Return the line for failed tracks, or nothing."""
        if not row["failed"]:
            return ""
        last = row["last_failure"] or "-"
        return f"{handle}: {row['failed']} track(s) failed (last: {last})"

    @staticmethod
    def _unmade(row: AlbumListRow, handle: str) -> str:
        """Return the line for tracks left unmade, with how to retry, or nothing."""
        if not row["unmade"]:
            return ""
        why = f" ({row['last_unmade']})" if row["last_unmade"] else ""
        unmade = f"{handle}: {row['unmade']} track(s) not made{why}"
        return f"{unmade}; run music create to retry"
