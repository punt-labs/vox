"""Hold, in memory only, the forced discards that were asked for and not yet run."""

from __future__ import annotations

from threading import Lock
from typing import Self, final


@final
class DiscardConsent:
    """Consent to discard unsaved work, spent by the one job that runs for it.

    It is never written to a worker's record. A request that never ran, or a
    daemon that restarted, therefore cannot leave a forced discard waiting for
    the next ordinary stop.
    """

    __slots__ = ("_armed", "_lock")
    _armed: set[str]
    _lock: Lock

    def __new__(cls) -> Self:
        """Start with no consent given."""
        self = super().__new__(cls)
        self._armed = set()
        self._lock = Lock()
        return self

    def arm(self, worker_id: str) -> None:
        """Let the next job that runs for the worker discard unsaved work."""
        with self._lock:
            self._armed.add(worker_id)

    def disarm(self, worker_id: str) -> None:
        """Withdraw consent for a request no job will ever run."""
        with self._lock:
            self._armed.discard(worker_id)

    def spend(self, worker_id: str) -> bool:
        """Take the worker's consent, if given: a job spends it when it starts."""
        with self._lock:
            held = worker_id in self._armed
            self._armed.discard(worker_id)
            return held
