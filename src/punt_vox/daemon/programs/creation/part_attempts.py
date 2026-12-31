"""Make one part: up to three attempts, then write a settled outcome to the catalog."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.daemon.programs.creation.staged_track import StagedTrack, unused
from punt_vox.daemon.programs.creation.unrecorded_track import (
    UnrecordedTrack,
    UnrecordedTrackError,
)
from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.producer_errors import (
    ProducerBadInputError,
    ProducerTransientError,
    ProducerUnavailableError,
)
from punt_vox.daemon.programs.store_errors import AlbumNotFoundError

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.producer import PartSpec, Producer
    from punt_vox.daemon.programs.sleeper import Sleeper
    from punt_vox.daemon.programs.store import PartStore

__all__ = ["ATTEMPTS", "STORE_FAULTS", "PartAttempts"]

logger = logging.getLogger(__name__)

ATTEMPTS: Final = 3
"""Requests sent for one part before this creation gives up on it."""

STORE_FAULTS: Final = (OSError, ValueError, AlbumNotFoundError)
"""What a manifest write raises: disk, a torn manifest, or an album gone."""

_FIRST_WAIT_SECONDS: Final = 2.0


def _not_halted() -> str | None:
    """Return ``None``: the creation has not been stopped by a sibling."""
    return None


@final
class PartAttempts:
    """Make one part of a creation and record what became of it.

    Every failed attempt counts, whatever its cause. A transient failure waits
    and tries the same part again, the wait doubling from 2 seconds. After the
    third, the part is left unmade -- no manifest entry -- so a later creation
    makes it again: an outage is not a verdict on the prompt. Having no temporary
    folder to make the part in, as on a full disk, is such a failure. A permanent
    failure (a refused prompt) fails the part at once, because the same request
    would fail the same way. A failure no part can escape (a rejected key, an
    unpaid plan, a disk that cannot take the audio) fails no part: it ends the
    attempts and goes up to the creation, which stops. A finished part is written
    to the manifest the moment its audio is on disk, with the prompt it was made
    from; a failed part is written as failed with its reason and never
    becomes playable.
    """

    __slots__ = ("_producer", "_scrub", "_sleeper", "_store")
    _producer: Producer
    _sleeper: Sleeper
    _store: PartStore
    _scrub: Callable[[str], str]

    def __new__(
        cls,
        producer: Producer,
        sleeper: Sleeper,
        store: PartStore,
        scrub: Callable[[str], str],
    ) -> Self:
        """Create the attempts for parts of the album behind ``store``.

        ``scrub`` removes host paths from a failure's text before it is
        recorded where clients can read it.
        """
        self = super().__new__(cls)
        self._producer = producer
        self._sleeper = sleeper
        self._store = store
        self._scrub = scrub
        return self

    async def make(
        self, spec: PartSpec, halted: Callable[[], str | None] = _not_halted
    ) -> str | None:
        """Make the part ``spec`` describes and record it finished or failed.

        ``halted`` is consulted immediately before each retry is sent: once it
        returns a reason, the creation has been stopped by a provider-wide
        refusal, so the part is left unmade with that reason and no further
        request is sent.

        Returns ``None`` when the part is settled. Returns the last transient
        reason when every attempt failed, or the halt reason when a retry was
        blocked, and the part was left unmade.

        Raises:
            AlbumNotFoundError: If the album has gone before a request is sent.
            ProducerUnavailableError: If no part can be made: the provider refuses
                every one, or the audio cannot be written.
            UnrecordedTrackError: If the part's outcome could not be written.
        """
        wait = _FIRST_WAIT_SECONDS
        for attempt in range(1, ATTEMPTS + 1):
            retry_reason = await self._attempt(spec)
            if retry_reason is None:
                return None
            logger.warning(
                "music: part %d attempt %d of %d failed: %s",
                spec.index,
                attempt,
                ATTEMPTS,
                retry_reason,
            )
            if attempt == ATTEMPTS:
                logger.warning(
                    "music: part %d left unmade after %d attempts: %s",
                    spec.index,
                    ATTEMPTS,
                    retry_reason,
                )
                return retry_reason
            await self._sleeper.sleep(wait)
            wait *= 2
            if (stopped := halted()) is not None:
                logger.warning(
                    "music: part %d left unmade, creation stopped: %s",
                    spec.index,
                    stopped,
                )
                return stopped
        return None

    # None is the "settled" contract: no further attempt is wanted.
    async def _attempt(self, spec: PartSpec) -> str | None:
        """Send one request; record a final outcome or return why to try again.

        ``None`` means the part is settled -- finished or failed for good -- and
        a returned reason means a transient failure the caller may retry.
        """
        # Asked before each request: nothing is paid for an album that has gone.
        name = self._store.write_target(spec.index).name
        try:
            staged = StagedTrack(name)
        except OSError as exc:
            # This machine's fault, not the prompt's, and nothing is paid yet.
            fault = self._scrub(self.fault_text(exc, self._store))
            return f"cannot make a temporary folder: {fault}"
        try:
            await self._producer.produce(spec, staged.path)
        except ProducerTransientError as exc:
            return self._reason(self._scrub, exc, "transient")
        except ProducerBadInputError as exc:
            self._failed(spec, self._reason(self._scrub, exc, "permanent"))
        except ProducerUnavailableError as exc:
            reason = self._reason(self._scrub, exc, "provider unavailable")
            raise ProducerUnavailableError(reason) from exc
        except OSError as exc:
            # The next track would meet the same fault, so the creation stops.
            fault = self._scrub(self.fault_text(exc, self._store))
            raise ProducerUnavailableError(self._unsaved(staged, fault)) from exc
        except Exception as exc:
            # Each part runs as its own task, so this is the task's top: an
            # unexpected error is a bug, logged with its trace and recorded as the
            # part's failure rather than lost with the task.
            logger.exception("music: unexpected error making part %d", spec.index)
            self._failed(spec, self._scrub(f"{type(exc).__name__}: {exc}"))
        else:
            await self._finished(spec, staged)
        return None

    @staticmethod
    def _unsaved(staged: StagedTrack, fault: str) -> str:
        """Return why a track was not saved, and leave what there is of its audio.

        Audio that could not be tagged is whole and paid for, so it stays on disk
        and the reason says where.
        """
        if not staged.path.exists():
            return f"cannot write a track's audio: {fault}"
        return (
            f"a track was made but could not be tagged ({fault}); "
            f"its audio is in {staged.keep()}"
        )

    def give_up(self, spec: PartSpec, exc: Exception) -> None:
        """Record ``spec`` failed with ``exc``'s type and message: a bug raised it.

        Raises:
            UnrecordedTrackError: If the failure cannot be written either.
        """
        self._failed(spec, self._scrub(f"{type(exc).__name__}: {exc}"))

    async def _finished(self, spec: PartSpec, staged: StagedTrack) -> None:
        """Save the finished part, and write its length and prompt to the manifest."""
        length = await asyncio.to_thread(self._store.length_of, staged.path)
        entry = PartEntry(
            spec.index,
            staged.path.name,
            PartStatus.READY,
            duration_ms=length,
            prompt=spec.prompt,
        )
        self._record(entry, staged)
        logger.info("music: made part %d", spec.index)

    def _failed(self, spec: PartSpec, reason: str) -> None:
        """Write the failed part and its reason to the manifest."""
        # An entry takes the place of any with its file, which may be the user's.
        file = unused(self._store.write_target(spec.index)).name
        self._record(
            PartEntry(
                spec.index, file, PartStatus.FAILED, reason=reason, prompt=spec.prompt
            )
        )
        logger.warning("music: part %d failed: %s", spec.index, reason)

    # An audio of None: the part failed, so there is none.
    def _record(self, entry: PartEntry, audio: StagedTrack | None = None) -> None:
        """Write ``audio`` and ``entry``, trying once more if the first write fails.

        A made track's audio is already paid for, so one failed write must not
        lose it. The second write looks for the album's folder again, which may have
        been renamed during the first. A second failure is raised for the creation
        to remember, with the audio.

        Raises:
            UnrecordedTrackError: If both writes fail.
        """
        track = UnrecordedTrack.of(entry, "", audio)
        try:
            track.write_to(self._store)
        except STORE_FAULTS as first:
            logger.warning(
                "music: writing part %d failed, trying again: %s", entry.index, first
            )
            try:
                track.write_to(self._store)
            except STORE_FAULTS as exc:
                reason = self._scrub(self.fault_text(exc, self._store))
                raise UnrecordedTrackError.of(replace(track, error=reason)) from exc

    @staticmethod
    def fault_text(exc: Exception, store: PartStore) -> str:
        """Return a write fault's text with every host path already removed.

        A scrubber that scans free text stops at the first space in a path,
        leaving the rest of it behind. The paths are known here instead: the
        ``OSError`` filename fields, and the album directory and the root that
        holds it, which any other fault's message may quote. Each is replaced
        by a marker, longest first, before the text goes near a client.
        """
        if isinstance(exc, OSError) and exc.filename is not None:
            errno = f"[Errno {exc.errno}] " if exc.errno else ""
            return f"{errno}{exc.strerror}: <path>"
        try:
            album = store.write_target(1).parent
        except AlbumNotFoundError:
            return str(exc)  # the album has gone, so no path is known
        known = sorted({str(album), str(album.parent)}, key=len, reverse=True)
        text = str(exc)
        for path in known:
            text = text.replace(path, "<path>")
        return text

    @staticmethod
    def _reason(scrub: Callable[[str], str], exc: Exception, fallback: str) -> str:
        """Return the failure text, path-sanitized, as clients may read it.

        A provider message can embed an absolute path, so it crosses ``scrub``
        before it is written where any client can read it. An empty message
        falls back so the recorded reason is never blank.
        """
        return scrub(str(exc)) or fallback
