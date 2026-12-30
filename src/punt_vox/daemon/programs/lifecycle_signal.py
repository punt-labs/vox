"""The ``TurnOff`` control signal: stop playback and go idle."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.daemon.programs.active_context import ActiveContext
    from punt_vox.daemon.programs.idle_playback import IdlePlayback
    from punt_vox.daemon.programs.playback_source import PlaybackSource
    from punt_vox.daemon.programs.source_slot import SourceSlot

__all__ = ["TurnOff"]


@final
@dataclass(frozen=True, slots=True)
class TurnOff:
    """Stop playback by retargeting the channel to the idle source.

    Playback only: a creation writing into the album that was playing carries
    on, because nothing here knows of creation.
    """

    channel: SourceSlot
    context: ActiveContext
    idle: IdlePlayback
    fault: PlaybackFault | None = None  # why the last track did not play; else None

    @property
    def interrupts(self) -> bool:
        """Turn-off stops playback now."""
        return True

    @property
    def leaves(self) -> PlaybackSource:
        """Return the source this stop leaves: the idle one."""
        return self.idle

    def apply(self, _source: PlaybackSource, /) -> bool:
        """Retarget the channel to idle and clear the active context."""
        self.channel.retarget(self.idle)
        self.context.clear(self.fault)
        return True
