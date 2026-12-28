"""``LuxScenePublisher`` -- drain the scene mailbox and push through the LuxClient.

:meth:`submit` and :meth:`reinstall` run on the control-channel single-writer or
the listener and only hand the newest scene to a latest-wins :class:`SceneMailbox`
-- neither ever blocks. :meth:`run` is the publisher's own task: it drains the
mailbox and awaits the push, which is natively async on the ``LuxClient`` facade,
so a slow luxd cannot stall the event loop (and thus playback).

Only the user decides whether the Music window is on screen, and
:class:`LiveScene` holds that decision. The window starts closed: voxd starting,
voxd reconnecting to lux and lux restarting all leave it as it is.
:meth:`reinstall` is the Music menu click, the one way the window opens. While it
is open, a refresh whose render is byte-identical costs nothing, one whose values
moved is a field patch that leaves the frame where the user put it (docked
included), and one whose element roster changed re-installs.

The Music frame is owner-ended: the user's close reaches :meth:`end`, the handler
the hub listener's end server runs, which records the window closed and removes
its content. A push luxd refuses -- most often a scene that is gone because lux
restarted -- closes the window the same way and is never answered with an
install. From then on every refresh puts nothing on the wire, so a new track
never brings the window back; only the menu click does. :meth:`end` and each push
hold one lock, so a push planned before the close can never land after it.

A lux timeout / :class:`HubUnavailableError` is logged and dropped, and the live
scene steps back to what luxd last confirmed, so the next change re-sends what may
not have landed. No lux failure is propagated back into audio control.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import Ok

from punt_vox.core.lux_common import LiveScene
from punt_vox.core.lux_common.scene_push import NoPush
from punt_vox.daemon.music_player.lux_fault_boundary import LuxFaultBoundary
from punt_vox.daemon.music_player.lux_trace import LuxTrace
from punt_vox.daemon.music_player.scene_mailbox import SceneMailbox
from punt_vox.daemon.music_player.tab_bar import TabSelection

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient
    from punt_lux.wire.model.frame_generation import FrameGeneration
    from punt_lux.wire.operations import RenderRequest

    from punt_vox.core.lux_common import ScenePush
    from punt_vox.daemon.music_player.scene_mailbox import SceneDelivery
    from punt_vox.daemon.music_player.wire import MusicTab

__all__ = ["LuxScenePublisher"]

logger = logging.getLogger(__name__)
_trace = LuxTrace(logger)


@final
class LuxScenePublisher:
    """Own the scene mailbox and render each newest scene to luxd on its own task."""

    __slots__ = ("_client", "_connect", "_live", "_lock", "_mailbox", "_tabs")
    _connect: Callable[[], LuxClient]
    _client: LuxClient | None  # None until first connect / after a drop
    _mailbox: SceneMailbox
    _live: LiveScene
    # Held across plan-and-apply and across an end, so a close and a push never
    # interleave on the wire.
    _lock: asyncio.Lock
    _tabs: TabSelection

    def __new__(cls, connect: Callable[[], LuxClient]) -> Self:
        """Create a lux scene publisher; the Music window starts closed."""
        self = super().__new__(cls)
        self._connect = connect
        self._client = None
        self._mailbox = SceneMailbox()
        self._live = LiveScene()
        self._lock = asyncio.Lock()
        self._tabs = TabSelection()
        return self

    def submit(self, request: RenderRequest) -> None:
        """Hand the newest scene to the mailbox -- non-blocking, writer-safe."""
        self._mailbox.submit(request)

    def reinstall(self, request: RenderRequest) -> None:
        """Hand over a scene that opens the window and installs in full."""
        self._mailbox.reinstall(request)

    def select_tab(self, tab: MusicTab) -> None:
        """Take the user's tab and send the held scene again, now naming it.

        Every report is answered. Usually lux shows the tab already, but a whole
        scene naming the old one may have crossed the click and undone it.
        """
        self._tabs.report(tab)
        self._mailbox.resend()

    async def end(self, frame_id: str, generation: FrameGeneration) -> None:
        """End the Music window the user closed: record it closed, clear its content.

        The hub's end server runs this for a live close and for an end owed from
        while voxd was away; both must be idempotent. An owed end finds the content
        already gone, so a removal refused as ``not_found`` is logged and accepted;
        any other refusal is accepted too but warned about, because it means the
        content may still be on luxd. An absent luxd propagates: the end stays
        owed and the hub delivers it again.
        """
        async with self._lock:
            self._live.close()
            self._mailbox.withdraw()
            removed = await self._ensure_client().frame.remove(frame_id)
        if isinstance(removed, Ok):
            outcome, level = "done", logging.INFO
        else:
            outcome = f"refused: {removed.code}: {removed.reason}"
            level = logging.INFO if removed.code == "not_found" else logging.WARNING
        _trace.log(
            level,
            "Music window %s ended by the user (generation %s, removal %s)",
            frame_id,
            generation.serial,
            outcome,
        )

    async def run(self) -> None:
        """Drain the mailbox forever, rendering each newest scene to luxd.

        The per-scene guard is the last line of defence: any unexpected error
        rendering one scene is logged and the loop continues, so a display fault
        never kills the publisher task (and playback is untouched regardless).
        """
        while True:
            delivery = await self._mailbox.get()
            with LuxFaultBoundary(
                logger, "scene publisher: unexpected rendering error"
            ) as fault:
                await self._publish(delivery)
            if fault.failed():
                # An unexpected fault leaves no guarantee about what landed on
                # luxd: step back to what it last confirmed, as an outage does.
                self._live.retract()

    async def _publish(self, delivery: SceneDelivery) -> None:
        """Connect if needed and complete the planned push, dropping any lux failure."""
        request = delivery.request
        try:
            async with self._lock:
                client = self._ensure_client()
                push = self._plan(delivery)
                refusal = await push.apply(client)
        except HubUnavailableError:
            self._client = None  # force a reconnect on the next scene
            self._live.retract()  # re-send next time what may not have landed
            _trace.warning("luxd unavailable; dropped %s scene push", request.scene_id)
            return
        if refusal is not None:
            # A refusal is either lux restarting under an open window (the common,
            # expected case) or a projection defect; lux answers "rejected" for
            # both today and will distinguish them later. So it logs at warning,
            # with code and reason to tell them apart, and closes the window
            # rather than install, because only the user may put it back on screen.
            self._live.close()
            _trace.warning(
                "rejected scene: reason=hub_refused (%s: %s); window closed",
                refusal.code,
                refusal.reason,
            )
            return
        _trace.log(
            logging.DEBUG if isinstance(push, NoPush) else logging.INFO,
            "%s",
            push.summary,
        )

    def _plan(self, delivery: SceneDelivery) -> ScenePush:
        """Return the push this delivery asked for: a demanded install, or the plan."""
        request = self._tabs.name_in(delivery.request)
        if delivery.install:
            return self._live.install(request)
        return self._live.plan(request)

    def _ensure_client(self) -> LuxClient:
        """Return the connected client, building the facade on first use."""
        if self._client is None:
            self._client = self._connect()
        return self._client
