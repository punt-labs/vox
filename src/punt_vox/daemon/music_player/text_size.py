"""``TextSize`` -- how large the user has lux draw its text."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import OpError

from punt_vox.daemon.music_player.lux_trace import LuxTrace

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient

__all__ = ["TextSize"]

_trace = LuxTrace(logging.getLogger(__name__))


@final
class TextSize:
    """Ask lux for its text size, as a multiple of its default one.

    Lux enlarges every drawing by that much, so a drawing that is to have a certain
    size on the screen has to be made for it. The user can change the size at any time
    and lux tells nobody, so it is asked for again before each push.
    """

    __slots__ = ("_is_known", "_scale")
    _scale: float
    _is_known: bool  # whether lux answered when it was asked last

    def __new__(cls) -> Self:
        """Create a text size that is lux's default until lux has been asked."""
        self = super().__new__(cls)
        self._scale = 1.0
        self._is_known = True
        return self

    @property
    def scale(self) -> float:
        """Return the size lux named last."""
        return self._scale

    async def ask(self, client: Callable[[], LuxClient]) -> None:
        """Take the size lux has now, or keep the last one if it does not say.

        A lux that is away is for the push that follows to deal with.
        """
        try:
            window = await client().display.get_window()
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
