"""Run each worker's cleanup on its own lane, with a bounded daemon shutdown."""

from __future__ import annotations

import logging
import time
from concurrent.futures import Future
from dataclasses import dataclass
from threading import Lock, Thread
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)
_DRAIN_S = 0.25


@dataclass(frozen=True, slots=True)
class _Parked:
    """The request waiting behind a worker's running job, and who waits on it."""

    operation: Callable[[], None]
    job: Future[None]
    joined: bool

    @staticmethod
    def park(
        lane: dict[str, _Parked],
        worker_id: str,
        operation: Callable[[], None],
        *,
        join: bool,
    ) -> Future[None] | None:  # PY-TS-14: None when nobody joins the parked job.
        """Park the request behind the worker's running job; joiners share a future."""
        base = lane.get(worker_id, _Parked(operation, Future(), join))
        lane[worker_id] = parked = base.with_request(operation, join=join)
        return parked.job if join else None

    def with_request(self, operation: Callable[[], None], *, join: bool) -> _Parked:
        """Fold in a later request: the latest runs, but nobody waiting is lost.

        A request someone waits on is never replaced by one nobody waits on,
        so a retire parked behind a stop keeps the retire's own operation.
        """
        if self.joined and not join:
            return self
        return _Parked(operation, self.job, self.joined or join)


