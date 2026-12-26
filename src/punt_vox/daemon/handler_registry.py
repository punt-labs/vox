"""Builds the voxd WebSocket handler dispatch table from wired subsystems."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.logging_config import apply_log_level
from punt_vox.daemon.cache_handlers import CacheHandler
from punt_vox.daemon.call_composition import call_routes
from punt_vox.daemon.call_line import CallLine
from punt_vox.daemon.log_level_handler import LogLevelHandler
from punt_vox.daemon.provider_status_handler import ProviderStatusHandler
from punt_vox.daemon.quip_cache import cache_clear, cache_status
from punt_vox.daemon.recording_handlers import RecordingHandlers
from punt_vox.daemon.synthesize_handler import SynthesizeHandler
from punt_vox.daemon.system_routes import SystemRoutes

if TYPE_CHECKING:
    from contextlib import ExitStack

    from punt_vox.daemon.health import DaemonHealth
    from punt_vox.daemon.playback import PlaybackQueue
    from punt_vox.daemon.programs.wiring import ProgramSubsystem
    from punt_vox.daemon.synthesis import SynthesisPipeline
    from punt_vox.daemon.types import MessageHandler

__all__ = ["HandlerRegistry"]


@final
class HandlerRegistry:
    """Assemble the ``{message type -> handler}`` dispatch table.

    Extracted from the daemon composition root so wiring the concrete handlers
    (and the dedup/chime collaborators they need) lives in one focused module
    rather than fanning every handler import into the daemon.
    """

    __slots__ = ("_health", "_playback", "_programs", "_synthesis")

    _synthesis: SynthesisPipeline
    _playback: PlaybackQueue
    _programs: ProgramSubsystem
    _health: DaemonHealth

    def __new__(
        cls,
        *,
        synthesis: SynthesisPipeline,
        playback: PlaybackQueue,
        programs: ProgramSubsystem,
        health: DaemonHealth,
    ) -> Self:
        """Create a handler registry."""
        self = super().__new__(cls)
        self._synthesis = synthesis
        self._playback = playback
        self._programs = programs
        self._health = health
        return self

    def build(
        self,
        lifetime: ExitStack
        | None = None,  # PY-TS-14: standalone builds lack a lifespan.
    ) -> dict[str, MessageHandler]:
        """Return the canonical handler dispatch table."""
        # One line for the whole table: the call reports on it, chimes and speech ask.
        line = CallLine()
        # One selector: select_voice changes the choice that speech reads.
        system = SystemRoutes.installed(
            playback=self._playback,
            call_line=line,
            health=self._health,
            output_health=self._programs.output_health,
        )
        defaults = system.speech_defaults()
        return {
            "synthesize": SynthesizeHandler.standard(
                synthesis=self._synthesis,
                playback=self._playback,
                call_line=line,
                defaults=defaults,
            ),
            **RecordingHandlers(
                self._synthesis, self._playback, self._programs.library, line, defaults
            ).handlers(),
            "cache_status": CacheHandler.status(cache_status),
            "cache_clear": CacheHandler.clear(cache_clear),
            "set_log_level": LogLevelHandler(apply_log_level),
            **system.handlers(),
            "provider_status": ProviderStatusHandler(env_lock=self._synthesis.env_lock),
            **call_routes(
                self._playback,
                lifetime,
                hold_music=self._programs.service.hold_music_for_call,
                call_line=line,
            ),
            **self._programs.handlers(),
        }
