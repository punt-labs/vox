"""One creation: an album's tracks made a few at a time, each index released."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.programs.creation.part_attempts import STORE_FAULTS
from punt_vox.voxd.programs.creation.unrecorded_track import UnrecordedTrackError

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.voxd.programs.creation.album_ledger import AlbumLedger
    from punt_vox.voxd.programs.creation.part_attempts import PartAttempts
    from punt_vox.voxd.programs.producer import PartSpec

__all__ = ["CreationRun"]

logger = logging.getLogger(__name__)


@final
class CreationRun:
    """Make one album's tracks, ``parts_at_once`` at a time.

    ``ledger`` holds the album's indices; each track's index is released when
    that track ends, however it ends -- made, failed, unrecordable, or
    cancelled while still waiting for its turn. A track whose outcome could not
    be written is remembered in the ledger.
    """

    __slots__ = ("_attempts", "_gate", "_ledger", "_locator")
    _locator: str
    _attempts: PartAttempts
    _ledger: AlbumLedger
    _gate: asyncio.Semaphore

    def __new__(
        cls,
        locator: str,
        attempts: PartAttempts,
        ledger: AlbumLedger,
        parts_at_once: int,
    ) -> Self:
        """Create the run for the album at ``locator``."""
        self = super().__new__(cls)
        self._locator = locator
        self._attempts = attempts
        self._ledger = ledger
        self._gate = asyncio.Semaphore(parts_at_once)
        return self

    async def run(
        self, specs: tuple[PartSpec, ...], on_track_ended: Callable[[], None]
    ) -> None:
        """Make every spec; return once each track has ended.

        ``on_track_ended`` is called as each track ends, however it ends, so
        a display can show the new count without waiting for a later event.
        """
        # The semaphore admits waiters in arrival order, so tracks start in
        # ascending index order even though they may finish in any order.
        async with asyncio.TaskGroup() as group:
            for spec in specs:
                group.create_task(self._make_one(spec, on_track_ended))
        logger.info("music: creation for %s ended", self._locator)

    async def _make_one(
        self, spec: PartSpec, on_track_ended: Callable[[], None]
    ) -> None:
        """Make one track, then release its index whatever became of it.

        The release wraps the gate too: a track still waiting for its turn when
        the daemon stops must not leave its index held, or the album would stay
        "being made" with nothing making it. A track whose outcome could not be
        written is this track's loss alone -- the sibling tracks carry on.
        """
        try:
            async with self._gate:
                await self._attempts.make(spec)
        except UnrecordedTrackError as exc:
            logger.error("music: %s of %s", exc.track.describe(), self._locator)
            self._ledger.lose(exc.track)
        except STORE_FAULTS:
            logger.exception(
                "music: could not record track %d of %s", spec.index, self._locator
            )
        finally:
            self._ledger.release(spec.index)
            on_track_ended()
