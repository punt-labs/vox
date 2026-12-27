"""One serialized actor over the registry, shared by worker RPCs, hooks and calls."""

from __future__ import annotations

import asyncio
import logging
import subprocess
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Final, Self, final
from weakref import WeakValueDictionary

from punt_vox.core.types.worker_deadlines import WorkerDeadlines
from punt_vox.daemon.workers.consent import DiscardMode
from punt_vox.daemon.workers.git_failure import GitFailure
from punt_vox.daemon.workers.hooks import WorkerHooks
from punt_vox.daemon.workers.steer_request import SteerRequest
from punt_vox.daemon.workers.unsaved_work import UnsavedWork

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from punt_vox.daemon.hook_sessions import HookContextStore
    from punt_vox.daemon.voice_call.progress import ProgressEvents
    from punt_vox.daemon.workers.finished import FinishedWorkers
    from punt_vox.daemon.workers.model import WorkerRecord
    from punt_vox.daemon.workers.registry import WorkerRegistry
    from punt_vox.daemon.workers.start_request import WorkerStart
    from punt_vox.daemon.workers.steering_types import SteerReceipt
    from punt_vox.daemon.workers.types import RetireReport, WorkerPayload

__all__ = ["MergeStates", "RetireDesk", "WorkerActor", "WorkerSteering"]

logger = logging.getLogger(__name__)

# Four git probes at a time, whatever the number of workers or listings.
_PROBE_THREADS: Final = 4


@final
class MergeStates:
    """What git said of each finished worker's branch before the budget ran out.

    Records that need no git, the running workers, are never probed. A probe
    still running when the budget ends lists as unknown: the listing answers
    on time, and the reason says so. The probes share one small pool, a probe
    still running is reused by the next listing instead of starting another,
    and one that has not started when the budget ends is cancelled, so a hung
    git never piles up work behind it.
    """

    _POOL: ClassVar[ThreadPoolExecutor] = ThreadPoolExecutor(
        max_workers=_PROBE_THREADS, thread_name_prefix="vox-merge-state"
    )
    _started: ClassVar[dict[str, Future[UnsavedWork | str]]] = {}
    # How many listings are waiting on each worker's probe right now.
    _waiting: ClassVar[Counter[str]] = Counter()

    __slots__ = ("_budget", "_probes")
    _budget: float
    _probes: dict[str, Future[UnsavedWork | str]]

    def __new__(
        cls, budget: float, probes: dict[str, Future[UnsavedWork | str]]
    ) -> Self:
        """Bind the probes started and the budget they shared."""
        self = super().__new__(cls)
        self._budget = budget
        self._probes = probes
        return self

    @classmethod
    async def probe(
        cls, finishing: FinishedWorkers, records: list[WorkerRecord], budget: float
    ) -> Self:
        """Start one probe per finished worker and wait for them all, up to *budget*."""
        cls._started = {k: f for k, f in cls._started.items() if not f.done()}
        probes = {
            record.id: cls._running(finishing, record)
            for record in filter(cls._finished, records)
        }
        cls._waiting.update(probes.keys())
        try:
            await cls._wait(list(probes.values()), budget)
        finally:
            cls._release(probes)
        return cls(budget, probes)

    @staticmethod
    async def _wait(probes: list[Future[UnsavedWork | str]], budget: float) -> None:
        """Wait for the probes up to *budget*."""
        if probes:
            await asyncio.wait(
                [asyncio.wrap_future(probe) for probe in probes], timeout=budget
            )

    @classmethod
    def _release(cls, probes: dict[str, Future[UnsavedWork | str]]) -> None:
        """Stop waiting; cancel a probe not yet started only if no one else waits."""
        cls._waiting.subtract(probes.keys())
        for worker_id, probe in probes.items():
            if cls._waiting[worker_id] <= 0:
                del cls._waiting[worker_id]
                probe.cancel()

    @classmethod
    def _running(
        cls, finishing: FinishedWorkers, record: WorkerRecord
    ) -> Future[UnsavedWork | str]:
        """Reuse the worker's probe if git is still answering it, else start one."""
        probe = cls._started.get(record.id)
        if probe is None:
            probe = cls._POOL.submit(cls._ask, finishing, record)
            cls._started[record.id] = probe
        return probe

    def annotate(self, payload: WorkerPayload) -> WorkerPayload:
        """Say whether the worker's branch is merged, or why that is unknown."""
        probe = self._probes.get(payload["id"])
        if probe is None:
            return payload
        state = self._state(probe)
        if isinstance(state, UnsavedWork):
            payload["branch_merged"] = state.merged
            payload["unmerged_commits"] = state.commits
        else:
            payload["branch_merged"] = None
            payload["merge_state_error"] = state
        return payload

    def _state(self, probe: Future[UnsavedWork | str]) -> UnsavedWork | str:
        """Read a finished probe, or say that git did not answer in time."""
        if probe.done() and not probe.cancelled():
            return probe.result()
        return f"git did not answer within {self._budget:g} s"

    @staticmethod
    def _finished(record: WorkerRecord) -> bool:
        """Check whether the record is of a worker with a branch to ask about."""
        return record.state in ("stopped", "exited")

    @staticmethod
    def _ask(finishing: FinishedWorkers, record: WorkerRecord) -> UnsavedWork | str:
        """Ask git; the reason it could not say is the answer."""
        try:
            return finishing.merge_state(record) or "the worker is not finished"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            failure = GitFailure(exc)
            logger.warning("Worker %s merge state unavailable: %s", record.id, failure)
            return failure.reason


