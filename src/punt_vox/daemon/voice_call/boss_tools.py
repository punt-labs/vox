"""The boss's client tools: delegation over the provider-neutral worker surface."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.daemon.voice_call.caller_tools import CallerTools
from punt_vox.daemon.voice_call.steering import SteeringTool
from punt_vox.daemon.voice_call.tool_answer import ToolAnswer
from punt_vox.daemon.voice_call.tool_catalog import ToolCatalog
from punt_vox.daemon.voice_call.tool_fields import ToolFields
from punt_vox.daemon.voice_call.worker_brief import WorkerBrief
from punt_vox.daemon.voice_call.worker_directory import WorkerDirectory
from punt_vox.daemon.workers.start_request import WorkerStart

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from punt_vox.daemon.voice_call.contracts import ProjectAllowlist, WorkerControl
    from punt_vox.daemon.voice_call.tool_answer import Request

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

    # Tools whose arguments the call never keeps in its status or trace.
    _PRIVATE: ClassVar[frozenset[str]] = frozenset(
        {"search_web", "read_docs", "note_handoff", "session_history"}
    )

    __slots__ = (
        "_answer",
        "_caller",
        "_clock",
        "_directory",
        "_projects",
        "_workers",
    )
    _clock: Callable[[], float]
    _directory: WorkerDirectory
    _workers: WorkerControl
    _projects: ProjectAllowlist
    _answer: ToolAnswer
    _caller: CallerTools

    def __new__(
        cls,
        workers: WorkerControl,
        projects: ProjectAllowlist,
        *,
        spoken_labels: dict[str, str] | None = None,
        clock: Callable[[], float] = time.time,
        caller: CallerTools | None = None,  # None: none of the caller's tools set up.
    ) -> Self:
        """Bind the worker surface, its allowlist and a fresh per-call result cache."""
        self = super().__new__(cls)
        self._workers, self._projects = workers, projects
        self._clock = clock
        self._directory = WorkerDirectory(workers, spoken_labels)
        self._answer = ToolAnswer()
        self._caller = caller if caller is not None else CallerTools()
        return self

    @classmethod
    def keeps_arguments(cls, name: str) -> bool:
        """Return whether a call may show a tool's arguments in its status."""
        return name not in cls._PRIVATE

    @property
    def replayed(self) -> int:
        """Return how many tool calls were answered from an earlier execution."""
        return self._answer.replayed

    async def answer(self, name: str, arguments: dict[str, object]) -> tuple[str, bool]:
        """Return the JSON result for the agent and whether it reports an error.

        :class:`ToolAnswer` classifies the outcome: a refusal is spoken
        verbatim, a daemon-side fault is spoken without its path.
        """
        for stale in self._caller.retired():
            self._answer.forget(stale)
        steering = SteeringTool(self._workers, self._directory)
        operations: dict[str, Callable[[dict[str, object]], Awaitable[object]]] = {
            "start_worker": self._start,
            "steer_worker": steering.send,
            "worker_status": self._status,
            "list_workers": self._list,
            "stop_worker": self._stop,
            "remain_silent": self._silent,
            **self._caller.operations(),
        }
        operation = operations.get(name)
        if operation is None:
            return ToolAnswer.error(f"unknown tool {name}")

        async def request() -> Request:
            if name == "steer_worker":
                resolved = await steering.resolve(arguments)
                return steering.identity(resolved), resolved
            return self._caller.request(name, self._with_defaults(name, arguments))

        return await self._answer.run(
            name, request, operation, durable=name in self._DURABLE
        )

    def _with_defaults(
        self, name: str, arguments: dict[str, object]
    ) -> dict[str, object]:
        """Normalize launch defaults before deriving the result-cache identity."""
        defaults: dict[str, object] = {}
        if name == "start_worker" and len(repos := self._projects.repos()) == 1:
            defaults["project"] = repos[0]
        return {**defaults, **arguments}

    async def _start(self, arguments: dict[str, object]) -> object:
        task, project = ToolFields(arguments).start(self._projects)
        return WorkerBrief(
            await self._workers.start(WorkerStart(task, project))
        ).summary()

    async def _status(self, arguments: dict[str, object]) -> object:
        worker = await self._directory.find(ToolFields(arguments).text("worker_id"))
        return WorkerBrief(worker).detail(self._clock())

    async def _list(self, _arguments: dict[str, object]) -> object:
        return [WorkerBrief(w).summary() for w in await self._workers.workers()]

    async def _stop(self, arguments: dict[str, object]) -> object:
        worker = await self._directory.find(ToolFields(arguments).text("worker_id"))
        return WorkerBrief(await self._workers.stop(worker["id"])).summary()

    @staticmethod
    async def _silent(_arguments: dict[str, object]) -> object:
        return {"silent": True}
