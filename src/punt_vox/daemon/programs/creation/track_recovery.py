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
    from punt_vox.daemon.programs.store import PartStore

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

    @staticmethod
    def repair(
        ledger: AlbumLedger, store: PartStore, recorded: Callable[[], None]
    ) -> None:
        """Write again each track the ledger lost; one that lands leaves the ledger.

        Audio already paid for then plays once storage recovers. No creation task
        ends for such a track, so ``recorded`` is how a display hears of it: it is
        called if any track landed.
        """
        lost = ledger.unrecorded()
        for track in lost:
            try:
                track.write_to(store)
            except STORE_FAULTS as exc:
                logger.warning(
                    "music: still cannot record track %d: %s", track.index, exc
                )
            else:
                ledger.recovered(track.index)
        if len(ledger.unrecorded()) < len(lost):
            recorded()

    def recover(
        self,
        ledger: AlbumLedger,
        request: AlbumRequest,
        recorded: Callable[[], None],
    ) -> None:
        """Record the tracks of ``request`` a stopped daemon made but did not record.

        ``recorded`` is called if any landed or an unmade one is there after all. One
        that cannot be written is kept as unrecorded, so the next request tries again.
        """
        landed = False
        for entry in request.unrecorded_audio():
            try:
                request.store.record(entry)
            except STORE_FAULTS as exc:
                logger.exception("music: could not record track %d", entry.index)
                reason = self._scrub(PartAttempts.fault_text(exc, request.store))
                ledger.lose(UnrecordedTrack.of(entry, reason))
            else:
                landed = True
        made = {(e.index, e.prompt or "") for e in request.store.manifest().parts}
        if ledger.forget_made(made, request.own_lacking()) or landed:
            recorded()