@final
class WorkerSteering:
    """Serialize delivery, but release the actor while awaiting an input receipt."""

    __slots__ = ("_lock", "_registry", "_workers")
    _registry: WorkerRegistry
    _lock: asyncio.Lock
    _workers: WeakValueDictionary[str, asyncio.Lock]
    TIMEOUT = 10.0
    INTERVAL = 0.1

    def __new__(cls, registry: WorkerRegistry, lock: asyncio.Lock) -> Self:
        """Bind the registry's shared serialization lock."""
        self = super().__new__(cls)
        self._registry, self._lock = registry, lock
        self._workers = WeakValueDictionary()
        return self

    async def deliver(self, request: SteerRequest) -> SteerReceipt:
        """Acknowledge heard input, never idle; interrupt need not emit Stop."""
        deadline = asyncio.get_running_loop().time() + self.TIMEOUT
        worker_lock = self._workers.setdefault(request.worker_id, asyncio.Lock())
        await self._acquire(worker_lock, deadline)
        try:
            return await self._deliver(request, deadline)
        finally:
            worker_lock.release()

    @staticmethod
    async def _acquire(lock: asyncio.Lock, deadline: float) -> None:
        remaining = deadline - asyncio.get_running_loop().time()
        try:
            await asyncio.wait_for(lock.acquire(), timeout=remaining)
        except TimeoutError as exc:
            raise ValueError(
                "worker is busy with another steer or control operation"
            ) from exc

    async def _deliver(self, request: SteerRequest, deadline: float) -> SteerReceipt:
        await self._acquire(self._lock, deadline)
        try:
            if asyncio.get_running_loop().time() >= deadline:
                raise ValueError("steering deadline expired before delivery")
            baseline = await asyncio.to_thread(self._registry.steer, request)
        finally:
            self._lock.release()
        return request.receipt(await self._receipt(request, baseline))

    # PY-TS-14: timeout without a matching input has no receipt sequence.
    async def _receipt(self, request: SteerRequest, baseline: int) -> int | None:
        receipt = None
        try:
            async with asyncio.timeout(self.TIMEOUT):
                while receipt is None:
                    async with self._lock:
                        receipt = self._registry.receipt(request, baseline)
                    if receipt is None:
                        await asyncio.sleep(self.INTERVAL)
        except TimeoutError:
            pass
        return receipt


