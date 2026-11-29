"""The boss's client tools: delegation over the provider-neutral worker surface."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.voxd.voice_call.handoff_tool import HandoffTool
from punt_vox.voxd.voice_call.lookup.tools import ResearchTools
from punt_vox.voxd.voice_call.provenance import CallProvenance
from punt_vox.voxd.voice_call.request_guard import RequestGuard
from punt_vox.voxd.voice_call.steering import SteeringTool
from punt_vox.voxd.voice_call.tool_answer import ToolAnswer
from punt_vox.voxd.voice_call.tool_catalog import ToolCatalog
from punt_vox.voxd.voice_call.tool_fields import ToolFields
from punt_vox.voxd.voice_call.worker_brief import WorkerBrief
from punt_vox.voxd.voice_call.worker_directory import WorkerDirectory

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from punt_vox.voxd.voice_call.contracts import ProjectAllowlist, WorkerControl
    from punt_vox.voxd.voice_call.tool_answer import Request

__all__ = ["BossTools"]


@final
class BossTools:
    """Run one call's tool requests, each at most once per distinct request."""

    CATALOG = ToolCatalog.TOOLS
    # Tools that change a worker or record a note: a re-ask must replay, never
    # repeat, them.
    _DURABLE: ClassVar[frozenset[str]] = frozenset(
        {"start_worker", "steer_worker", "stop_worker", "note_handoff"}
    )

    # Tools whose results carry worker-written text.
    _UNTRUSTED: ClassVar[frozenset[str]] = frozenset(
        {"worker_status", "list_workers", "search_web", "read_docs"}
    )
    # Tools whose arguments the call never keeps in its status or trace.
    _PRIVATE: ClassVar[frozenset[str]] = frozenset(
        {"search_web", "read_docs", "note_handoff"}
    )

    __slots__ = (
        "_answer",
        "_clock",
        "_directory",
        "_guard",
        "_notes",
        "_projects",
        "_research",
        "_workers",
    )
    _clock: Callable[[], float]
    _directory: WorkerDirectory
    _workers: WorkerControl
    _projects: ProjectAllowlist
    _answer: ToolAnswer
    _guard: RequestGuard
    _notes: HandoffTool
    _research: ResearchTools

    def __new__(
        cls,
        workers: WorkerControl,
        projects: ProjectAllowlist,
        *,
        spoken_labels: dict[str, str] | None = None,
        research: ResearchTools | None = None,  # None: no search or docs set up.
        clock: Callable[[], float] = time.time,
        notes: HandoffTool | None = None,  # None: an unbriefed call takes no notes.
    ) -> Self:
        """Bind the worker surface, its allowlist and a fresh per-call result cache."""
        self = super().__new__(cls)
        self._workers, self._projects = workers, projects
        self._clock = clock
        self._directory = WorkerDirectory(workers, spoken_labels)
        self._answer = ToolAnswer()
        self._research = research if research is not None else ResearchTools()
        self._notes = notes if notes is not None else HandoffTool(None)
        provenance = CallProvenance(briefed=self._notes.is_briefed)
        self._guard = RequestGuard(provenance, self._directory, projects, self._notes)
        return self

    @property
    def guard(self) -> RequestGuard:
        """Return the guard that holds the call's provenance and its gate."""
        return self._guard

    @classmethod
    def keeps_arguments(cls, name: str) -> bool:
        """Return whether a call may show a tool's arguments in its status."""
        return name not in cls._PRIVATE

    @classmethod
    def tool_names(cls) -> frozenset[str]:
        """Return the names of the client tools voxd runs itself."""
        return frozenset(tool.name for tool in cls.CATALOG)

    @property
    def replayed(self) -> int:
        """Return how many tool calls were answered from an earlier execution."""
        return self._answer.replayed

    async def answer(self, name: str, arguments: dict[str, object]) -> tuple[str, bool]:
        """Return the JSON result for the agent and whether it reports an error.

        :class:`ToolAnswer` classifies the outcome: a refusal is spoken
        verbatim, a daemon-side fault is spoken without its path.
        """
        for stale in self._notes.take_retired():
            self._answer.forget(stale)
            self._guard.retire(stale)
        steering = SteeringTool(self._workers, self._directory)
        operations: dict[str, Callable[[dict[str, object]], Awaitable[object]]] = {
            "start_worker": self._start,
            "steer_worker": steering.send,
            "worker_status": self._status,
            "list_workers": self._list,
            "stop_worker": self._stop,
            "remain_silent": self._silent,
            "search_web": self._research.search_web,
            "read_docs": self._research.read_docs,
            "note_handoff": self._notes.record,
        }
        operation = operations.get(name)
        if operation is None:
            return ToolAnswer.error(f"unknown tool {name}")

        async def request() -> Request:
            if name == "steer_worker":
                resolved = await steering.resolve(arguments)
                return steering.identity(resolved), resolved
            resolved = self._with_defaults(name, arguments)
            return self._notes.identity(name, resolved), resolved

        guard = (
            self._guard.for_tool(name) if RequestGuard.holds(name, arguments) else None
        )
        answered = await self._answer.run(
            name, request, operation, durable=name in self._DURABLE, guard=guard
        )
        self._notes.settled(name, arguments, answered[0])
        if name in self._UNTRUSTED:  # Worker text is now in the conversation.
            self._guard.provenance.taint()
        return answered

    def _with_defaults(
        self, name: str, arguments: dict[str, object]
    ) -> dict[str, object]:
        """Normalize launch defaults before deriving the result-cache identity."""
        defaults: dict[str, object] = {}
        if name == "start_worker" and len(repos := self._projects.repos()) == 1:
            defaults["project"] = repos[0]
        return {**defaults, **arguments}

    async def _start(self, arguments: dict[str, object]) -> object:
        task, project = ToolFields.start(arguments, self._projects)
        return WorkerBrief.summary(await self._workers.start(task, project))

    async def _status(self, arguments: dict[str, object]) -> object:
        worker = await self._directory.find(ToolFields.text(arguments, "worker_id"))
        return WorkerBrief.detail(worker, self._clock())

    async def _list(self, _arguments: dict[str, object]) -> object:
        return [WorkerBrief.summary(w) for w in await self._workers.workers()]

    async def _stop(self, arguments: dict[str, object]) -> object:
        worker = await self._directory.find(ToolFields.text(arguments, "worker_id"))
        return WorkerBrief.summary(await self._workers.stop(worker["id"]))

    @staticmethod
    async def _silent(_arguments: dict[str, object]) -> object:
        return {"silent": True}
