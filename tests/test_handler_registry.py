"""Tests for punt_vox.daemon.handler_registry -- the dispatch table's routes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock, patch

from punt_vox.daemon.daemon_settings import DaemonSettings
from punt_vox.daemon.handler_registry import HandlerRegistry
from punt_vox.daemon.health import DaemonHealth
from punt_vox.daemon.mic_probe import MicProbeHandler
from punt_vox.daemon.output_discard import OutputDiscard
from punt_vox.daemon.playback import PlaybackQueue
from punt_vox.daemon.programs.mpv.mpv_engine import MpvEngine
from punt_vox.daemon.programs.wiring import ProgramSubsystem
from punt_vox.daemon.synthesis import SynthesisPipeline
from punt_vox.daemon.synthesis_backend import SynthesisBackend
from punt_vox.daemon.system_playback_host import SystemPlaybackHost
from punt_vox.daemon.workers.handlers import WorkerHandlers


def test_build_routes_the_mic_probe(tmp_path: Path) -> None:
    """The daemon answers ``mic_probe`` so doctor never captures locally."""
    playback = PlaybackQueue(SystemPlaybackHost())
    programs = ProgramSubsystem(
        tmp_path / "programs",
        Mock(),
        MpvEngine.production(tmp_path / "mpv.sock"),
        DaemonSettings,
    )
    with patch.object(WorkerHandlers, "handlers", Mock(return_value={})):
        routes = HandlerRegistry(
            synthesis=SynthesisPipeline(
                backend=SynthesisBackend(),
                discards=OutputDiscard,
                playback_mutex=playback.mutex,
            ),
            playback=playback,
            programs=programs,
            health=DaemonHealth(playback, lambda: 0, 0),
        ).build()

    assert isinstance(routes["mic_probe"], MicProbeHandler)