@final
class RetireDesk:
    """Serialize a worker's retires and keep a started one running to its end.

    One retire is in flight per worker. A later caller waits its turn and
    then reads the record as the earlier retire left it, so each reply is the
    outcome of that caller's own request. A retire runs as a task the reply
    only waits on: a reply cancelled mid-cleanup leaves the retire finishing
    its last step, so a deleted worktree never keeps a record that lists it.
    """

    __slots__ = ("_locks", "_tasks")
    _locks: WeakValueDictionary[str, asyncio.Lock]
    _tasks: set[asyncio.Task[RetireReport]]

    def __new__(cls) -> Self:
        """Start with no retire in flight."""
        self = super().__new__(cls)
        self._locks = WeakValueDictionary()
        self._tasks = set()
        return self

    async def run(
        self, worker_id: str, retire: Callable[[], Awaitable[RetireReport]]
    ) -> RetireReport:
        """Run *retire* in the worker's turn, shielded from the reply's cancellation."""
        task = asyncio.ensure_future(self._in_turn(worker_id, retire))
        self._tasks.add(task)
        task.add_done_callback(self._reap)
        return await asyncio.shield(task)

    async def _in_turn(
        self, worker_id: str, retire: Callable[[], Awaitable[RetireReport]]
    ) -> RetireReport:
        """Hold the worker's lock for the whole retire; it lives only while held."""
        lock = self._locks.get(worker_id)
        if lock is None:
            lock = self._locks[worker_id] = asyncio.Lock()
        async with lock:
            return await retire()

    def _reap(self, task: asyncio.Task[RetireReport]) -> None:
        """Forget a finished retire and read its outcome, so none goes unretrieved."""
        self._tasks.discard(task)
        if task.cancelled():
            return
        failure = task.exception()
        if failure is not None and not isinstance(failure, ValueError):
            # A refusal reaches its caller; anything else may have no caller
            # left (a cancelled reply), so the log is its only trace.
            logger.warning("A retire ended in %r", failure, exc_info=failure)


