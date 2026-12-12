"""Read live album rows without holding up the daemon's event loop."""

from __future__ import annotations

import asyncio
import logging
from threading import Event
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.programs.types import AlbumListRow, ListRead
from punt_vox.voxd.programs.unreadable_log import UnreadableLog

if TYPE_CHECKING:
    from punt_vox.voxd.programs.catalog import Album
    from punt_vox.voxd.programs.service import ProgramService

__all__ = ["AlbumListReader"]

logger = logging.getLogger(__name__)


@final
class AlbumListReader:
    """Give catalog listings one worker and stop cancelled scans between albums."""

    __slots__ = ("_slot", "_unreadable_log")
    _slot: asyncio.Lock
    _unreadable_log: UnreadableLog

    def __new__(cls) -> Self:
        """Create a reader shared by requests to one daemon."""
        self = super().__new__(cls)
        self._slot = asyncio.Lock()
        self._unreadable_log = UnreadableLog()
        return self

    async def read(self, service: ProgramService) -> list[AlbumListRow]:
        """Snapshot and reconcile the catalog on its loop; read its rows off-loop."""
        await self._slot.acquire()
        stopped = Event()
        try:
            work = asyncio.get_running_loop().run_in_executor(
                None, self._read_snapshot, service.catalog_albums(), stopped
            )
        except BaseException:
            self._slot.release()
            raise
        work.add_done_callback(self._release_slot)
        try:
            reads = await asyncio.shield(work)
        except asyncio.CancelledError:
            stopped.set()
            work.add_done_callback(self._report_abandoned_failure)
            raise
        return self._current_rows(service, reads, self._unreadable_log)

    def _release_slot(self, _: asyncio.Future[list[ListRead]]) -> None:
        self._slot.release()

    @staticmethod
    def _report_abandoned_failure(work: asyncio.Future[list[ListRead]]) -> None:
        if not work.cancelled() and (error := work.exception()) is not None:
            logger.error("Abandoned catalog read failed", exc_info=error)

    @classmethod
    def _read_snapshot(cls, albums: tuple[Album, ...], stop: Event) -> list[ListRead]:
        reads: list[ListRead] = []
        for album in albums:
            if stop.is_set():
                break
            reads.append((album, cls._read_or_error(album)))
        return reads

    @classmethod
    def _read_or_error(cls, album: Album) -> AlbumListRow | str:
        """Isolate a broken album so the rest of the listing survives."""
        try:
            return cls._row(album)
        except (LookupError, OSError, ValueError) as error:
            return f"{type(error).__name__}: {cls._cause(error)}"

    @staticmethod
    def _cause(error: LookupError | OSError | ValueError) -> str:
        """Return why a read failed, without the file path an ``OSError`` carries."""
        if isinstance(error, OSError) and error.strerror:
            return f"[Errno {error.errno}] {error.strerror}"
        return str(error)

    @staticmethod
    def _row(album: Album) -> AlbumListRow:
        """Count Parts from the live manifest; a creation adds them after startup."""
        manifest = album.read()
        tags = manifest.tags
        # Entries are in index order, so the last failure is the highest index.
        failures = [entry for entry in manifest.parts if not entry.is_ready]
        return AlbumListRow(
            id=manifest.id.value,
            format=manifest.format.label,
            style=tags.style,
            vibe=tags.vibe,
            name=tags.name,
            ready=len(manifest.ready_parts()),
            total=len(manifest.parts),
            failed=len(failures),
            last_failure=failures[-1].reason if failures else None,
            unrecorded=[],
            error=None,
            making=False,
            unmade=0,
            last_unmade=None,
            created=manifest.created.isoformat(),
        )

    @classmethod
    def _current_rows(
        cls, service: ProgramService, reads: list[ListRead], seen: UnreadableLog
    ) -> list[AlbumListRow]:
        """Skip removed or replaced albums and report faults for current entries.

        Runs on the loop, where the creations' memory of unrecorded tracks
        lives: those are not in any manifest, so they join each row here.
        """
        rows: list[AlbumListRow] = []
        for album, row in reads:
            if service.catalog.by_id(album.id) is not album:
                continue
            if isinstance(row, str):
                seen.report(album.id.value, album.locator, row)
                row = cls._unreadable(album, row)
            else:
                seen.clear(album.locator)
            cls._overlay_creation(service, album, row)
            rows.append(row)
        return rows

    @staticmethod
    def _overlay_creation(
        service: ProgramService, album: Album, row: AlbumListRow
    ) -> None:
        """Fill the creation fields from the daemon's live memory of the album.

        Read in one go on the loop, where the creations run, so the counts agree
        with each other. ``unmade`` counts only what a creation of this daemon
        left unmade: an album made any other way (``music new``) has none, and a
        track that finishes is never counted unmade.
        """
        locator = album.locator
        why = service.unmade(locator)
        row["making"] = service.held(locator) > 0
        row["unmade"] = len(why)
        row["last_unmade"] = why[max(why)] if why else None
        row["unrecorded"] = [track.describe() for track in service.unrecorded(locator)]

    @staticmethod
    def _unreadable(album: Album, error: str) -> AlbumListRow:
        """Return the row of an album whose manifest could not be read.

        The tags and id come from the catalog's snapshot, taken when the album
        was scanned; the counts are unknown, so they are zero.
        """
        manifest = album.manifest
        return AlbumListRow(
            id=manifest.id.value,
            format=manifest.format.label,
            style=manifest.tags.style,
            vibe=manifest.tags.vibe,
            name=manifest.tags.name,
            ready=0,
            total=0,
            failed=0,
            last_failure=None,
            unrecorded=[],
            error=error,
            making=False,
            unmade=0,
            last_unmade=None,
            created=manifest.created.isoformat(),
        )
