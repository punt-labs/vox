"""The running music creations -- each its own task, none cancelled by playback."""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.change_signal import ChangeSignal
from punt_vox.daemon.programs.creation.album_ledger import AlbumLedger
from punt_vox.daemon.programs.creation.creation_run import CreationRun
from punt_vox.daemon.programs.creation.part_attempts import PartAttempts
from punt_vox.daemon.programs.creation.track_recovery import TrackRecovery

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from punt_vox.daemon.programs.album_id import AlbumId
    from punt_vox.daemon.programs.creation.album_request import AlbumRequest
    from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrack
    from punt_vox.daemon.programs.producer import Producer
    from punt_vox.daemon.programs.sleeper import Sleeper

__all__ = ["Creations"]

logger = logging.getLogger(__name__)


@final
class Creations:
    """Start creations and keep them running until each has made every part.

    A creation makes the missing tracks of one album, up to ``parts_at_once``
    of them at a time, starting them in ascending index order. Creations run in
    parallel with each other and with playback: nothing in this class reads the
    playback state. A creation is cancelled only when its album is removed or
    the daemon shuts down. Each finished track is in the
    manifest the moment it is made, so playback sees it at its next pick.
    """

    __slots__ = (
        "_changes",
        "_gate",
        "_ledgers",
        "_parts_at_once",
        "_producer",
        "_recovery",
        "_scrub",
        "_sleeper",
        "_tasks",
    )
    _producer: Producer
    _recovery: TrackRecovery
    _sleeper: Sleeper
    _parts_at_once: Callable[[], int]
    _scrub: Callable[[str], str]
    _changes: ChangeSignal  # fired as each track ends; unwired until attached
    _tasks: dict[asyncio.Task[None], AlbumId]  # each creation -> its album
    _gate: asyncio.Semaphore  # provider requests in flight, across all creations
    # Album -> the tracks held by its creations and those unrecorded.
    _ledgers: dict[AlbumId, AlbumLedger]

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
        self._recovery = TrackRecovery(scrub)
        self._changes = ChangeSignal()
        self._tasks = {}
        self._gate = asyncio.Semaphore(1)  # resized by _admit before any use
        self._ledgers = {}
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired as each track ends, so a display redraws its count."""
        self._changes = changes

    def check_settings(self) -> None:
        """Refuse a settings file that cannot be read or holds a bad value.

        Called before anything is minted or held, so a bad file refuses the
        request with nothing to undo.

        Raises:
            ValueError: If the settings file holds an invalid value.
            OSError: If the settings file cannot be read.
        """
        self._parts_at_once()

    def start(
        self, album_id: AlbumId, request: AlbumRequest, *, adds: bool = False
    ) -> tuple[int, ...]:
        """Start making the album's missing tracks; return their indices at once.

        Returns without waiting for any track. An album with nothing missing
        starts nothing and returns an empty tuple. ``adds`` says the album may hold
        tracks of other scripts or files of the user's: its tracks are then told
        apart by their prompts, not by their numbers.

        Raises:
            OSError: If the settings file cannot be read or the album's folder
                cannot be listed. Nothing is made then.
        """
        # A ledger is kept only while it holds something: one is filed here
        # just as tracks are held, never for an album with nothing to make.
        parts_at_once = self._parts_at_once()
        self._admit(parts_at_once)
        ledger = self._ledgers.get(album_id) or AlbumLedger()
        self._recovery.repair(ledger, request.store, self._changes.emit)
        request = request.lacking(ledger, adds=adds)
        self._recovery.recover(ledger, request, self._changes.emit)
        indices = request.missing(ledger.taken())
        if not indices:
            self._file(album_id, ledger)
            return indices
        # Build every spec before holding an index: a read that fails here
        # must leave nothing held with no task to release it.
        specs = request.specs_for(indices, ledger.held())
        ledger.hold(specs)
        self._ledgers[album_id] = ledger
        attempts = PartAttempts(
            self._producer, self._sleeper, request.store, self._scrub
        )
        run = CreationRun(album_id.value, attempts, ledger, self._gate)
        task = asyncio.create_task(run.run(specs, self._changes.emit))
        self._tasks[task] = album_id
        task.add_done_callback(partial(self._on_done, album_id, indices))
        logger.info(
            "music: creating %d tracks for %s, %d at a time",
            len(indices),
            album_id,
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

    def making(self) -> frozenset[AlbumId]:
        """Return the albums a creation is writing into right now."""
        return frozenset(
            album for album, ledger in self._ledgers.items() if ledger.is_busy
        )

    def held(self, album_id: AlbumId) -> int:
        """Return how many of the album's tracks creations are making now."""
        ledger = self._ledgers.get(album_id)
        return 0 if ledger is None else ledger.held_count()

    def unmade(self, album_id: AlbumId) -> dict[int, str]:
        """Return the tracks an outage left unmade, with the last reason each."""
        ledger = self._ledgers.get(album_id)
        return {} if ledger is None else ledger.unmade()

    def unrecorded(self, album_id: AlbumId) -> tuple[UnrecordedTrack, ...]:
        """Return the album's tracks whose outcome could not be written."""
        ledger = self._ledgers.get(album_id)
        return () if ledger is None else ledger.unrecorded()

    def tracked(self) -> frozenset[AlbumId]:
        """Return the albums with any creation bookkeeping held in memory."""
        return frozenset(self._ledgers)

    def forget(self, album_id: AlbumId) -> None:
        """Drop a removed album's bookkeeping, and the paid audio it keeps.

        Only for an album the user removed. One the catalog merely misses may be
        a folder on its way to another name, and its tracks are paid for.
        """
        self._ledgers.pop(album_id, None)

    async def cancel(self, album_id: AlbumId) -> None:
        """Stop making the album's tracks; return once its tasks have ended.

        By then its tracks are released too, and the album is not being made.

        A provider request already sent cannot be recalled: its thread ends by
        itself, and finds no folder to write its audio into.
        """
        while tasks := [t for t, made in self._tasks.items() if made == album_id]:
            for task in tasks:
                task.cancel()
            await _ended(tasks)

    async def join(self) -> None:
        """Wait until every creation started so far has ended and is released."""
        await _ended(self._tasks)

    def _on_done(
        self, album_id: AlbumId, indices: tuple[int, ...], task: asyncio.Task[None]
    ) -> None:
        """Forget a finished creation, logging any error that escaped it.

        A track's own failures, and a store write that failed for one track,
        are handled inside the run; what reaches here is a bug in the run
        itself. The tracks it never reached stay unmade -- no manifest entry --
        so ``music list`` counts them and a later ``music create`` makes them; only
        this task's held indices are released, so the album is not "being made".
        """
        self._tasks.pop(task)
        try:
            self._release_what_is_left(album_id, indices, task)
        finally:
            self._ledgers = {k: v for k, v in self._ledgers.items() if not v.is_empty}

    def _release_what_is_left(
        self, album_id: AlbumId, indices: tuple[int, ...], task: asyncio.Task[None]
    ) -> None:
        """Release the tracks ``task`` still held, logging the error that ended it.

        One cancelled before its first step has released none of them itself.
        """
        ledger = self._ledgers.get(album_id, AlbumLedger())
        if task.cancelled():
            for index in indices:
                ledger.release(index)
        elif (exc := task.exception()) is not None:
            logger.error("music: a creation stopped on an error", exc_info=exc)
            ledger.abandon(indices, f"creation stopped: {type(exc).__name__}: {exc}")

    def _file(self, album_id: AlbumId, ledger: AlbumLedger) -> None:
        """Keep ``ledger`` while it holds something worth keeping."""
        if not ledger.is_empty:
            self._ledgers[album_id] = ledger

    def shutdown(self) -> None:
        """Cancel every creation's task, and leave unsaved audio on disk.

        The daemon is stopping, and only its memory knows of a track whose album
        could not be written: the log says where the paid audio is.
        """
        for task in tuple(self._tasks):
            task.cancel()
        for album_id, ledger in self._ledgers.items():
            for track in ledger.unrecorded():
                if track.audio is not None:
                    logger.error(
                        "music: track %d of %s was not saved; its audio is in %s",
                        track.index,
                        album_id.value,
                        track.audio.keep(),
                    )


async def _ended(tasks: Iterable[asyncio.Task[None]]) -> None:
    """Wait until ``tasks`` have ended and their done callbacks have run.

    ``gather`` returns at once, without a turn of the event loop, when every task
    has ended already. The callbacks of one that ended just now are still queued
    then, and the turn given here comes after them.
    """
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.sleep(0)
