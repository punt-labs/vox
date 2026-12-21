"""Assemble the call object one start request describes: its tools and speaker."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_call.agent_link import AgentLink
from punt_vox.daemon.voice_call.boss_tools import BossTools
from punt_vox.daemon.voice_call.call import VoiceAgentCall
from punt_vox.daemon.voice_call.caller_tools import CallerTools
from punt_vox.daemon.voice_call.cursor_commit import CursorCommit
from punt_vox.daemon.voice_call.handoff import Handoff
from punt_vox.daemon.voice_call.handoff_file import HandoffFile
from punt_vox.daemon.voice_call.lookup.tools import ResearchTools
from punt_vox.daemon.voice_call.return_brief import ReturnBrief
from punt_vox.daemon.voice_call.speaker import AgentSpeaker

if TYPE_CHECKING:
    from pathlib import Path
    from uuid import UUID

    from punt_vox.daemon.voice_call.agent_link import Opener
    from punt_vox.daemon.voice_call.brief import CallBrief
    from punt_vox.daemon.voice_call.call_context import CallContext
    from punt_vox.daemon.voice_call.call_services import CallServices
    from punt_vox.daemon.voice_call.call_trace import CallTrace
    from punt_vox.daemon.voice_call.contracts import CallInput
    from punt_vox.daemon.voice_call.progress import ProgressEvents
    from punt_vox.daemon.voice_call.session_history import SessionHistory

__all__ = ["CallAssembly"]


@final
class CallAssembly:
    """Build each call from what every call of this daemon shares."""

    __slots__ = ("_opener", "_progress", "_services", "_trace_dir")
    _trace_dir: Path
    _services: CallServices
    _progress: ProgressEvents
    _opener: Opener

    def __new__(
        cls,
        services: CallServices,
        *,
        progress: ProgressEvents,
        opener: Opener,
        trace_dir: Path,
    ) -> Self:
        """Bind the daemon's services, progress, peer opener and trace dir."""
        self = super().__new__(cls)
        self._services, self._trace_dir = services, trace_dir
        self._progress, self._opener = progress, opener
        return self

    def prepare(self) -> None:
        """Make the trace directory and prune the handoff files past their 14 days."""
        CursorCommit(self._trace_dir).prepare()
        HandoffFile.prune(self._trace_dir, now=time.time())

    def stored_handoff(self, call_id: UUID) -> dict[str, object]:
        """Return the handoff a call left in its private file.

        Raises:
            ValueError: When the call left none, or the file is unreadable.
        """
        return HandoffFile.read(self._trace_dir, call_id.hex)

    def returning(self, brief: CallBrief | None, context: CallContext) -> ReturnBrief:
        """Return what the call tells the caller on its return, and saves on leaving.

        ``brief`` is None for a call started without one.
        """
        return ReturnBrief(
            self._trace_dir / "departure.json", brief=brief, session=context.block
        )

    def call(
        self,
        audio: CallInput,
        trace: CallTrace,
        returning: ReturnBrief,
        briefed: tuple[CallBrief, UUID] | None,
        history: SessionHistory,
    ) -> VoiceAgentCall:
        """Return the call that reads ``audio`` and writes ``trace``.

        ``briefed`` is the brief and the call's ID for a call started with one;
        that call collects a handoff. ``history`` reads the call's own session.
        """
        handoff = None
        if briefed is not None:
            brief, call_id = briefed
            handoff = Handoff(
                brief, call_id.hex, HandoffFile(self._trace_dir, call_id.hex)
            )
        link = AgentLink.for_handoff(self._opener, trace.events, handoff)
        return VoiceAgentCall(
            BossTools(
                self._services.workers,
                self._services.projects,
                spoken_labels=returning.labels,
                caller=CallerTools(
                    research=ResearchTools.from_environment(),
                    notes=link.notes,
                    history=history,
                ),
            ),
            audio,
            AgentSpeaker(self._services.playback),
            link=link,
            progress=self._progress,
        )
