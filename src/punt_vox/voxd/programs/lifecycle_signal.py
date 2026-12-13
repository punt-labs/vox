"""The ``TurnOff`` control signal: stop playback and go idle."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from punt_vox.voxd.programs.source_projection import SourceProjection

if TYPE_CHECKING:
    from punt_vox.voxd.programs.active_context import ActiveContext
    from punt_vox.voxd.programs.control_channel import ControlChannel
    from punt_vox.voxd.programs.idle_playback import IdlePlayback
    from punt_vox.voxd.programs.playback_source import PlaybackSource

__all__ = ["TurnOff"]


@final
@dataclass(frozen=True, slots=True)
class TurnOff:
    """Stop playback by retargeting the channel to the idle source.

    Playback only: a creation writing into the album that was playing carries
    on, because nothing here knows of creation.
    """

    channel: ControlChannel
    context: ActiveContext
    idle: IdlePlayback

    @property
    def interrupts(self) -> bool:
        """Turn-off stops playback now."""
        return True

    @property
    def projection(self) -> SourceProjection:
        """Return the idle source this stop leaves, spanning no album."""
        return SourceProjection.idle()

    def apply(self, _source: PlaybackSource, /) -> bool:
        """Retarget the channel to idle and clear the active context."""
        self.channel.retarget(self.idle)
        self.context.clear()
        return True
