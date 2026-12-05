"""Retain active managed sessions independently of ordinary hook context."""

from __future__ import annotations

import logging
from collections import OrderedDict
from threading import Lock
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from punt_vox.voxd.hook_session_context import SessionContext

__all__ = ["HookSessions"]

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

    def remember(self, session: str, context: SessionContext, *, managed: bool) -> None:
        """Retain a context according to its lifetime."""
        with self._lock:
            held = set(self._ordinary)
            if managed:
                self._ordinary.pop(session, None)
                self._workers[session] = context
            elif session not in self._workers:
                self._remember_ordinary(session, context)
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
