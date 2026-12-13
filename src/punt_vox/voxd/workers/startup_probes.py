"""Run independent startup probes under one wall-clock budget."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import ContextVar, copy_context
from typing import TYPE_CHECKING, ClassVar, final

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

_DEADLINE = ContextVar("worker_startup_deadline", default=float("inf"))
# `tmux list-sessions` measured on a 24-core Linux host, 200 runs per row,
# milliseconds (p50 / p99 / max):
#   idle, no server (daemon cold start)      0.8 /   1.7 /   2.0
#   idle, one session                        1.0 /   1.9 /   1.9
#   8 busy loops per core, one session       5.0 /  62.6 /  72.4
#   32 busy loops per core (load 86), none   3.0 / 143.0 / 219.8
#
# Probing the recorded workers shares one short budget; a probe that has not
# settled leaves its record alone.
_RECOVERY_BUDGET_S = 1.8
# Removing orphans gets its own fixed budget. These two budgets bound only
# the tmux probes and the orphan cleanup, not voxd's whole startup: loading
# and restoring worker records runs outside them. Every second the tmux work
# takes still delays voxd binding its port, so the two together stay under
# 6 s (1.8 + 4.1 = 5.9). The budget does not follow the lifecycle's start
# deadline, which is sized for a slow launchd relaunch, not for tmux.
_CLEANUP_BUDGET_S = 4.1
# Removing one orphan is five dependent tmux round trips (list-sessions,
# show-environment, has-session, display-message, kill-session) and the wait
# for its pane to exit, which draws on the same budget through timeout().
_CLEANUP_STEPS = 6
# One command may take its share of the cleanup budget: 0.68 s, three times
# the slowest answer measured at load 86, and 340 times the idle one. A tmux
# silent that long is hung, and waiting longer only delays the daemon.
_COMMAND_S = _CLEANUP_BUDGET_S / _CLEANUP_STEPS


@final
class StartupProbes:
    """Bound tmux startup without letting timed-out probes retire records."""

    __slots__ = ()
    RECOVERY_BUDGET_S: ClassVar[float] = _RECOVERY_BUDGET_S
    CLEANUP_BUDGET_S: ClassVar[float] = _CLEANUP_BUDGET_S
    COMMAND_S: ClassVar[float] = _COMMAND_S

    @staticmethod
    def run[T](operation: Callable[[], T], budget_s: float = _RECOVERY_BUDGET_S) -> T:
        """Set the deadline for one startup phase, including concurrent probes.

        Each phase has its own budget, so a phase that used its whole budget
        never leaves the next one with none.
        """
        token = _DEADLINE.set(time.monotonic() + budget_s)
        try:
            return operation()
        finally:
            _DEADLINE.reset(token)

    @staticmethod
    def timeout(normal: float) -> float:
        """Keep normal command budgets; cap them within a startup phase."""
        deadline = _DEADLINE.get()
        if deadline == float("inf"):
            return normal
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Worker startup probe budget expired")
        return min(remaining, _COMMAND_S, normal)

    @staticmethod
    def expired() -> bool:
        """Return whether the current startup phase has used its budget."""
        return time.monotonic() >= _DEADLINE.get()

    @staticmethod
    def completed[T, R](items: Iterable[T], operation: Callable[[T], R]) -> list[R]:
        """Return only results that settled before the common deadline."""
        deadline = _DEADLINE.get()
        if deadline == float("inf"):
            return [operation(item) for item in items]
        executor = ThreadPoolExecutor(max_workers=16, thread_name_prefix="vox-probe")
        try:
            jobs = [
                executor.submit(copy_context().run, operation, item) for item in items
            ]
            done, _ = wait(jobs, timeout=deadline - time.monotonic())
            return [job.result() for job in jobs if job in done]
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
