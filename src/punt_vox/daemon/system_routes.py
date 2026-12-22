"""Build the daemon's system routes: chime, voices, voice selection, health, probe.

These five routes share nothing with synthesis or programs. Assembling them
here, with the chime collaborators they need, keeps the handler registry's
fan-out within the module coupling limit: it imports one name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.chimes import ChimeResolver
from punt_vox.daemon.dedup import ChimeDedup
from punt_vox.daemon.mic_probe import MicProbeHandler
from punt_vox.daemon.system_handlers import ChimeHandler, HealthHandler, VoicesHandler
from punt_vox.daemon.voice_selection.handler import SelectVoiceHandler

if TYPE_CHECKING:
    from punt_vox.daemon.call_line import CallLine
    from punt_vox.daemon.health import DaemonHealth
    from punt_vox.daemon.output_health import OutputHealth
    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.types import MessageHandler

__all__ = ["SystemRoutes"]


@final
class SystemRoutes:
    """The system routes, holding the queue, call line, health and output health."""

    __slots__ = ("_call_line", "_health", "_output_health", "_playback")
    _playback: PlaybackQueue
    _call_line: CallLine
    _health: DaemonHealth
    _output_health: OutputHealth | None  # None: a bare build has no output probe.

    def __new__(
        cls,
        *,
        playback: PlaybackQueue,
        call_line: CallLine,
        health: DaemonHealth,
        output_health: OutputHealth | None = None,  # absent in a bare build
    ) -> Self:
        """Hold the queue, call line and health the system routes report on."""
        self = super().__new__(cls)
        self._playback = playback
        self._call_line = call_line
        self._health = health
        self._output_health = output_health
        return self

    def handlers(self) -> dict[str, MessageHandler]:
        """Return the chime, voices, voice selection, health and mic probe routes."""
        return {
            "chime": ChimeHandler(
                chimes=ChimeResolver(),
                chime_dedup=ChimeDedup(),
                playback=self._playback,
                call_line=self._call_line,
            ),
            "voices": VoicesHandler(),
            "select_voice": SelectVoiceHandler.installed(),
            "health": HealthHandler(
                health=self._health, output_health=self._output_health
            ),
            "mic_probe": MicProbeHandler(),
        }
