"""``PanelPush`` -- how the panel's held scene reaches luxd, and with what intent.

Two verbs, because a push carries an intent as well as a tree. :meth:`install`
shows the whole scene after a menu click or to correct a failed change. Reopening a
panel the user closed is not done here: the menu entry is registered with the
frame's id and the display reopens the frame itself on the click.
:meth:`refresh` writes the changed fields onto the installed scene and touches
frame, focus, and tab state not at all, which is what the confirm push behind a
click and every control-change re-push want: the panel is already on screen, and
where the user put it is where it should stay.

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
plan and its confirmation.

The music player needs no such lock: ``LuxScenePublisher`` drains its mailbox
from a single task and awaits each push to completion before taking the next, so
its pushes are serialized by construction rather than by a lock.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.lux_common import LiveScene

if TYPE_CHECKING:
    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import RenderRequest

    from punt_vox.lux_common import ScenePush

__all__ = ["PanelPush"]

logger = logging.getLogger(__name__)


@final
class PanelPush:
    """Send the panel's scene to luxd, installing or refreshing as asked."""

    __slots__ = ("_live", "_lock")
    _live: LiveScene
    # Held across plan-and-apply, never merely around the plan: the window the
    # lock exists to close is the await between claiming a render and landing it.
    _lock: asyncio.Lock

    def __new__(cls) -> Self:
        """Create a panel push."""
        self = super().__new__(cls)
        self._live = LiveScene()
        self._lock = asyncio.Lock()
        return self

    @property
    def has_confirmed_scene(self) -> bool:
        """Return whether a background push has a confirmed scene to refresh."""
        return not self._lock.locked() and self._live.armed

    async def install(self, client: LuxClient, request: RenderRequest) -> None:
        """Show ``request`` in full, whether or not it changed.

        The display reopens a closed frame on the click itself, so this push only
        has to make sure the content is there.
        """
        async with self._lock:
            await self._complete(client, self._live.install(request))

    async def refresh(
        self, client: LuxClient, request: RenderRequest, *, background: bool = False
    ) -> None:
        """Carry ``request`` onto the installed scene by the cheapest correct push.

        Nothing at all when the render is unchanged, a field patch when values
        moved, a full install only when the element roster or the frame shell
        changed and no patch could express it.

        A background refresh rechecks the patch base after any foreground
        install finishes: losing it during the read must not rearm polling.
        """
        async with self._lock:
            if self._live.armed or not background:
                await self._complete(client, self._live.plan(request))

    async def _complete(self, client: LuxClient, push: ScenePush) -> None:
        """Complete ``push``, logging a refusal.

        A refusal disarms the live scene: luxd kept whatever it had, so what we
        believe is installed is now a guess and the next push must install afresh
        rather than patch a tree that was never accepted. Any exception out of
        ``push.apply`` -- an absent luxd (``HubUnavailableError``, whose throttled
        reporting is the caller's outage guard's job) or anything unexpected --
        disarms for the identical reason: there is no guarantee what, if anything,
        actually landed. Caught as one clause, not one per exception type, because
        the action is the same regardless of which fault it was; each then
        propagates to let its own caller decide what the fault means.
        """
        try:
            refusal = await push.apply(client)
        except Exception:
            self._live.disarm()
            raise
        if refusal is not None:
            self._live.disarm()
            logger.error("vox-panel: luxd rejected the scene: %s", refusal.reason)