@final
class WorkerCleanupQueue:
    """One cleanup lane per worker; an interrupted attempt remains pending on disk.

    Each worker's job runs on its own thread, so one worker's discard (up to
    six git calls, each under a deadline) never holds another worker's
    harness cleanup, and a stop reply waiting on that cleanup stays inside
    its budget. One job per worker is active at a time. A request for a
    worker whose job is still running is parked; the lane runs the worker's
    job once more when the active one ends and hands every requester of the
    parked job the same future, so a request that lands while the job runs,
    or between its last check and the worker's release, is never dropped and
    its caller can wait for the outcome.
    """

    __slots__ = ("_active", "_closed", "_lock", "_rerun", "_threads")
    _active: set[str]
    _closed: bool
    _lock: Lock
    _rerun: dict[str, _Parked]
    _threads: dict[str, Thread]

    def __new__(cls) -> Self:
        """Create a queue with no running lane."""
        self = super().__new__(cls)
        self._active = set()
        self._closed = False
        self._lock = Lock()
        self._rerun = {}
        self._threads = {}
        return self

    def is_idle(self) -> bool:
        """Check whether no cleanup job is running or waiting to rerun."""
        with self._lock:
            return not self._active

    def submit(
        self,
        worker_id: str,
        operation: Callable[[], None],
        *,
        join: bool = False,
    ) -> Future[None] | None:  # PY-TS-14: a closed queue, or a parked job nobody joins.
        """Run one job per worker on that worker's own lane.

        A request for an active worker is parked and runs once that job ends;
        the latest operation is the one that runs. A caller that *joins* gets
        the parked job, shared by every joiner, to wait on; any other caller
        gets ``None``, as it always did. A lane that cannot start
        returns a job already failed with the reason, never a job that waits
        forever.
        """
        with self._lock:
            if self._closed:
                return None
            if worker_id in self._active:
                return _Parked.park(self._rerun, worker_id, operation, join=join)
            self._active.add(worker_id)
            return self._start(worker_id, operation, Future())

    def _start(
        self, worker_id: str, operation: Callable[[], None], job: Future[None]
    ) -> Future[None]:
        """Start the worker's lane for one job; the lock is held.

        A lane that cannot start (the process is out of threads) releases
        the worker, fails the job so a waiting reply hears it, and logs
        under the worker id; the disk marker keeps the debt owed.
        """
        thread = Thread(
            target=self._run,
            args=(worker_id, job, operation),
            name=f"vox-cleanup-{worker_id[:8]}",
            daemon=True,
        )
        try:
            thread.start()
        except RuntimeError as exc:
            logger.exception("Worker %s cleanup lane could not start", worker_id)
            self._release(worker_id)
            job.set_exception(exc)
            return job
        self._threads[worker_id] = thread
        return job

    def _run(
        self, worker_id: str, job: Future[None], operation: Callable[[], None]
    ) -> None:
        """Run one job, release or detach its rerun, settle, then rerun.

        The worker is released before the future resolves, so a caller whose
        wait ends and who submits again at once gets a fresh lane, not a
        parked rerun. A rerun starts only after the future is settled, so a
        waiting reply never depends on a second lane coming up.
        """
        failure: BaseException | None = None  # PY-TS-14: None is success.
        try:
            failure = self._attempt(worker_id, operation)
        except BaseException as exc:
            # SystemExit or KeyboardInterrupt from inside an operation: the
            # lane dies, but the reply hears it and a parked rerun still runs.
            failure = exc
            raise
        finally:
            rerun = self._detach(worker_id)
            try:
                self._settle(job, failure)
            finally:
                if rerun is not None:
                    self._hand_off(worker_id, rerun)

    def _hand_off(self, worker_id: str, rerun: _Parked) -> None:
        """Start the detached rerun, or drop it if the queue closed meanwhile.

        shutdown snapshots the lanes it drains under the lock; a rerun that
        started after that snapshot would escape the bounded drain. The
        closed flag is read again under the same lock before any thread
        starts; a closed queue drops the rerun with the usual log line and
        releases the worker.
        """
        with self._lock:
            if self._closed:
                self._dropped(worker_id, rerun.job)
                self._release(worker_id)
            else:
                self._start(worker_id, rerun.operation, rerun.job)

    @staticmethod
    def _attempt(
        worker_id: str, operation: Callable[[], None]
    ) -> Exception | None:  # PY-TS-14: None is the job's success.
        """Run the operation; log and return its failure instead of raising."""
        try:
            operation()
        except Exception as exc:
            logger.exception("Worker %s cleanup job failed", worker_id)
            return exc
        return None

    def _detach(
        self, worker_id: str
    ) -> _Parked | None:  # PY-TS-14: None releases the worker.
        """Take the worker's parked rerun, or release the worker; under the lock."""
        with self._lock:
            rerun = self._take_rerun(worker_id)
            if rerun is None:
                self._release(worker_id)
            return rerun

    def _take_rerun(
        self, worker_id: str
    ) -> _Parked | None:  # PY-TS-14: None when nothing is parked.
        """Pop the worker's parked rerun; the lock is held."""
        return self._rerun.pop(worker_id, None)

    @staticmethod
    def _dropped(worker_id: str, job: Future[None]) -> None:
        """Say which worker's requested cleanup did not run; the queue closed.

        The requesters waiting on the parked job hear it as an error.
        """
        logger.warning(
            "Worker %s cleanup request dropped: the queue is closed", worker_id
        )
        if job.set_running_or_notify_cancel():
            job.set_exception(
                ValueError(f"worker {worker_id} cleanup did not run: daemon stopping")
            )

    @staticmethod
    def _settle(
        job: Future[None],
        failure: BaseException | None,  # PY-TS-14: None is the job's success.
    ) -> None:
        """Resolve the job's future with its outcome.

        A caller that cancelled its future has stopped listening; the
        outcome is then logged, not raised on the lane thread.
        """
        if not job.set_running_or_notify_cancel():
            logger.info("Cleanup job finished after its caller gave up: %s", failure)
        elif failure is None:
            job.set_result(None)
        else:
            job.set_exception(failure)

    def _release(self, worker_id: str) -> None:
        """Forget the worker's lane; the lock is held."""
        self._active.discard(worker_id)
        self._threads.pop(worker_id, None)

    def shutdown(self) -> None:
        """Refuse new work, drop reruns and allow running jobs a short grace period."""
        with self._lock:
            self._closed = True
            for worker_id, parked in self._rerun.items():
                self._dropped(worker_id, parked.job)
            self._rerun.clear()
            threads = list(self._threads.values())
        deadline = time.monotonic() + _DRAIN_S
        for thread in threads:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
