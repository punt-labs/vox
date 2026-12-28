"""One creation: an album's tracks made a few at a time, each index released."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrackError
from punt_vox.daemon.programs.producer_errors import ProducerUnavailableError
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.creation.album_ledger import AlbumLedger
    from punt_vox.daemon.programs.creation.part_attempts import PartAttempts
    from punt_vox.daemon.programs.producer import PartSpec

__all__ = ["CreationRun"]

logger = logging.getLogger(__name__)


@final
class CreationRun:
    """Make one album's tracks, ``parts_at_once`` at a time.

    ``ledger`` holds the album's indices; each track's index is released when
    that track ends, however it ends -- made, failed, unrecordable, or
    cancelled while still waiting for its turn. A track whose outcome could not
    be written is remembered in the ledger. When the provider says it can make no
    track (a rejected key, an empty plan), or the album has gone, the run stops
    sending requests: the tracks not yet made are left unmade with that reason.
    """

    __slots__ = ("_attempts", "_gate", "_halt", "_ledger", "_locator")
    _locator: str
    # None: the run has not stopped; else why it did.
    _halt: str | None
    _attempts: PartAttempts
    _ledger: AlbumLedger
    _gate: asyncio.Semaphore

    def __new__(
        cls,
        locator: str,
        attempts: PartAttempts,
        ledger: AlbumLedger,
        gate: asyncio.Semaphore,
    ) -> Self:
        """Create the run for the album the log calls ``locator``."""
        self = super().__new__(cls)
        self._locator = locator
        self._attempts = attempts
        self._ledger = ledger
        self._gate = gate
        self._halt = None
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

    async def _settle(self, spec: PartSpec) -> None:
        """Make one track; a bug that raises fails this track alone.

        Raises:
            UnrecordedTrackError: If the track's outcome could not be written.
        """
        if self._halt is None:
            await self._attempt(spec)
        else:
            self._leave(spec.index, self._halt)

    async def _attempt(self, spec: PartSpec) -> None:
        """Send the requests for ``spec``; stop the run if none can succeed.

        Raises:
            UnrecordedTrackError: If the track's outcome could not be written.
        """
        try:
            reason = await self._attempts.make(spec, self._halt_reason)
            self._leave(spec.index, reason)
        except UnrecordedTrackError:
            raise
        except (ProducerUnavailableError, AlbumNotFoundError) as exc:
            self._stop(spec.index, exc)
        except Exception as exc:
            logger.exception("music: track %d of %s failed", spec.index, self._locator)
            self._attempts.give_up(spec, exc)

    def _halt_reason(self) -> str | None:
        """Return why the run stopped, or ``None`` while it goes on."""
        return self._halt

    def _stop(
        self, index: int, exc: ProducerUnavailableError | AlbumNotFoundError
    ) -> None:
        """Stop the run: ``exc`` says why no track can be made."""
        logger.error("music: %s stopped, no track can be made: %s", self._locator, exc)
        self._halt = str(exc)
        self._leave(index, self._halt)

    def _leave(self, index: int, reason: str | None) -> None:
        """Remember why an outage left track ``index`` unmade; ``None`` means it was."""
        if reason is not None:
            self._ledger.leave_unmade(index, reason)

    async def _make_one(
        self, spec: PartSpec, on_track_ended: Callable[[], None]
    ) -> None:
        """Make one track, then release its index whatever became of it.

        The release wraps the gate too: a track still waiting for its turn when
        the daemon stops must not leave its index held, or the album would stay
        "being made" with nothing making it. A track whose outcome could not be
        written is this track's loss alone -- the sibling tracks carry on. A
        track that raises is a bug: it alone is recorded failed with the
        error's text. A track left unmade by an outage is remembered with the
        reason, so a later creation makes it again.
        """
        try:
            async with self._gate:
                await self._settle(spec)
        except UnrecordedTrackError as exc:
            logger.error("music: %s of %s", exc.track.describe(), self._locator)
            self._ledger.lose(exc.track)
        finally:
            self._ledger.release(spec.index)
            on_track_ended()
