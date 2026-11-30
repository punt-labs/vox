"""One creation: an album's tracks made a few at a time, each index released."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.voxd.programs.creation.part_attempts import PartAttempts
    from punt_vox.voxd.programs.producer import PartSpec

__all__ = ["CreationRun"]

logger = logging.getLogger(__name__)


@final
class CreationRun:
    """Make one album's tracks, ``parts_at_once`` at a time.

    ``held`` is the set of indices the album's creations hold; each track's
    index leaves it when that track ends, however it ends -- made, failed,
    unrecordable, or cancelled while still waiting for its turn.
    """

    __slots__ = ("_attempts", "_gate", "_held", "_locator")
    _locator: str
    _attempts: PartAttempts
    _held: set[int]
    _gate: asyncio.Semaphore

    def __new__(
        cls, locator: str, attempts: PartAttempts, held: set[int], parts_at_once: int
    ) -> Self:
        """Create the run for the album at ``locator``."""
        self = super().__new__(cls)
        self._locator = locator
        self._attempts = attempts
        self._held = held
        self._gate = asyncio.Semaphore(parts_at_once)
        return self

    async def run(self, specs: tuple[PartSpec, ...]) -> None:
        """Make every spec; return once each track has ended."""
        # The semaphore admits waiters in arrival order, so tracks start in
        # ascending index order even though they may finish in any order.
        async with asyncio.TaskGroup() as group:
            for spec in specs:
                group.create_task(self._make_one(spec))
        logger.info("music: creation for %s ended", self._locator)

    async def _make_one(self, spec: PartSpec) -> None:
        """Make one track, then release its index whatever became of it.

        The release wraps the gate too: a track still waiting for its turn when
        the daemon stops must not leave its index held, or the album would stay
        "being made" with nothing making it. A store write that fails is this
        track's loss alone -- the sibling tracks of the creation carry on.
        """
        try:
            async with self._gate:
                await self._attempts.make(spec)
        except (OSError, ValueError):
            logger.exception(
                "music: could not record track %d of %s", spec.index, self._locator
            )
        finally:
            self._held.discard(spec.index)
