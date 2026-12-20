"""Record the tracks an album already paid for but never wrote to the catalog."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.programs.creation.part_attempts import STORE_FAULTS, PartAttempts
from punt_vox.daemon.programs.creation.unrecorded_track import UnrecordedTrack

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.programs.creation.album_ledger import AlbumLedger
    from punt_vox.daemon.programs.creation.album_request import AlbumRequest
    from punt_vox.daemon.programs.part_entry import PartEntry

__all__ = ["TrackRecovery"]

logger = logging.getLogger(__name__)


@final
class TrackRecovery:
    """Write again the tracks whose outcome is not in the album's manifest.

    Two kinds qualify: a track whose write failed (the ledger holds it as
    unrecorded) and a track a stopped daemon made but never recorded (its
    audio is on disk). Either is recorded, never made and paid for again.
    """

    __slots__ = ("_scrub",)
    _scrub: Callable[[str], str]

    def __new__(cls, scrub: Callable[[str], str]) -> Self:
        """Bind ``scrub``, which removes host paths from a recorded failure reason."""
        self = super().__new__(cls)
        self._scrub = scrub
        return self

    def restore(
        self,
        ledger: AlbumLedger,
        request: AlbumRequest,
        recorded: Callable[[], None],
    ) -> None:
        """Record every recoverable track of the album; call ``recorded`` if any landed.

        No creation task ends for a recovered track, so ``recorded`` is how a
        display hears of it. A track that still cannot be written stays in (or
        joins) the ledger's unrecorded tracks, so the next request tries again.
        """
        # A track whose write failed is written again, so audio already paid for
        # plays once storage recovers; it is never made a second time.
        repaired = self._repair(ledger, request)
        # A track a stopped daemon made but never recorded is recorded now,
        # not made, and paid for, a second time.
        recovered = self._write(
            ledger, request, request.unrecorded_audio(ledger.taken()), self._scrub
        )
        if repaired or recovered:
            recorded()

    @staticmethod
    def _repair(ledger: AlbumLedger, request: AlbumRequest) -> bool:
        """Write again each track the ledger lost; one that lands leaves the ledger."""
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

    @staticmethod
    def _write(
        ledger: AlbumLedger,
        request: AlbumRequest,
        entries: tuple[PartEntry, ...],
        scrub: Callable[[str], str],
    ) -> bool:
        """Record ``entries``; one that cannot be written joins the ledger's lost."""
        recorded = False
        for entry in entries:
            try:
                request.store.record(entry)
            except STORE_FAULTS as exc:
                logger.exception("music: could not record track %d", entry.index)
                reason = scrub(PartAttempts.fault_text(exc, request.store))
                ledger.lose(UnrecordedTrack.of(entry, reason))
            else:
                recorded = True
        return recorded
