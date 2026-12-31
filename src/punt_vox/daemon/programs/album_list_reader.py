"""Read live album rows without holding up the daemon's event loop."""

from __future__ import annotations

import asyncio
import logging
from threading import Event
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.creation_overlay import CreationOverlay
from punt_vox.daemon.programs.types import AlbumListRow, ListRead
from punt_vox.daemon.programs.unreadable_log import UnreadableLog

if TYPE_CHECKING:
    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.catalog import Album
    from punt_vox.daemon.programs.service import ProgramService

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

    async def read(
        self,
        service: ProgramService,
        only: tuple[Album, ...] | None = None,  # None: every album in the catalog
    ) -> list[AlbumListRow]:
        """Snapshot and reconcile the catalog on its loop; read its rows off-loop."""
        await self._slot.acquire()
        stopped = Event()
        try:
            albums = service.catalog_albums() if only is None else only
            # Looked at before the read and again after it: a creation that
            # begins or ends during the read must not leave an idle album beside
            # a track count that predates its last tracks.
            # Keyed by id: a sync may rename an album's folder during the read.
            overlays = {a.id: CreationOverlay(service, a) for a in albums}
            work = asyncio.get_running_loop().run_in_executor(
                None, self._read_snapshot, albums, stopped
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
        return self._current_rows(service, reads, overlays, self._unreadable_log)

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
        failures = manifest.failed_parts()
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
        cls,
        service: ProgramService,
        reads: list[ListRead],
        overlays: dict[AlbumId, CreationOverlay],
        seen: UnreadableLog,
    ) -> list[AlbumListRow]:
        """Skip removed or replaced albums and report faults for current entries.

        Runs on the loop, and reads no disk: the catalog was brought in step
        with the folders when the listing began. The creations' memory of
        unrecorded tracks is not in any manifest, so it joins each row from the
        overlay taken before the read and one taken now (see
        :class:`CreationOverlay`).
        """
        rows: list[AlbumListRow] = []
        for album, row in reads:
            if not service.catalog.holds(album):
                continue
            if isinstance(row, str):
                seen.report(album, row)
                row = cls._unreadable(album, row)
            else:
                seen.clear(album)
            CreationOverlay(service, album).apply(row, overlays[album.id])
            rows.append(row)
        return rows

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
