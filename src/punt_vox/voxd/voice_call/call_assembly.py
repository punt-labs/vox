"""Assemble the call object one start request describes: its tools and speaker."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.voice_call.boss_tools import BossTools
from punt_vox.voxd.voice_call.call import VoiceAgentCall
from punt_vox.voxd.voice_call.lookup.tools import ResearchTools
from punt_vox.voxd.voice_call.speaker import AgentSpeaker

if TYPE_CHECKING:
    from punt_vox.voxd.playback import PlaybackQueue
    from punt_vox.voxd.voice_call.call import Opener
    from punt_vox.voxd.voice_call.call_trace import CallTrace
    from punt_vox.voxd.voice_call.contracts import (
        CallInput,
        ProjectAllowlist,
        WorkerControl,
    )
    from punt_vox.voxd.voice_call.progress import ProgressEvents
    from punt_vox.voxd.voice_call.return_brief import ReturnBrief

__all__ = ["CallAssembly"]


@final
class CallAssembly:
    """Build each call from what every call of this daemon shares."""

    __slots__ = ("_opener", "_playback", "_progress", "_projects", "_workers")
    _workers: WorkerControl
    _projects: ProjectAllowlist
    _playback: PlaybackQueue
    _progress: ProgressEvents
    _opener: Opener

    def __new__(
        cls,
        workers: WorkerControl,
        projects: ProjectAllowlist,
        playback: PlaybackQueue,
        *,
        progress: ProgressEvents,
        opener: Opener,
    ) -> Self:
        """Bind the worker surface, playback, progress stream and peer opener."""
        self = super().__new__(cls)
        self._workers, self._projects, self._playback = workers, projects, playback
        self._progress, self._opener = progress, opener
        return self

    def call(
        self, audio: CallInput, trace: CallTrace, returning: ReturnBrief
    ) -> VoiceAgentCall:
        """Return the call that reads ``audio`` and writes ``trace``."""
        return VoiceAgentCall(
            BossTools(
                self._workers,
                self._projects,
                spoken_labels=returning.labels,
                research=ResearchTools.from_environment(),
            ),
            audio,
            AgentSpeaker(self._playback),
            trace=trace.events,
            opener=self._opener,
            progress=self._progress,
        )