@final
class WorkerActor:
    """Serialize mutations while running blocking provider I/O off the event loop."""

    __slots__ = ("_desk", "_lock", "_registry", "_steering", "_store")
    _desk: RetireDesk
    _registry: WorkerRegistry
    _lock: asyncio.Lock
    _steering: WorkerSteering
    _store: HookContextStore | None  # PY-TS-14: standalone actors have no hooks.

    def __new__(
        cls,
        registry: WorkerRegistry,
        store: HookContextStore | None = None,  # PY-TS-14: standalone actors omit it.
    ) -> Self:
        """Bind one registry and its serialization lock."""
        self = super().__new__(cls)
        self._registry = registry
        self._store = store
        if store is not None:
            registry.release_with(store.release_worker)
        self._lock = asyncio.Lock()
        self._desk = RetireDesk()
        self._steering = WorkerSteering(registry, self._lock)
        return self

    async def start(self, request: WorkerStart) -> WorkerPayload:
        """Start one persistent worker in an allowlisted project.

        Every worker RPC holds the lock while it runs, so a start queued
        behind another call waits at most ``WorkerDeadlines.LOCK_WAIT`` and
        is then refused with the reason; the client's budget covers one
        start, not a start behind a slow call.
        """
        await self._acquire_for_start(request.project)
        try:
            record = await asyncio.to_thread(self._registry.start, request)
        finally:
            self._lock.release()
        return record.public()

    async def _acquire_for_start(self, project: str) -> None:
        """Take the actor lock within the start bound or refuse with the reason.

        The lock may be held by any worker call, not only a start, so the
        refusal names the controller, and the daemon log names the project
        by its last path component, as the worktree log does.
        """
        try:
            await asyncio.wait_for(self._lock.acquire(), WorkerDeadlines.LOCK_WAIT)
        except TimeoutError:
            logger.warning(
                "Worker start for %s refused: the controller was busy for %s s",
                Path(project).name,
                WorkerDeadlines.LOCK_WAIT,
            )
            raise ValueError(
                "the worker controller is busy; try again once it is free"
            ) from None

    async def stop(self, worker_id: str) -> WorkerPayload:
        """Stop one worker; its worktree and branch are retained.

        The reply waits only for the job the registry hands back: harness
        cleanup. A retried discard is queued and reported pending instead.
        """
        async with self._lock:
            record, cleanup = await asyncio.to_thread(
                self._registry.request_stop, worker_id
            )
            if self._store is not None:
                self._store.release_worker(worker_id)
        return (await self._settled(record, cleanup)).public()

    async def retire(
        self, worker_id: str, *, mode: DiscardMode = DiscardMode.RETIRE
    ) -> RetireReport:
        """Remove a finished worker's worktree and branch and clear its record.

        The cleanup job owns the decision: it checks for unmerged commits,
        edits and ignored files itself, right before it deletes, so nothing
        here depends on this reply staying connected. The whole retire, from
        the queued job to clearing the record, runs as a task the reply only
        waits on, so a cancelled reply never leaves a deleted worktree with a
        record that still lists it.
        """

        async def retire_in_turn() -> RetireReport:
            # The desk lets one retire at a time into a worker, so this
            # caller's mode never reaches another caller's job. Only the
            # record changes under the lock; git runs on the cleanup lane.
            async with self._lock:
                job = await asyncio.to_thread(
                    self._registry.finishing.request, worker_id, mode=mode
                )
                if self._store is not None:
                    self._store.release_worker(worker_id)
            await self._await_job(job)
            async with self._lock:
                record = await asyncio.to_thread(
                    self._registry.finishing.conclude, worker_id, mode=mode
                )
            return record.retirement()

        return await self._named(worker_id, self._desk.run(worker_id, retire_in_turn))

    @staticmethod
    async def _named(worker_id: str, retire: Awaitable[RetireReport]) -> RetireReport:
        """Say a missing worker may be one an earlier retire already cleared."""
        try:
            return await retire
        except ValueError as exc:
            if str(exc).startswith("no such worker"):
                raise ValueError(
                    f"no such worker {worker_id} (already retired, or never started)"
                ) from exc
            raise

    @staticmethod
    async def _await_job(
        job: Future[None] | None,  # PY-TS-14: no job means nothing to wait on.
    ) -> None:
        """Wait for a cleanup job without letting a cancelled reply abort it."""
        if job is not None:
            await asyncio.shield(asyncio.wrap_future(job))

    async def _settled(
        self,
        record: WorkerRecord,
        cleanup: Future[None] | None,  # PY-TS-14: no job means nothing to wait on.
    ) -> WorkerRecord:
        """Wait for the stop's own cleanup job, off the lock, then reread."""
        if cleanup is None:
            return record
        await asyncio.shield(asyncio.wrap_future(cleanup))
        return self._registry.hook_records.get(record.id)

    def shutdown(self) -> None:
        """Close the worker subsystem's cleanup queue."""
        self._registry.shutdown()

    async def workers(self) -> list[WorkerPayload]:
        """Reconcile and return every known worker, with merge state when git is quick.

        Records that need no git come back whatever git does: the merge-state
        probes of the finished workers share one time budget.
        """
        async with self._lock:
            records = await asyncio.to_thread(self._registry.list)
        states = await MergeStates.probe(
            self._registry.finishing, records, WorkerDeadlines.LISTING_GIT
        )
        return [states.annotate(r.public()) for r in records]

    async def steer(self, request: SteerRequest) -> SteerReceipt:
        """Deliver words verbatim and report whether the worker heard them."""
        return await self._steering.deliver(request)

    async def steer_request(self, msg: dict[str, object]) -> SteerReceipt:
        """Validate and deliver one wire steering request."""
        return await self._steering.deliver(SteerRequest.from_wire(msg))

    def hooks(
        self, store: HookContextStore, events: ProgressEvents | None = None
    ) -> WorkerHooks:
        """Return hook ingestion that checkpoints under this actor's lock."""
        return WorkerHooks(store, self._registry, self._lock, events)
