"""Project the daemon's active source into a client-facing ``ProgramStatus``."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.playback_fault import PlaybackFault, PlaybackFaultKind
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.programs.status_sources import SelectionStatus

if TYPE_CHECKING:
    from punt_vox.daemon.programs.active_context import ActiveSelection
    from punt_vox.daemon.programs.source_slot import SourceSlot
    from punt_vox.daemon.programs.status_sources import (
        EngineStatus,
        Place,
        TrackFaultSource,
    )

__all__ = ["StatusProjection"]


@final
class StatusProjection:
    """Read the live source and faults into a base ``ProgramStatus`` (pre-pause).

    Split out of :class:`~punt_vox.daemon.programs.service.ProgramService` so the
    "what is playing?" projection is one cohesive responsibility: it reads the
    slot's current source and the standing faults fresh per call and never
    caches, so a status read always reflects the daemon's true state. The
    service overlays the transport ``paused`` flag on the result.

    ``process`` holds the fault of the one mpv process and its position; ``track``
    holds the last fault of a load; one about another track than the playing one is
    not shown.
    """

    __slots__ = ("_process", "_slot", "_track")
    _slot: SourceSlot
    _process: EngineStatus
    _track: TrackFaultSource

    def __new__(
        cls,
        slot: SourceSlot,
        process: EngineStatus,
        track: TrackFaultSource,
    ) -> Self:
        """Create a status projection."""
        self = super().__new__(cls)
        self._slot = slot
        self._process = process
        self._track = track
        return self

    def of(self, active: ActiveSelection) -> ProgramStatus:
        """Return the active source's base status (before the paused overlay)."""
        source = self._slot.source
        if not isinstance(source, SelectionStatus):
            return ProgramStatus.idle()
        place = source.place()
        now = self._now_playing(place)
        status = ProgramStatus.radio(active.name, now, self._fault(source))
        is_unlisted = now is None and source.stopped_reason is None
        return replace(
            status,
            format=active.kind,
            unlisted=is_unlisted,
            title=active.title,
            position=self._process.position_for(source.playing),
            has_next=place.has_next,
        )

    def _fault(self, source: SelectionStatus) -> PlaybackFault | None:
        """Return the standing fault a client sees, process-level first.

        The one persistent mpv process is the more serious failure -- missing,
        crashed, or given up -- so a process fault outranks a per-part track
        error, and both outrank a selection that stopped for want of tracks.
        Every one is surfaced through ``playback_error``, never a log-only signal.
        """
        if (process := self._process.fault) is not None:
            return process
        # A stopped selection plays no track, so a last track error is stale.
        if (stopped := source.stopped_reason) is not None:
            return PlaybackFault.process_level(
                stopped, PlaybackFaultKind.NOTHING_TO_PLAY
            )
        if (track := self._track.fault_for(source.playing)) is not None:
            return track
        if (unreadable := source.read_fault) is None:
            return None
        return PlaybackFault.process_level(
            unreadable, PlaybackFaultKind.ALBUM_UNREADABLE
        )

    @staticmethod
    def _now_playing(place: Place) -> NowPlaying | None:
        """Return the "Part N of M" view of *place*, or ``None`` with no number.

        ``N`` is the playing track's 1-based position in the selection and ``M``
        is the selection's size, so ``N <= M`` always holds.
        """
        if place.number is None:
            return None
        return NowPlaying(index=place.number, of=place.of)
