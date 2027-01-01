"""``RetryTimer`` -- do something again after it failed, later each time in a row."""

from __future__ import annotations

import asyncio
from contextvars import Context
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.lux_common import hub_retry

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["RetryTimer"]


@final
class RetryTimer:
    """Call one action again after a failure, until its owner reports success.

    The delay doubles with every failure in a row, up to the cap every lux retry
    has. The owner reports what became of each attempt; the timer only knows when to
    make the next one. Every method runs on the event loop.

    The action runs in an empty context. A failure is often reported from the task that
    serves a menu click, whose context holds the click's launch, and a timer or a task
    copies the context it is made in. Only the scene of the click may use its launch.
    """

    __slots__ = ("_action", "_backoff", "_failing", "_waiting")
    _action: Callable[[], None]
    _backoff: hub_retry.HubBackoff
    # Whether the last attempt failed. Still true while the next one runs.
    _failing: bool
    # PY-TS-14: ``None`` while no attempt waits for its time.
    _waiting: asyncio.TimerHandle | None

    def __new__(cls, action: Callable[[], None], initial: float) -> Self:
        """Retry ``action``, waiting ``initial`` seconds the first time."""
        self = super().__new__(cls)
        self._action = action
        self._backoff = hub_retry.HubBackoff(initial)
        self._failing = False
        self._waiting = None
        return self

    @property
    def is_failing(self) -> bool:
        """Return whether the last attempt failed and none has succeeded since."""
        return self._failing

    def failed(self) -> None:
        """Arrange the next attempt, unless one is already waiting."""
        self._failing = True
        if self._waiting is None:
            loop = asyncio.get_running_loop()
            self._waiting = loop.call_later(self._backoff.next_delay(), self._act)

    def succeeded(self) -> None:
        """Drop the waiting attempt and start the next failure at the first delay."""
        self._cancel()
        self._failing = False
        self._backoff.reset()

    def hurry(self) -> None:
        """Make the next attempt now, if the last one failed."""
        if self._failing:
            self._act()

    def _act(self) -> None:
        """Make the attempt that was waiting."""
        self._cancel()
        Context().run(self._action)

    def _cancel(self) -> None:
        """Forget the waiting attempt, if there is one."""
        if self._waiting is not None:
            self._waiting.cancel()
            self._waiting = None
