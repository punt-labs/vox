"""``PanelPush`` -- how the panel's held scene reaches luxd, and with what intent.

A push carries an intent as well as a tree. :meth:`~PanelPush.install` opens the
panel and shows the whole scene, and only the user's menu click reaches it: no
handshake, no reconnect, no restart and no retry ever shows the panel.
:meth:`~PanelPush.refresh` writes the changed fields onto the installed scene and
leaves frame, focus and tab state alone, which is what the confirm push behind a
click and every control-change re-push want: the panel is already on screen, and
where the user put it is where it should stay. :meth:`~PanelPush.close` is the
user's close of the owner-ended frame: the panel stays closed until the next click.

:meth:`~PanelPush.reassert` sends the whole scene over an open panel, to correct a
failed change, because ``refresh`` cannot. A control applies its change on screen the
instant it is used, before voxd has answered. When voxd then refuses, the held
settings are still the ones luxd last confirmed, so comparing the two finds nothing to
patch, and the control would keep the value nobody saved.

The same is true when no push was made at all, for want of a luxd or because of a
fault: the panel may show a control's own guess, which no comparison finds. So the
scene after a lost one goes out whole.

:class:`~punt_vox.core.lux_common.live_window.LiveWindow` owns the rest: pushes take
turns, a scene luxd missed or refused goes out again until it lands, and a window luxd
no longer has closes the panel. This class adds what is the panel's own: which element
to ask after, and what the log says.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_lux.wire.operations import OpError

from punt_vox.core.lux_common.live_window import LiveWindow
from punt_vox.panel.panel_scene import PanelScene

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import RenderRequest

    from punt_vox.core.lux_common.live_window import AnsweredPush

__all__ = ["PanelPush"]

logger = logging.getLogger(__name__)
# The wait before a scene luxd missed or refused is sent again the first time.
_RETRY_SECONDS = 1.0


@final
class PanelPush:
    """Send the panel's scene to luxd, installing or refreshing as asked."""

    __slots__ = ("_reason", "_resend", "_window")
    _window: LiveWindow
    # Sends the held scene again; the owner of the lux client supplies it.
    _resend: Callable[[], None]
    # Why luxd refused the last scene; empty once it has taken one.
    _reason: str

    def __new__(cls) -> Self:
        """Create a panel push; the panel starts closed until the user opens it."""
        self = super().__new__(cls)
        self._resend = lambda: None
        self._window = LiveWindow(
            PanelScene.STATUS_ID, lambda: self._resend(), _RETRY_SECONDS
        )
        self._reason = ""
        return self

    @property
    def has_confirmed_scene(self) -> bool:
        """Return whether a background push has an open panel to refresh."""
        return self._window.is_open and not self._window.is_busy

    def resend_with(self, resend: Callable[[], None]) -> None:
        """Send the held scene again through ``resend``, which must not block."""
        self._resend = resend

    def hurry(self) -> None:
        """Send a scene luxd was away for now, rather than after its delay."""
        self._window.hurry()

    async def lost(self) -> None:
        """Send the held scene again later, whole: a push of it never began."""
        await self._window.lost(whole=True)

    async def install(self, client: LuxClient, request: RenderRequest) -> bool:
        """Open the panel and show ``request`` in full -- the user's menu click.

        Like the other pushes, it returns whether luxd answered one.
        """
        return await self._answered(self._window.install(client, request))

    async def reassert(self, client: LuxClient, request: RenderRequest) -> bool:
        """Show ``request`` in full over an open panel; nothing while it is closed."""
        return await self._answered(self._window.reassert(client, request))

    async def refresh(self, client: LuxClient, request: RenderRequest) -> bool:
        """Carry ``request`` onto the installed scene by the cheapest correct push.

        Nothing at all when the render is unchanged or the panel is closed, a
        field patch when values moved, and the whole scene when no patch could
        express the change or luxd missed or refused the scene before. A refresh
        never opens a closed panel, whoever asked for it.
        """
        return await self._answered(self._window.refresh(client, request))

    async def close(self, connect: Callable[[], LuxClient], frame_id: str) -> None:
        """Record the panel closed by the user and remove its content.

        The panel counts as closed at once, before a client is asked for, so
        nothing waiting to be sent brings it back even while luxd is away.

        An end owed from while the panel was away finds the content already gone,
        so a removal refused as ``not_found`` is logged and accepted. Any other
        refusal is accepted too but warned about, because it means the content may
        still be on luxd.
        """
        removed = await self._window.close(connect, frame_id)
        if not isinstance(removed, OpError):
            logger.info("vox-panel: closed by the user")
            return
        logger.log(
            logging.INFO if removed.code == "not_found" else logging.WARNING,
            "vox-panel: closed; removal refused (%s: %s)",
            removed.code,
            removed.reason,
        )

    async def _answered(self, push: Awaitable[AnsweredPush]) -> bool:
        """Await ``push``, logging a refusal; return whether luxd was asked at all.

        An exception propagates: its caller decides what the fault means.
        """
        answered = await push
        if answered.is_click or answered.refusal is None:
            self._reason = ""
        if answered.refusal is not None:
            log = self._log_click if answered.is_click else self._log_refresh
            log(answered)
        return answered.was_sent

    @staticmethod
    def _log_click(answered: AnsweredPush) -> None:
        """Log why luxd refused a menu click, every time: the user is waiting."""
        level = min(answered.click_level, logging.WARNING)
        logger.log(level, "vox-panel: %s", answered.refused_click)

    def _log_refresh(self, answered: AnsweredPush) -> None:
        """Log why luxd refused the scene, once for as long as an open panel waits."""
        reason = answered.refused_because
        logger.log(
            logging.DEBUG if reason == self._reason else logging.WARNING,
            "vox-panel: luxd rejected the scene (%s); %s",
            reason,
            "sending it whole later"
            if answered.is_open
            else "the panel stays closed until the next click",
        )
        self._reason = reason if answered.is_open else ""
