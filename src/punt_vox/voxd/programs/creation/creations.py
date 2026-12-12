"""The running music creations -- each its own task, none cancelled by playback."""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.programs.change_signal import ChangeSignal
from punt_vox.voxd.programs.creation.album_ledger import AlbumLedger
from punt_vox.voxd.programs.creation.creation_run import CreationRun
from punt_vox.voxd.programs.creation.part_attempts import STORE_FAULTS, PartAttempts
from punt_vox.voxd.programs.creation.unrecorded_track import UnrecordedTrack

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.voxd.programs.creation.album_request import AlbumRequest
    from punt_vox.voxd.programs.part_entry import PartEntry
    from punt_vox.voxd.programs.producer import Producer
    from punt_vox.voxd.programs.sleeper import Sleeper

__all__ = ["Creations"]

logger = logging.getLogger(__name__)


@final
class Creations:
    """Start creations and keep them running until each has made every part.

    A creation makes the missing tracks of one album, up to ``parts_at_once``
    of them at a time, starting them in ascending index order. Creations run in
    parallel with each other and with playback: nothing in this class reads the
    playback state, and nothing outside it can stop a creation -- only the
    daemon's own shutdown cancels the tasks. Each finished track is in the
    manifest the moment it is made, so playback sees it at its next pick.
    """

    __slots__ = (
        "_changes",
        "_gate",
        "_ledgers",
        "_parts_at_once",
        "_producer",
        "_scrub",
        "_sleeper",
        "_tasks",
    )
    _producer: Producer
    _sleeper: Sleeper
    _parts_at_once: Callable[[], int]
    _scrub: Callable[[str], str]
    _changes: ChangeSignal  # fired as each track ends; unwired until attached
    _tasks: set[asyncio.Task[None]]
    _gate: asyncio.Semaphore  # provider requests in flight, across all creations
    # Album locator -> the tracks held by its creations and those unrecorded.
    _ledgers: dict[str, AlbumLedger]

    def __new__(
        cls,
        producer: Producer,
        sleeper: Sleeper,
        parts_at_once: Callable[[], int],
        scrub: Callable[[str], str],
    ) -> Self:
        """Create the registry.

        ``parts_at_once`` supplies the tracks made at a time, read by
        :meth:`parts_at_once`; ``scrub`` removes host paths from the failure
        reasons the creations record.
        """
        self = super().__new__(cls)
        self._producer = producer
        self._sleeper = sleeper
        self._parts_at_once = parts_at_once
        self._scrub = scrub
        self._changes = ChangeSignal()
        self._tasks = set()
        self._gate = asyncio.Semaphore(1)  # resized by _admit before any use
        self._ledgers = {}
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired as each track ends, so a display redraws its count."""
        self._changes = changes

    def parts_at_once(self) -> int:
        """Return how many tracks a creation makes at a time, from the settings.

        Read before anything is minted or held, so a settings file that cannot
        be read or holds a bad value refuses the request with nothing to undo.

        Raises:
            ValueError: If the settings file holds an invalid value.
            OSError: If the settings file cannot be read.
        """
        return self._parts_at_once()

    def start(
        self, locator: str, request: AlbumRequest, parts_at_once: int
    ) -> tuple[int, ...]:
        """Start making the album's missing tracks; return their indices at once.

        Returns without waiting for any track. An album with nothing missing
        starts nothing and returns an empty tuple.
        """
        # A ledger is kept only while it holds something: one is filed here
        # just as tracks are held, never for an album with nothing to make.
        self._admit(parts_at_once)
        ledger = self._ledgers.get(locator) or AlbumLedger()
        self._restore(ledger, request)
        indices = request.missing(ledger.taken())
        if not indices:
            self._file(locator, ledger)
            return indices
        # Build every spec before holding an index: a read that fails here
        # must leave nothing held with no task to release it.
        specs = tuple(request.spec_for(i) for i in indices)
        ledger.hold(indices)
        self._ledgers[locator] = ledger
        attempts = PartAttempts(
            self._producer, self._sleeper, request.store, self._scrub
        )
        run = CreationRun(locator, attempts, ledger, self._gate)
        task = asyncio.create_task(run.run(specs, self._changes.emit))
        self._tasks.add(task)
        task.add_done_callback(partial(self._on_done, locator, indices))
        logger.info(
            "music: creating %d tracks for %s, %d at a time",
            len(indices),
            locator,
            parts_at_once,
        )
        return indices

    def _admit(self, parts_at_once: int) -> None:
        """Size the request limit all creations share, while none is running.

        One limit for the daemon, not one per creation, keeps parallel
        creations from multiplying the provider request rate; it is rebuilt
        only when idle so a changed setting applies without cutting in on a
        run that holds permits.
        """
        if not self._tasks:
            self._gate = asyncio.Semaphore(parts_at_once)

    def locators(self) -> frozenset[str]:
        """Return the albums a creation is writing into right now."""
        return frozenset(
            locator for locator, ledger in self._ledgers.items() if ledger.is_busy
        )

    def held(self, locator: str) -> int:
        """Return how many of the album's tracks creations are making now."""
        ledger = self._ledgers.get(locator)
        return 0 if ledger is None else ledger.held_count()

    def unmade(self, locator: str) -> dict[int, str]:
        """Return the tracks an outage left unmade, with the last reason each."""
        ledger = self._ledgers.get(locator)
        return {} if ledger is None else ledger.unmade()

    def unrecorded(self, locator: str) -> tuple[UnrecordedTrack, ...]:
        """Return the album's tracks whose outcome could not be written."""
        ledger = self._ledgers.get(locator)
        return () if ledger is None else ledger.unrecorded()

    def tracked(self) -> frozenset[str]:
        """Return the albums with any creation bookkeeping held in memory."""
        return frozenset(self._ledgers)

    def forget_except(self, live: frozenset[str]) -> None:
        """Drop the bookkeeping of every idle album not in ``live``.

        The catalog calls this through its change signal, so an album removed
        from the catalog takes its unrecorded tracks with it. A busy album is
        kept: removal refuses an album a creation is writing into.
        """
        for locator in tuple(self._ledgers):
            if locator not in live and not self._ledgers[locator].is_busy:
                del self._ledgers[locator]

    async def join(self) -> None:
        """Wait until every creation started so far has ended."""
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _on_done(
        self, locator: str, indices: tuple[int, ...], task: asyncio.Task[None]
    ) -> None:
        """Forget a finished creation, logging any error that escaped it.

        A track's own failures, and a store write that failed for one track,
        are handled inside the run; what reaches here is a bug in the run
        itself. The tracks it never reached stay unmade -- no manifest entry --
        so ``music list`` counts them and a later ``music on`` makes them; only
        this task's held indices are released, so the album is not "being made".
        """
        self._tasks.discard(task)
        try:
            self._release_after_error(locator, indices, task)
        finally:
            self._ledgers = {k: v for k, v in self._ledgers.items() if not v.is_empty}

    def _release_after_error(
        self, locator: str, indices: tuple[int, ...], task: asyncio.Task[None]
    ) -> None:
        """Log the error that ended ``task`` and release the tracks it still held."""
        if task.cancelled() or (exc := task.exception()) is None:
            return
        logger.error("music: a creation stopped on an error", exc_info=exc)
        if (ledger := self._ledgers.get(locator)) is not None:
            ledger.abandon(indices, f"creation stopped: {type(exc).__name__}: {exc}")

    def _file(self, locator: str, ledger: AlbumLedger) -> None:
        """Keep ``ledger`` while it holds something worth keeping."""
        if not ledger.is_empty:
            self._ledgers[locator] = ledger

    def _restore(self, ledger: AlbumLedger, request: AlbumRequest) -> None:
        """Record the tracks already made but not recorded; tell the display."""
        # A track whose write failed is written again, so audio already paid for
        # plays once storage recovers; it is never made a second time.
        repaired = self._repair(ledger, request)
        # A track a stopped daemon made but never recorded is recorded now,
        # not made, and paid for, a second time.
        recovered = self._write(
            ledger, request, request.unrecorded_audio(ledger.taken())
        )
        if repaired or recovered:
            # No creation task ends for these tracks, so a display is told here.
            self._changes.emit()

    def _repair(self, ledger: AlbumLedger, request: AlbumRequest) -> bool:
        """Write again each track the ledger lost; one that lands leaves the ledger.

        Returns whether any track was recorded.
        """
        recorded = False
        for track in ledger.unrecorded():
            try:
                request.store.record(track.entry)
            except STORE_FAULTS as exc:
                logger.warning(
                    "music: still cannot record track %d: %s", track.index, exc
                )
            else:
                ledger.recovered(track.index)
                recorded = True
        return recorded

    def _write(
        self, ledger: AlbumLedger, request: AlbumRequest, entries: tuple[PartEntry, ...]
    ) -> bool:
        """Record ``entries``; one that cannot be written joins the ledger's lost.

        Returns whether any entry was recorded.
        """
        recorded = False
        for entry in entries:
            try:
                request.store.record(entry)
            except STORE_FAULTS as exc:
                logger.exception("music: could not record track %d", entry.index)
                reason = self._scrub(PartAttempts.fault_text(exc, request.store))
                ledger.lose(UnrecordedTrack.of(entry, reason))
            else:
                recorded = True
        return recorded

    def shutdown(self) -> None:
        """Cancel every creation's task: the daemon is stopping."""
        for task in tuple(self._tasks):
            task.cancel()
