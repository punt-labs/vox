"""``TextSize`` -- how large the user has lux draw its text."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Final, Self, final

from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import OpError

from punt_vox.daemon.music_player.lux_fault_boundary import LuxFaultBoundary
from punt_vox.daemon.music_player.lux_trace import LuxTrace

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient

__all__ = ["TextSize"]

_logger = logging.getLogger(__name__)
_trace = LuxTrace(_logger)


# How long the menu click waits for the size. Lux answers in 60 to 190 ms.
_CLICK_WAITS_SECONDS: Final = 0.3


@final
class TextSize:
    """Ask lux for its text size, as a multiple of its default one.

    Lux enlarges every drawing by that much, so a drawing that is to have a certain
    size on the screen has to be made for it. The user can change the size at any time
    and lux tells nobody, so it is asked for again after each push. The questions are
    put by a task of their own, :meth:`run`, one at a time: a slow lux keeps nobody
    waiting, and the scene is drawn again when the answer is a new size.
    """

    __slots__ = ("_answered", "_changed", "_client", "_is_known", "_scale", "_wanted")
    _client: Callable[[], LuxClient]
    _changed: Callable[[], None]
    _scale: float
    _is_known: bool  # whether lux answered when it was asked last
    _wanted: asyncio.Event  # set while a question is to be put
    _answered: asyncio.Event  # set once a question has ended, answered or not

    def __new__(
        cls, client: Callable[[], LuxClient], changed: Callable[[], None]
    ) -> Self:
        """Create a text size that is lux's default until lux has been asked."""
        self = super().__new__(cls)
        self._client = client
        self._changed = changed
        self._scale = 1.0
        self._is_known = True
        self._wanted = asyncio.Event()
        self._answered = asyncio.Event()
        return self

    @property
    def scale(self) -> float:
        """Return the size lux named last."""
        return self._scale

    def refresh(self) -> None:
        """Have the size asked for again, without waiting for it."""
        self._wanted.set()

    async def settle(self) -> None:
        """Ask for the size and wait for it, but only as long as a click can."""
        self._answered.clear()
        self.refresh()
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(_CLICK_WAITS_SECONDS):
                await self._answered.wait()

    async def run(self) -> None:
        """Put each question asked for, forever, and report a size that is new."""
        while True:
            await self._wanted.wait()
            self._wanted.clear()
            before = self._scale
            with LuxFaultBoundary(_logger, "text size: unexpected error"):
                await self._ask()
            self._answered.set()
            if self._scale != before:
                self._changed()

    async def _ask(self) -> None:
        """Take the size lux has now, or keep the last one if it does not say.

        A lux that is away is for the next push to deal with.
        """
        try:
            window = await self._client().display.get_window()
        except HubUnavailableError as exc:
            self._unanswered(str(exc))
            return
        if isinstance(window, OpError):
            self._unanswered(f"{window.code}: {window.reason}")
            return
        self._scale = window.font_scale
        self._is_known = True

    def _unanswered(self, reason: str) -> None:
        """Log the first of several questions in a row that had no answer."""
        _trace.log(
            logging.WARNING if self._is_known else logging.DEBUG,
            "lux did not say its text size (%s); drawing for %.2f times its default",
            reason,
            self._scale,
        )
        self._is_known = False
