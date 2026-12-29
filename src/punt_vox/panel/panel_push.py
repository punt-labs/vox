"""``PanelPush`` -- how the panel's held scene reaches luxd, and with what intent.

A push carries an intent as well as a tree. :meth:`install` opens the panel and
shows the whole scene, and only the user's menu click reaches it: no handshake, no
reconnect, no restart ever shows the panel. :meth:`reassert` shows the whole scene
again only over a panel the user has open, to correct a failed change.
:meth:`refresh` writes the changed fields onto the installed scene and touches
frame, focus, and tab state not at all, which is what the confirm push behind a
click and every control-change re-push want: the panel is already on screen, and
where the user put it is where it should stay. :meth:`close` is the user's close
of the owner-ended frame: the panel stays closed, and nothing but the next click
puts it back.

For a failure snap-back, ``refresh``'s diff is computed against the wrong tree.
A control widget
applies its change optimistically client-side the instant it fires, before
voxd has answered -- so when voxd's answer is a write failure, a rejection, or
a malformed event, the display already shows the guessed value and only luxd
knows it. ``refresh`` diffs the corrective render against ``_live``'s last
*successfully pushed* tree, which is the still-true value the widget was
supposed to keep showing -- so if the correction is otherwise identical to
that last push (the common case: only the notice text differs, or nothing at
all in the malformed-event path), the diff finds nothing to patch and the
widget never gets snapped back. A full reinstall reasserts every field,
control included, without answering a menu click.

Talking to luxd is a different job from holding the session's settings, so it
lives here rather than on :class:`~punt_vox.panel.service.VoxPanelService` --
the panel's counterpart to the music player's ``LuxScenePublisher``.

**The pushes are serialized, and must be.** Planning a push reads the last
render and claims the new one as installed; applying it is a separate await.
Between those two the event loop is free to run another push, and the panel's
leg hands every menu click and every control event to its own bare
``asyncio.create_task`` (:meth:`~punt_vox.panel.leg.VoxPanelLeg._start`) with no
ordering between them. One event loop is not one at a time.

Left unserialized, two pushes interleave badly: the second diffs against a tree
the first has claimed but not yet landed, and if the two reach luxd out of order
the screen ends up holding one render while this object believes another is
installed. Every later diff is then computed against the wrong base, so a field
that really changed is silently skipped -- and nothing heals it, because each
subsequent push looks locally consistent. A lock held across plan-and-apply is
what makes the claim honest: no push may observe ``_previous`` between another's
plan and its confirmation. Only :meth:`close` writes it without waiting for the
lock: a closed panel stays closed however the push in flight ends.

The music player's pushes need no lock among themselves: ``LuxScenePublisher``
drains its mailbox from a single task and awaits each push to completion before
taking the next. Its lock is there for the user's close alone.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_lux.wire.operations import OpError

from punt_vox.core.lux_common import LiveScene
from punt_vox.core.lux_common.scene_push import (
    WINDOW_GONE,
    InstallScene,
    RefreshWhole,
)
from punt_vox.panel.panel_scene import PanelScene

if TYPE_CHECKING:
    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import RenderRequest

    from punt_vox.core.lux_common import ScenePush

__all__ = ["PanelPush"]

logger = logging.getLogger(__name__)


@final
class PanelPush:
    """Send the panel's scene to luxd, installing or refreshing as asked."""

    __slots__ = ("_live", "_lock", "_unsure")
    _live: LiveScene
    # Held across plan-and-apply, never merely around the plan: the window the
    # lock exists to close is the await between claiming a render and landing it.
    _lock: asyncio.Lock
    # Whether luxd refused the last scene, so that the next one must go out whole.
    _unsure: bool

    def __new__(cls) -> Self:
        """Create a panel push; the panel starts closed until the user opens it."""
        self = super().__new__(cls)
        self._live = LiveScene()
        self._lock = asyncio.Lock()
        self._unsure = False
        return self

    @property
    def has_confirmed_scene(self) -> bool:
        """Return whether a background push has an open panel to refresh."""
        return not self._lock.locked() and self._live.is_open

    async def install(self, client: LuxClient, request: RenderRequest) -> None:
        """Open the panel and show ``request`` in full -- the user's menu click."""
        async with self._lock:
            await self._complete(client, self._live.install(request))

    async def reassert(self, client: LuxClient, request: RenderRequest) -> None:
        """Show ``request`` in full over an open panel; nothing while it is closed."""
        async with self._lock:
            await self._complete(client, self._unasked(self._live.reassert(request)))

    async def close(self, client: LuxClient, frame_id: str) -> None:
        """Record the panel closed by the user and remove its content.

        The panel counts as closed at once, so a refresh waiting for its turn
        sends nothing. The removal follows a push already on its way to luxd,
        which could otherwise land after it. A menu click waiting ahead of the
        removal opens the panel again, so the close is recorded once more there.

        Idempotent: an end owed from while the panel was away finds the content
        already gone, and a removal refused as ``not_found`` is logged and
        accepted. Any other refusal is accepted too but warned about, because it
        means the content may still be on luxd.
        """
        self._live.close()
        async with self._lock:
            self._live.close()
            removed = await client.frame.remove(frame_id)
        if not isinstance(removed, OpError):
            logger.info("vox-panel: closed by the user")
            return
        logger.log(
            logging.INFO if removed.code == "not_found" else logging.WARNING,
            "vox-panel: closed; removal refused (%s: %s)",
            removed.code,
            removed.reason,
        )

    async def refresh(self, client: LuxClient, request: RenderRequest) -> None:
        """Carry ``request`` onto the installed scene by the cheapest correct push.

        Nothing at all when the render is unchanged or the panel is closed, a
        field patch when values moved, a full install only when the element roster
        or the frame shell changed and no patch could express it, or when luxd
        refused the scene before. A refresh never opens a closed panel, whoever
        asked for it.
        """
        async with self._lock:
            planned = self._live.reassert if self._unsure else self._live.plan
            await self._complete(client, self._unasked(planned(request)))

    @staticmethod
    def _unasked(push: ScenePush) -> ScenePush:
        """Return ``push`` so that it creates no window lux does not have."""
        if isinstance(push, InstallScene):
            return RefreshWhole(push, PanelScene.STATUS_ID)
        return push

    async def _complete(self, client: LuxClient, push: ScenePush) -> None:
        """Complete ``push``, logging a refusal.

        A scene refused as ``not_found`` has no window, as after a lux restart:
        the panel closes, and only the user's click may put it back. Any other
        refusal is about the scene, and its window is still on screen. The panel
        stays open and the next push sends the whole scene. Any exception out of
        ``push.apply`` -- an absent luxd (``HubUnavailableError``, whose throttled
        reporting is the caller's outage guard's job) or anything unexpected --
        steps back to what luxd last confirmed: there is no guarantee what, if
        anything, actually landed. Caught as one clause, not one per exception
        type, because the action is the same regardless of which fault it was;
        each then
        propagates to let its own caller decide what the fault means.
        """
        try:
            refusal = await push.apply(client)
        except Exception:
            self._live.retract()
            raise
        self._unsure = False
        if refusal is not None:
            self._refused(refusal)

    def _refused(self, refusal: OpError) -> None:
        """Close a panel luxd no longer has; keep any other one open."""
        if refusal.code == WINDOW_GONE:
            self._live.close()
        else:
            self._live.retract()
            self._unsure = True
        logger.warning(
            "vox-panel: luxd rejected the scene (%s: %s); %s",
            refusal.code,
            refusal.reason,
            "sending it whole next time" if self._live.is_open else "panel closed",
        )
