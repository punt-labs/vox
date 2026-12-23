"""Daemon-local rolling hook context, isolated and retained by session.

:class:`HookSessions` decides how long each session's context lives;
:class:`HookContextStore` folds live hook events into those contexts.
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from threading import Lock
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.hook_context_event import MAX_SEQUENCE, HookIdentity, HookRedaction
from punt_vox.daemon.hook_session_context import SessionContext

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.hook_exchanges import Exchange
    from punt_vox.daemon.hook_snapshot import HookContextSnapshot, WorkerHookCheckpoint

__all__ = ["HookContextStore"]

logger = logging.getLogger(__name__)


@final
class HookSessions:
    """Pin managed contexts until their workers exit; bound all other contexts."""

    __slots__ = ("_lock", "_ordinary", "_workers")
    _lock: Lock
    _ordinary: OrderedDict[str, SessionContext]
    _workers: dict[str, SessionContext]
    LIMIT = 64

    def __new__(cls) -> Self:
        """Start with no live sessions in either retention group."""
        self = super().__new__(cls)
        self._lock = Lock()
        self._ordinary = OrderedDict()
        self._workers = {}
        return self

    def get(self, session: str) -> SessionContext | None:
        """Look up a managed or ordinary session without refreshing its age."""
        with self._lock:
            return self._workers.get(session) or self._ordinary.get(session)

    def remember(self, session: str, context: SessionContext) -> None:
        """Retain an ordinary context, bounded by age; never demote a pinned one."""
        with self._lock:
            held = set(self._ordinary)
            if session not in self._workers:
                self._remember_ordinary(session, context)
            self._log_evicted(held, session)

    def pin(self, session: str, context: SessionContext) -> None:
        """Retain a managed worker's context until the worker exits."""
        with self._lock:
            held = set(self._ordinary)
            self._ordinary.pop(session, None)
            self._workers[session] = context
            self._log_evicted(held, session)

    def release(self, session: str) -> None:
        """Allow the context of a terminated worker to age out."""
        with self._lock:
            held = set(self._ordinary)
            if context := self._workers.pop(session, None):
                self._remember_ordinary(session, context)
            self._log_evicted(held, session)

    def _remember_ordinary(self, session: str, context: SessionContext) -> None:
        self._ordinary[session] = context
        self._ordinary.move_to_end(session)
        if len(self._ordinary) > self.LIMIT:
            self._ordinary.popitem(last=False)

    def _log_evicted(self, held: set[str], session: str) -> None:
        """Log each ordinary session that aged out since ``held`` was taken."""
        for gone in held - self._ordinary.keys() - {session}:
            logger.info("Hook sessions: session %s evicted from the list", gone[:8])


@final
class HookContextStore:
    """Own the rolling, in-memory context of the most active sessions."""

    __slots__ = ("_clock", "_sessions")
    _clock: Callable[[], float]
    _sessions: HookSessions

    def __new__(cls, clock: Callable[[], float] = time.time) -> Self:
        """Initialize an empty store; ``clock`` stamps each event's arrival."""
        self = super().__new__(cls)
        self._clock = clock
        self._sessions = HookSessions()
        return self

    def ingest(self, payload: dict[str, object]) -> None:
        """Fold an ordinary hook's context; it earns no worker receipts."""
        identity, context = self._fold(payload, worker_input=False)
        self._sessions.remember(identity.session, context)

    def ingest_worker(self, payload: dict[str, object]) -> None:
        """Fold a server-admitted worker hook, reserving its receipts."""
        identity, context = self._fold(payload, worker_input=True)
        self._sessions.pin(identity.session, context)

    def _fold(
        self, payload: dict[str, object], *, worker_input: bool
    ) -> tuple[HookIdentity, SessionContext]:
        """Fold one payload into its session's context and return both."""
        identity = HookIdentity.parse(payload)
        sequence = self._sequence(payload)
        sanitized = HookRedaction(payload).cleaned()
        context = self._sessions.get(identity.session)
        if context is None:
            context = SessionContext()
        context.ingest(
            sequence,
            identity.event,
            sanitized,
            worker_input=worker_input,
            at=self._clock(),
        )
        return identity, context

    @staticmethod
    def _sequence(payload: dict[str, object]) -> int:
        """Return the relay sequence the payload carries, or raise ValueError."""
        sequence = payload.get("relay_seq")
        if type(sequence) is not int or not 1 <= sequence <= MAX_SEQUENCE:
            msg = "hook payload requires a positive integer relay_seq"
            raise ValueError(msg)
        return sequence

    def snapshot(self, session: str) -> HookContextSnapshot:
        """Return only curated context and its gap report, never raw events.

        Raises:
            LookupError: When the store holds no context for the session.
        """
        context = self._sessions.get(session)
        if context is None:
            msg = "no hook context for that session"
            raise LookupError(msg)
        return context.snapshot()

    def exchanges(self, session: str) -> tuple[Exchange, ...]:
        """Return the session's recent exchanges, oldest first; none if unknown."""
        context = self._sessions.get(session)
        return context.exchanges() if context is not None else ()

    def last_input(self, session: str) -> tuple[int, str]:
        """Return the newest submitted prompt without changing the snapshot schema."""
        context = self._sessions.get(session)
        return context.last_input() if context is not None else (0, "")

    def context(self, session: str) -> SessionContext:
        """Return the session's context; an unknown session reads as empty."""
        return self._sessions.get(session) or SessionContext()

    def decision_baseline(self, session: str) -> int:
        """Return the cursor of an outstanding worker question."""
        context = self._sessions.get(session)
        return context.decisions.baseline() if context is not None else 0

    def worker_sequence(self, session: str) -> int:
        """Return the newest admitted worker hook, excluding shared context hooks."""
        context = self._sessions.get(session)
        return context.decisions.latest if context is not None else 0

    def checkpoint(self, session: str) -> WorkerHookCheckpoint | None:
        """Read the managed projection with its sequence ordering."""
        context = self._sessions.get(session)
        return context.checkpoint() if context is not None else None

    def restore(self, session: str, checkpoint: WorkerHookCheckpoint | None) -> None:
        """Restore a managed projection, or start clean when no checkpoint exists."""
        context = SessionContext()
        if checkpoint is not None:
            context.restore(checkpoint)
        self._sessions.pin(session, context)

    def release_worker(self, session: str) -> None:
        """Return a terminal worker's context to the ordinary retention limit."""
        self._sessions.release(session)
