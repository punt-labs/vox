"""Assemble one voice call from a call_start request and run it as a task."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

from punt_vox.voxd.voice_call.active_call import ActiveCall
from punt_vox.voxd.voice_call.boss_tools import BossTools
from punt_vox.voxd.voice_call.brief import CallBrief
from punt_vox.voxd.voice_call.call_assembly import CallAssembly
from punt_vox.voxd.voice_call.call_audio import CallAudio
from punt_vox.voxd.voice_call.call_context import CallContext
from punt_vox.voxd.voice_call.call_log import CallLog
from punt_vox.voxd.voice_call.call_task import CallTask
from punt_vox.voxd.voice_call.call_trace import CallTrace
from punt_vox.voxd.voice_call.return_brief import ReturnBrief

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from pathlib import Path
    from uuid import UUID

    from punt_vox.voxd.playback import PlaybackQueue
    from punt_vox.voxd.voice_agent.contracts import SessionOptions
    from punt_vox.voxd.voice_call.agent_operations import AgentOperations
    from punt_vox.voxd.voice_call.call import Opener
    from punt_vox.voxd.voice_call.contracts import (
        ProjectAllowlist,
        SessionSnapshots,
        WorkerControl,
    )
    from punt_vox.voxd.voice_call.progress import ProgressEvents

__all__ = ["CallLauncher"]


@final
class CallLauncher:
    """Build a call's input, tools, speaker and trace, then start its task."""

    __slots__ = (
        "_assembly",
        "_hold_music",
        "_operations",
        "_projects",
        "_retiring",
        "_sessions",
        "_trace_dir",
        "_workers",
    )
    _workers: WorkerControl
    _projects: ProjectAllowlist
    _sessions: SessionSnapshots
    _assembly: CallAssembly
    _operations: AgentOperations
    _hold_music: Callable[[], AbstractContextManager[None]]
    _trace_dir: Path
    _retiring: set[asyncio.Task[None]]

    def __new__(
        cls,
        workers: WorkerControl,
        projects: ProjectAllowlist,
        playback: PlaybackQueue,
        operations: AgentOperations,
        sessions: SessionSnapshots,
        *,
        progress: ProgressEvents,
        hold_music: Callable[[], AbstractContextManager[None]],
        trace_dir: Path,
        opener: Opener,
    ) -> Self:
        """Bind what every call this daemon starts has in common."""
        self = super().__new__(cls)
        self._workers, self._projects, self._operations = workers, projects, operations
        self._sessions = sessions
        self._assembly = CallAssembly(
            workers,
            projects,
            playback,
            progress=progress,
            opener=opener,
            trace_dir=trace_dir,
        )
        self._retiring = set()
        self._hold_music, self._trace_dir = hold_music, trace_dir
        return self

    async def launch(self, call_id: UUID, msg: dict[str, object]) -> ActiveCall:
        """Start the call ``msg`` asks for and return its handle.

        Raises:
            ValueError: When the script, echo declaration, session ID or brief is
                unusable, or the call ID was already used.
            OSError: When the trace directory cannot be prepared.
            ConvAIError: When the agent cannot be provisioned.
        """
        # A bad brief refuses the call before anything is opened or dialled.
        brief = CallBrief.from_wire(msg["brief"]) if "brief" in msg else None
        context = CallContext.for_request(msg, self._sessions)
        audio = await CallAudio.from_message(msg)
        with CallLog.starting(msg, context):  # A start line always gets an end line.
            await self._operations.prepare()
            await asyncio.to_thread(self._assembly.prepare)
            trace = CallTrace.reserve(self._trace_dir, call_id)
            try:
                audio.open()  # A mic that cannot open refuses the call, undialled.
            except OSError:
                trace.release()  # The ID was never used: a retry may reuse it.
                raise
            returning = ReturnBrief(
                self._trace_dir / "departure.json", brief=brief, session=context.block
            )
            call = self._assembly.call(
                audio, trace, returning, None if brief is None else (brief, call_id)
            )

        body = CallTask(
            call,
            audio,
            trace,
            returning,
            hold_music=self._hold_music,
            dial=lambda: self._dial(returning),
        )
        task = asyncio.create_task(body.run())
        task.add_done_callback(body.finished)
        return ActiveCall(call_id, call, task, trace.path, context.mode)

    def stored_handoff(self, call_id: UUID) -> dict[str, object]:
        """Return the handoff a call left in its private file, or raise why not."""
        return self._assembly.stored_handoff(call_id)

    async def teardown(self) -> None:
        """Delete the agent registration once outstanding operations settle."""
        await self._operations.teardown()

    async def _dial(self, returning: ReturnBrief) -> tuple[str, SessionOptions]:
        url, tool_ids = await self._operations.connection(BossTools.CATALOG)
        self._retire_in_background()
        repos, workers = self._projects.repos(), await self._workers.workers()
        return url, await asyncio.to_thread(returning.options, workers, repos, tool_ids)

    def _retire_in_background(self) -> None:
        """Delete old agents after the new one is in use, off the call's path."""
        retiring = asyncio.create_task(self._operations.retire())
        self._retiring.add(retiring)
        retiring.add_done_callback(self._retiring.discard)
