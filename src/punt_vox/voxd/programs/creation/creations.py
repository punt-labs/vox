"""The running music creations -- each its own task, none cancelled by playback."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.programs.creation.part_attempts import PartAttempts

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.voxd.daemon_settings import DaemonSettings
    from punt_vox.voxd.programs.creation.album_request import AlbumRequest
    from punt_vox.voxd.programs.producer import PartSpec, Producer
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

    __slots__ = ("_producer", "_reserved", "_settings", "_sleeper", "_tasks")
    _producer: Producer
    _sleeper: Sleeper
    _settings: Callable[[], DaemonSettings]
    _tasks: set[asyncio.Task[None]]
    # Album locator -> the track indices a running creation holds for it.
    _reserved: defaultdict[str, set[int]]

    def __new__(
        cls,
        producer: Producer,
        sleeper: Sleeper,
        settings: Callable[[], DaemonSettings],
    ) -> Self:
        """Create the registry; ``settings`` is read as each creation starts."""
        self = super().__new__(cls)
        self._producer = producer
        self._sleeper = sleeper
        self._settings = settings
        self._tasks = set()
        self._reserved = defaultdict(set)
        return self

    def start(self, locator: str, request: AlbumRequest) -> tuple[int, ...]:
        """Start making the album's missing tracks; return their indices at once.

        Returns without waiting for any track. An album with nothing missing
        starts nothing and returns an empty tuple.
        """
        indices = request.missing(self._reserved[locator])
        if not indices:
            return indices
        self._reserved[locator].update(indices)
        specs = tuple(request.spec_for(i) for i in indices)
        parts_at_once = self._settings().parts_at_once
        attempts = PartAttempts(self._producer, self._sleeper, request.store)
        task = asyncio.create_task(self._run(locator, specs, attempts, parts_at_once))
        self._tasks.add(task)
        task.add_done_callback(self._on_done)
        logger.info(
            "music: creating %d tracks for %s, %d at a time",
            len(indices),
            locator,
            parts_at_once,
        )
        return indices

    def locators(self) -> frozenset[str]:
        """Return the albums a creation is writing into right now."""
        return frozenset(locator for locator, held in self._reserved.items() if held)

    async def join(self) -> None:
        """Wait until every creation started so far has ended."""
        while self._tasks:
            await asyncio.wait(tuple(self._tasks))

    def _on_done(self, task: asyncio.Task[None]) -> None:
        """Forget a finished creation, logging any error that escaped it.

        A part's own failures are recorded in the manifest; what reaches here is
        a store write that failed, which would otherwise vanish with the task.
        """
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("music: a creation stopped on an error", exc_info=exc)

    def shutdown(self) -> None:
        """Cancel every creation's task: the daemon is stopping."""
        for task in tuple(self._tasks):
            task.cancel()

    async def _run(
        self,
        locator: str,
        specs: tuple[PartSpec, ...],
        attempts: PartAttempts,
        parts_at_once: int,
    ) -> None:
        """Make every spec, ``parts_at_once`` at a time, releasing each index."""
        gate = asyncio.Semaphore(parts_at_once)

        async def make_one(spec: PartSpec) -> None:
            async with gate:
                try:
                    await attempts.make(spec)
                finally:
                    self._reserved[locator].discard(spec.index)

        # The semaphore admits waiters in arrival order, so tracks start in
        # ascending index order even though they may finish in any order.
        async with asyncio.TaskGroup() as group:
            for spec in specs:
                group.create_task(make_one(spec))
        logger.info("music: creation for %s ended", locator)
