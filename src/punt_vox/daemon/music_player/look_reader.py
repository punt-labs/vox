"""``LookReader`` -- ask lux for its theme, its text size and the window's width."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Final, Self, final

from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import OpError
from punt_lux.wire.operations.inspect_scope import InspectScope
from punt_lux.wire.operations.query_geometry import GeometryPresent

from punt_vox.daemon.music_player.lux_fault_boundary import LuxFaultBoundary
from punt_vox.daemon.music_player.lux_trace import LuxTrace
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.music_player.window_look import PALETTES, WindowLook
from punt_vox.daemon.music_player.window_size import WindowSize

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient
    from punt_lux.wire.operations.query_inspection import SceneInspection

__all__ = ["LookReader"]

_logger = logging.getLogger(__name__)
_trace = LuxTrace(_logger)
_PAINTED: Final = InspectScope(want_geometry=True)
_STEPS: Final = 20  # a scale of the desktop is a multiple of a twentieth

# How long the menu click waits for the answers. Lux gives them in 60 to 190 ms.
_CLICK_WAITS_SECONDS: Final = 0.3

# How long an open window goes without a question. While music plays each second's push
# asks one, and while it is paused nothing else does.
_EVERY_SECONDS: Final = 2.0

# How long a first reading of a new size has to last. Lux tells what it painted last,
# which can be the picture from before the push.
_LASTS_SECONDS: Final = 0.1


@final
class LookReader:
    """Ask lux for its theme, how large its text is and how wide the Music window.

    Lux enlarges every drawing by the text size and by the scale of the desktop, so a
    drawing that is to have a certain size on the screen has to be made for both. It
    names only the first; the second shows in how large the bar was painted.

    The user can change all of it at any time and lux tells nobody, so it is asked
    for again after each push, and every so often while the window is ``watched``. The
    questions are put by a task of their own, :meth:`run`, one at a time: a slow lux
    keeps nobody waiting, and the scene is drawn again when the answer is new.
    """

    __slots__ = (
        "_answered",
        "_changed",
        "_client",
        "_desktop",
        "_is_known",
        "_look",
        "_wanted",
        "_watched",
    )
    _client: Callable[[], LuxClient]
    _changed: Callable[[], None]
    _watched: Callable[[], bool]
    _look: WindowLook
    _desktop: float  # the scale of the desktop, as the painted bar showed it last
    _is_known: bool  # whether lux answered when it was asked last
    _wanted: asyncio.Event  # set while a question is to be put
    _answered: asyncio.Event  # set once a question has ended, answered or not

    def __new__(
        cls,
        client: Callable[[], LuxClient],
        changed: Callable[[], None],
        watched: Callable[[], bool],
    ) -> Self:
        """Create a reader that has the window at lux's defaults until it has asked."""
        self = super().__new__(cls)
        self._client = client
        self._changed = changed
        self._watched = watched
        self._look = WindowLook()
        self._desktop = 1.0
        self._is_known = True
        self._wanted = asyncio.Event()
        self._answered = asyncio.Event()
        return self

    @property
    def look(self) -> WindowLook:
        """Return the look read last."""
        return self._look

    def refresh(self) -> None:
        """Have the look asked for again, without waiting for it."""
        self._wanted.set()

    async def settle(self) -> None:
        """Ask for the look and wait for it, but only as long as a click can."""
        self._answered.clear()
        self.refresh()
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(_CLICK_WAITS_SECONDS):
                await self._answered.wait()

    async def run(self) -> None:
        """Put each question asked for, forever, and report a look that is new."""
        while True:
            await self._due()
            self._wanted.clear()
            before = self._look
            with LuxFaultBoundary(_logger, "window look: unexpected error"):
                self._look = await self._read()
            self._answered.set()
            if self._look != before:
                self._changed()

    async def _due(self) -> None:
        """Wait until a question is asked for, or an open window has had none long."""
        while not self._wanted.is_set():
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_EVERY_SECONDS):
                    await self._wanted.wait()
            if self._watched():
                self.refresh()

    async def _read(self) -> WindowLook:
        """Return the look the window has, once a new size is read twice in a row."""
        look, painted = await self._ask()
        while painted and look.size != self._look.size:
            await asyncio.sleep(_LASTS_SECONDS)
            first = look
            look, painted = await self._ask()
            if look == first:
                break
        return look

    async def _ask(self) -> tuple[WindowLook, bool]:
        """Return the look lux gives now, and whether the window was painted.

        What lux does not say stays as it was. A lux that is away is for the next push
        to deal with.
        """
        client = self._client()
        try:
            window, theme, scene = await asyncio.gather(
                client.display.get_window(),
                client.display.get_theme(),
                client.scene.inspect(AlbumListScene.FRAME_ID, _PAINTED),
            )
        except HubUnavailableError as exc:
            self._unanswered(str(exc))
            return self._look, False
        refusals = [a for a in (window, theme) if isinstance(a, OpError)]
        for refusal in refusals:
            self._unanswered(f"{refusal.code}: {refusal.reason}")
        self._is_known = not refusals
        size, palette, painted = self._look.size, self._look.palette, False
        if not isinstance(window, OpError):
            size, painted = self._measured(window.font_scale, scene)
        if not isinstance(theme, OpError):
            palette = PALETTES[theme.theme]
        return WindowLook(size, palette), painted

    def _measured(
        self, text: float, scene: SceneInspection | OpError
    ) -> tuple[WindowSize, bool]:
        """Return the size for a text size, and whether the window was painted."""
        width = self._look.size.width
        painted = self._painted(scene)
        if painted is not None:
            width, enlarged = painted
            # Lux takes whole units and paints to a fraction of a pixel.
            self._desktop = round(enlarged / text * _STEPS) / _STEPS
        return WindowSize(text * self._desktop, width), painted is not None

    # None: the window is closed or put away, or lux does not say.
    @staticmethod
    def _painted(scene: SceneInspection | OpError) -> tuple[int, float] | None:
        """Return the width of the window and how much lux enlarged the bar."""
        if isinstance(scene, OpError) or not isinstance(
            scene.geometry, GeometryPresent
        ):
            return None
        frame = scene.geometry.frame
        bar = scene.geometry.elements.get(ProgressBar.ELEMENT_ID)
        waiting = list(scene.elements)
        while frame is not None and bar is not None and waiting:
            element = waiting.pop()
            waiting.extend(element.children)
            units = element.resolved_props.get("width")
            if element.id == ProgressBar.ELEMENT_ID and isinstance(units, int):
                return round(frame.rect.width), bar.rect.width / units
        return None

    def _unanswered(self, reason: str) -> None:
        """Log the first of several questions in a row that had no answer."""
        _trace.log(
            logging.WARNING if self._is_known else logging.DEBUG,
            "lux did not say its text size and its theme (%s); the window stays as it "
            "was, drawn for %.2f times the default",
            reason,
            self._look.size.text_scale,
        )
        self._is_known = False
