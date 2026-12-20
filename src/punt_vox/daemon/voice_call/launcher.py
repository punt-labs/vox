"""Assemble one voice call from a call_start request and run it as a task."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.voice_call.active_call import ActiveCall
from punt_vox.daemon.voice_call.boss_tools import BossTools
from punt_vox.daemon.voice_call.brief import CallBrief
from punt_vox.daemon.voice_call.call_assembly import CallAssembly
from punt_vox.daemon.voice_call.call_audio import CallAudio
from punt_vox.daemon.voice_call.call_context import CallContext
from punt_vox.daemon.voice_call.call_limit import CallLimit
from punt_vox.daemon.voice_call.call_log import CallLog
from punt_vox.daemon.voice_call.call_task import CallTask
from punt_vox.daemon.voice_call.call_trace import CallTrace

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from pathlib import Path
    from uuid import UUID

    from punt_vox.daemon.voice_agent.contracts import SessionOptions
    from punt_vox.daemon.voice_call.agent_link import Opener
    from punt_vox.daemon.voice_call.agent_operations import AgentOperations
    from punt_vox.daemon.voice_call.call_services import CallServices
    from punt_vox.daemon.voice_call.progress import ProgressEvents
    from punt_vox.daemon.voice_call.return_brief import ReturnBrief

__all__ = ["CallLauncher"]


@final
class CallLauncher:
    """Build a call's input, tools, speaker and trace, then start its task."""

    @final
    @dataclass(frozen=True, slots=True)
    class Setup:
        """What every call of this daemon starts with besides the shared services.

        ``trace_dir`` holds each call's trace and handoff files, ``opener`` opens
        the conversation with the agent, and ``progress`` is the worker progress
        feed each call relays to its agent.
        """

        trace_dir: Path
        opener: Opener
        progress: ProgressEvents

    __slots__ = (
        "_assembly",
        "_hold_music",
        "_operations",
        "_retiring",
        "_services",
        "_trace_dir",
    )
    _services: CallServices
    _assembly: CallAssembly
    _operations: AgentOperations
    _hold_music: Callable[[], AbstractContextManager[None]]
    _trace_dir: Path
    _retiring: set[asyncio.Task[None]]

    def __new__(
        cls,
        services: CallServices,
        operations: AgentOperations,
        setup: CallLauncher.Setup,
        *,
        hold_music: Callable[[], AbstractContextManager[None]],
    ) -> Self:
        """Bind what every call this daemon starts has in common."""
        self = super().__new__(cls)
        self._services, self._operations = services, operations
        self._assembly = CallAssembly(
            services,
            progress=setup.progress,
            opener=setup.opener,
            trace_dir=setup.trace_dir,
        )
        self._retiring = set()
        self._hold_music, self._trace_dir = hold_music, setup.trace_dir
        return self

    async def launch(self, call_id: UUID, msg: dict[str, object]) -> ActiveCall:
        """Start the call ``msg`` asks for and return its handle.

        Raises:
            ValueError: When the script, echo declaration, time limit, session ID or
                brief is unusable, or the call ID was already used.
            OSError: When the trace directory cannot be prepared, the
                microphone cannot be opened, or the call's audio output cannot
                be loaded (an IncompleteInstallError).
            ConvAIError: When the agent cannot be provisioned.
        """
        # A bad brief refuses the call before anything is opened or dialled.
        brief = CallBrief.from_wire(msg["brief"]) if "brief" in msg else None
        limit = CallLimit.from_wire(msg)
        context = CallContext.for_request(msg, self._services.sessions)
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
            returning = self._assembly.returning(brief, context)
            call = self._assembly.call(
                audio,
                trace,
                returning,
                None if brief is None else (brief, call_id),
                context.history,
            )

        body = CallTask(
            call,
            audio,
            trace,
            returning,
            CallTask.Connect(self._hold_music, lambda: self._dial(returning)),
        )
        limit.apply_to(body.ending)
        return ActiveCall(call_id, call, body.ending, trace.path, context.mode)

    def stored_handoff(self, call_id: UUID) -> dict[str, object]:
        """Return the handoff a call left in its private file, or raise why not."""
        return self._assembly.stored_handoff(call_id)

    async def teardown(self) -> None:
        """Delete the agent registration once outstanding operations settle."""
        await self._operations.teardown()

    async def _dial(self, returning: ReturnBrief) -> tuple[str, SessionOptions]:
        url, tool_ids = await self._operations.connection(BossTools.CATALOG)
        self._retire_in_background()
        repos, workers = (
            self._services.projects.repos(),
            await self._services.workers.workers(),
        )
        return url, await asyncio.to_thread(returning.options, workers, repos, tool_ids)

    def _retire_in_background(self) -> None:
        """Delete old agents after the new one is in use, off the call's path."""
        retiring = asyncio.create_task(self._operations.retire())
        self._retiring.add(retiring)
        retiring.add_done_callback(self._retiring.discard)
