"""The ``SwitchSelection`` control signal -- retarget playback to a Selection.

Playing a Selection (an album, a ``(style, vibe)`` pair, or a style/vibe union)
replaces *which* source the daemon animates with a :class:`SelectionPlayback`.
The swap is a :class:`ControlSignal` posted to the single
:class:`ControlChannel` writer, so it is serialised with every other mutation.
It touches no creation: a creation writing into the selected albums carries on,
and playback reads its finished tracks from the catalog. The seeded
:class:`SelectionPlayback` already begins at its first track.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from punt_vox.voxd.programs.source_projection import SourceProjection

if TYPE_CHECKING:
    from punt_vox.voxd.programs.active_context import ActiveContext, ActiveSelection
    from punt_vox.voxd.programs.control_channel import ControlChannel
    from punt_vox.voxd.programs.playback_source import PlaybackSource
    from punt_vox.voxd.programs.selection_playback import SelectionPlayback

__all__ = ["SwitchSelection"]


@final
@dataclass(frozen=True, slots=True)
class SwitchSelection:
    """Retarget the daemon to a freshly seeded Selection.

    ``playback`` is the cursor over the resolved Selection; ``active`` is the
    backing context that resolves each Part's opaque locator to a directory
    under root.
    """

    channel: ControlChannel
    context: ActiveContext
    playback: SelectionPlayback
    active: ActiveSelection

    @property
    def interrupts(self) -> bool:
        """A switch stops whatever was playing at once and begins the replay."""
        return True

    @property
    def projection(self) -> SourceProjection:
        """Return the active source this switch leaves, spanning its albums."""
        return SourceProjection(
            is_active=True, locators=self.playback.selection.locators
        )

    def apply(self, _source: PlaybackSource, /) -> bool:
        """Retarget the channel and context to the seeded replay Selection.

        The prior source (the positional argument) is discarded outright,
        whether it was idle or another Selection.
        """
        self.channel.retarget(self.playback)
        self.context.switch(self.active)
        return True
