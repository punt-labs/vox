"""``LuxScenePublisher`` -- drain the scene mailbox and push through the LuxClient.

:meth:`submit` and :meth:`reinstall` run on the control-channel single-writer or
the listener and only hand the newest scene to a latest-wins :class:`SceneMailbox`
-- neither ever blocks. :meth:`run` is the publisher's own task: it drains the
mailbox and awaits the push, which is natively async on the ``LuxClient`` facade,
so a slow luxd cannot stall the event loop (and thus playback).

Only the user decides whether the Music window is on screen, and
:class:`LiveWindow` holds that decision. The window starts closed: voxd starting,
voxd reconnecting to lux and lux restarting all leave it as it is.
:meth:`reinstall` is the Music menu click, the one way the window opens. While it
is open, a refresh whose render is byte-identical costs nothing, one whose values
moved is a field patch that leaves the frame where the user put it (docked
included), and one that adds or removes the Playing tab re-installs.

The Music frame is owner-ended: the user's close reaches :meth:`end`, the handler
the hub listener's end server runs, which records the window closed and removes
its content. A push luxd refuses because the scene is gone, as after a lux restart,
closes the window the same way and is never answered with an install. Any other
refusal means that lux could not draw the scene and the window is still on screen: it
stays open, and the scene is sent again, whole, as after an outage. From a close on,
every refresh puts nothing on the wire, so a new track never brings the window back;
only the menu click does.
:meth:`end` and each push hold one lock, so a push planned before the close can never
land after it. Neither waits for the size and the theme of the window, which
:class:`LookReader` asks for on a task beside this one; only a menu click gives it a
moment, before it takes the lock.

A lux timeout / :class:`HubUnavailableError` is logged. The scene is then sent again,
after a delay that doubles up to a cap, or at once when the hub connection returns, so
the window catches up without waiting for another change. It goes out whole, because
lux may have taken the push it did not answer: patches worked out against the wrong
tree would leave the Playing tab standing after playback ended. No lux failure is
propagated back into audio control.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Final, Self, final

from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import Ok

from punt_vox.core.lux_common.live_window import LiveWindow
from punt_vox.core.lux_common.scene_push import NoPush, PatchScene
from punt_vox.daemon.music_player.look_reader import LookReader
from punt_vox.daemon.music_player.lux_fault_boundary import LuxFaultBoundary
from punt_vox.daemon.music_player.lux_trace import LuxTrace
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.music_player.scene_mailbox import SceneMailbox
from punt_vox.daemon.music_player.tab_bar import TabSelection

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient
    from punt_lux.wire.model.frame_generation import FrameGeneration

    from punt_vox.core.lux_common import ScenePush
    from punt_vox.core.lux_common.live_window import AnsweredPush
    from punt_vox.daemon.music_player.ports import SceneWithLook
    from punt_vox.daemon.music_player.scene_mailbox import SceneDelivery
    from punt_vox.daemon.music_player.wire import MusicTab

__all__ = ["LuxScenePublisher"]

logger = logging.getLogger(__name__)
_trace = LuxTrace(logger)
# The element whose patch asks lux whether it still has the window.
_PROBE: Final = AlbumListScene.STATUS_ID
# The wait before a scene lux was away for, or refused, is sent again the first time.
_RETRY_SECONDS = 1.0
# What follows a push that leaves no window to send another to.
_STAYS_CLOSED: Final = "window closed until the user opens it"


@final
class LuxScenePublisher:
    """Own the scene mailbox and render each newest scene to luxd on its own task."""

    __slots__ = (
        "_client",
        "_connect",
        "_faults",
        "_look",
        "_mailbox",
        "_reason",
        "_tabs",
        "_window",
    )
    _connect: Callable[[], LuxClient]
    _client: LuxClient | None  # None until first connect / after a drop
    _mailbox: SceneMailbox
    _window: LiveWindow
    _tabs: TabSelection
    _look: LookReader
    _faults: LuxFaultBoundary
    _reason: str  # why the last push failed, empty once one has succeeded

    def __new__(cls, connect: Callable[[], LuxClient]) -> Self:
        """Create a lux scene publisher; the Music window starts closed."""
        self = super().__new__(cls)
        self._connect = connect
        self._client = None
        self._mailbox = SceneMailbox()
        self._window = LiveWindow(_PROBE, self._mailbox.resend, _RETRY_SECONDS)
        self._tabs = TabSelection()
        self._look = LookReader(
            self._ensure_client, self._mailbox.resend, lambda: self.is_watched
        )
        self._faults = LuxFaultBoundary(
            logger, "scene publisher: unexpected rendering error"
        )
        self._reason = ""
        return self

    @property
    def is_watched(self) -> bool:
        """Return whether the window is open and took the last scene sent to it.

        The moving bar asks before every step. Sending one while lux is away would
        make an attempt each second, where the retries wait longer each time.
        """
        return self._window.is_current

    def submit(self, scene: SceneWithLook) -> None:
        """Hand the newest scene to the mailbox -- non-blocking, writer-safe."""
        self._mailbox.submit(scene)

    def reinstall(self, scene: SceneWithLook) -> None:
        """Hand over a scene that opens the window and installs in full."""
        self._mailbox.reinstall(scene)

    def select_tab(self, tab: MusicTab) -> None:
        """Take the user's tab and send the held scene again, now naming it.

        Usually lux shows the tab already, but a whole scene naming the old one may
        have crossed the click and undone it. A click on a tab that has gone needs
        no answer: Music is the only tab left for lux to show.
        """
        self._tabs.report(tab)
        self._mailbox.resend()

    def reconnected(self) -> None:
        """Send a scene lost while lux was away now, rather than after its delay."""
        self._window.hurry()

    async def end(self, frame_id: str, generation: FrameGeneration) -> None:
        """End the Music window the user closed: record it closed, clear its content.

        The hub's end server runs this for a live close and for an end owed from
        while voxd was away; both must be idempotent. An owed end finds the content
        already gone, so a removal refused as ``not_found`` is logged and accepted;
        any other refusal is accepted too but warned about, because it means the
        content may still be on luxd. An absent luxd propagates: the end stays
        owed and the hub delivers it again.

        A menu click still waiting is withdrawn at once. One the user makes while
        the removal waits its turn is newer than the close, and opens the window.
        """
        self._mailbox.withdraw()
        removed = await self._window.close(self._ensure_client, frame_id)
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
        """Push each newest scene to luxd forever, and keep up with its window."""
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self._look.run())
            tasks.create_task(self._drain())

    async def _drain(self) -> None:
        """Drain the mailbox forever, rendering each newest scene to luxd.

        The scene of a menu click stays in the mailbox while the size is asked
        for, so that a close in the meantime still withdraws the click.

        The per-scene guard is the last line of defence: any unexpected error
        rendering one scene is logged, at DEBUG when it only comes again, and the
        loop continues, so a display fault never kills the publisher task (and
        playback is untouched regardless). A menu click starts afresh: the user is
        waiting for it, so its failure is logged in full whatever failed before.
        """
        while True:
            await self._mailbox.filled()
            if self._mailbox.holds_install:
                await self._look.settle()
            delivery = await self._mailbox.get()
            if delivery.install:
                self._reason = ""
                self._faults.forget()
            with self._faults:
                await self._publish(delivery)
            if self._faults.failed():
                self._reason = ""  # the fault was logged, and ends what went before
                await self._window.lost()

    async def _publish(self, delivery: SceneDelivery) -> None:
        """Connect if needed and push the scene; one lux misses goes out again."""
        try:
            answered = await self._push(delivery)
        except HubUnavailableError:
            self._client = None  # force a reconnect on the next scene
            await self._window.lost()
            self._log_failure(logging.WARNING, "luxd unavailable; scene push lost")
            return
        if answered.refusal is not None:
            if answered.is_click:
                _trace.log(answered.click_level, "%s", answered.refused_click)
            else:
                self._refused(answered)
            return
        self._reason = ""
        if self._window.is_open:
            self._look.refresh()
        _trace.log(
            logging.DEBUG if self._is_routine(answered.push) else logging.INFO,
            "%s",
            answered.push.summary,
        )

    async def _push(self, delivery: SceneDelivery) -> AnsweredPush:
        """Send the scene the way its delivery asks for: a menu click, or a refresh."""
        client = self._ensure_client()
        request = self._tabs.name_in(delivery.scene(self._look.look))
        if delivery.launch is None:
            return await self._window.refresh(client, request)
        # Only the scene of the click may carry its launch, which opens the window
        # in the Room where the user clicked.
        with delivery.launch.serving():
            return await self._window.install(client, request)

    def _log_failure(self, level: int, cause: str) -> None:
        """Log why a push failed and what follows, once for as long as that is so."""
        follows = "sending it whole later" if self._window.is_open else _STAYS_CLOSED
        reason = f"{cause}; {follows}"
        _trace.log(logging.DEBUG if reason == self._reason else level, "%s", reason)
        self._reason = reason

    @staticmethod
    def _is_routine(push: ScenePush) -> bool:
        """Return whether a push is one a log line each would drown the log with."""
        if isinstance(push, PatchScene):
            return push.patches.ids == (ProgressBar.ELEMENT_ID,)
        return isinstance(push, NoPush)

    def _refused(self, answered: AnsweredPush) -> None:
        """Log that lux no longer has the window, or that it says no to the scene."""
        if answered.found_no_window:
            self._reason = ""
            _trace.warning("%s; %s", answered.refused_because, _STAYS_CLOSED)
            return
        self._log_failure(logging.ERROR, f"scene refused ({answered.refused_because})")

    def _ensure_client(self) -> LuxClient:
        """Return the connected client, building the facade on first use."""
        if self._client is None:
            self._client = self._connect()
        return self._client
