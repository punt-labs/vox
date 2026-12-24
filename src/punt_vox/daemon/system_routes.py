"""Build the daemon's system routes: chime, voices, selection, settings, health, probe.

These six routes share nothing with synthesis or programs. Assembling them
here, with the chime collaborators they need, keeps the handler registry's
fan-out within the module coupling limit: it imports one name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.chimes import ChimeResolver
from punt_vox.daemon.dedup import ChimeDedup
from punt_vox.daemon.mic_probe import MicProbeHandler
from punt_vox.daemon.session_settings.handler import SessionSettingsHandler
from punt_vox.daemon.session_settings.nudge_handler import VibeNudgeHandler
from punt_vox.daemon.session_settings.settings import SessionSettings
from punt_vox.daemon.system_handlers import ChimeHandler, HealthHandler, VoicesHandler
from punt_vox.daemon.voice_selection.handler import SelectVoiceHandler
from punt_vox.daemon.voice_selection.selector import VoiceSelector
from punt_vox.daemon.voice_selection.speech_defaults import SpeechDefaults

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

    __slots__ = ("_call_line", "_health", "_output_health", "_playback", "_selector")
    _playback: PlaybackQueue
    _call_line: CallLine
    _health: DaemonHealth
    _output_health: OutputHealth | None  # None: a bare build has no output probe.
    _selector: VoiceSelector

    def __new__(
        cls,
        *,
        playback: PlaybackQueue,
        call_line: CallLine,
        health: DaemonHealth,
        selector: VoiceSelector,
        output_health: OutputHealth | None = None,  # absent in a bare build
    ) -> Self:
        """Hold the queue, call line, health and voice selector the routes use."""
        self = super().__new__(cls)
        self._selector = selector
        self._playback = playback
        self._call_line = call_line
        self._health = health
        self._output_health = output_health
        return self

    @classmethod
    def installed(
        cls,
        *,
        playback: PlaybackQueue,
        call_line: CallLine,
        health: DaemonHealth,
        output_health: OutputHealth | None = None,  # absent in a bare build
    ) -> Self:
        """Return the routes over this machine's providers and the daemon's store."""
        return cls(
            playback=playback,
            call_line=call_line,
            health=health,
            selector=VoiceSelector.installed(),
            output_health=output_health,
        )

    def speech_defaults(self) -> SpeechDefaults:
        """Return the defaults speech reads: the choice these routes change."""
        return SpeechDefaults(self._selector)

    def handlers(self) -> dict[str, MessageHandler]:
        """Return the chime, voices, voice, settings, health and probe routes."""
        settings = SessionSettings()
        return {
            "chime": ChimeHandler(
                chimes=ChimeResolver(),
                chime_dedup=ChimeDedup(),
                playback=self._playback,
                call_line=self._call_line,
            ),
            "voices": VoicesHandler(),
            "select_voice": SelectVoiceHandler(self._selector),
            "session_settings": SessionSettingsHandler(settings),
            "vibe_nudge": VibeNudgeHandler(settings),
            "health": HealthHandler(
                health=self._health, output_health=self._output_health
            ),
            "mic_probe": MicProbeHandler(),
        }
