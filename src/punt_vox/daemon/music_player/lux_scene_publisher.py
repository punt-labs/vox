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

A lux timeout / :class:`HubUnavailableError` is logged, and the live scene steps back
to what luxd last confirmed. The scene is then sent again, after a delay
that doubles up to a cap, or at once when the hub connection returns, so the window
catches up without waiting for another change. When that was a whole scene, the next
one goes out whole too: patches worked out against the wrong tree would leave the
Playing tab standing after playback ended. No lux failure is propagated back into
audio control.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final

from punt_lux.client.rest_transport import HubUnavailableError
from punt_lux.wire.operations import Ok, OpError, UpdateRequest

from punt_vox.core.lux_common import LiveScene
from punt_vox.core.lux_common.scene_push import InstallScene, NoPush, PatchScene
from punt_vox.daemon.music_player.look_reader import LookReader
from punt_vox.daemon.music_player.lux_fault_boundary import LuxFaultBoundary
from punt_vox.daemon.music_player.lux_trace import LuxTrace
from punt_vox.daemon.music_player.progress_bar import ProgressBar
from punt_vox.daemon.music_player.retry_timer import RetryTimer
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.music_player.scene_mailbox import SceneMailbox
from punt_vox.daemon.music_player.tab_bar import TabSelection

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient
    from punt_lux.wire.model.frame_generation import FrameGeneration

    from punt_vox.core.lux_common import ScenePush
    from punt_vox.daemon.music_player.ports import SceneWithLook
    from punt_vox.daemon.music_player.scene_mailbox import SceneDelivery
    from punt_vox.daemon.music_player.wire import MusicTab

__all__ = ["LuxScenePublisher", "RefreshWhole"]

logger = logging.getLogger(__name__)
_trace = LuxTrace(logger)
# The element whose patch asks lux whether it still has the window.
_PROBE: Final = AlbumListScene.STATUS_ID
# How luxd refuses a scene it does not have. Every other code is about a window that
# is on screen.
_WINDOW_GONE: Final = "not_found"
# The wait before a scene lux was away for, or refused, is sent again the first time.
_RETRY_SECONDS = 1.0


@final
@dataclass(frozen=True, slots=True)
class RefreshWhole:
    """Send a whole scene that no user asked for, into an open window only.

    Playback starting or ending changes the tabs, which no patch can express. But a
    whole scene also creates the window where lux has none -- after a lux restart,
    say -- and only the user opens it. A patch creates nothing, so one goes first: if
    luxd does not find its target the window is gone, and the scene stays unsent. A
    patch refused for another reason still found the window, and a whole scene is what
    mends one luxd could not draw.
    """

    install: InstallScene

    async def apply(self, client: LuxClient) -> OpError | None:
        """Ask whether the window is there, then send the scene; return a refusal."""
        request = self.install.request
        status = next(e for e in request.elements if e["id"] == _PROBE)
        probe = UpdateRequest.parse(
            [{"id": _PROBE, "set": {"content": status["content"]}}]
        )
        gone = await client.scene.update(request.scene_id, probe)
        if isinstance(gone, OpError) and gone.code == _WINDOW_GONE:
            return gone
        return await self.install.apply(client)

    @property
    def summary(self) -> str:
        """Return the install line."""
        return self.install.summary


@final
class LuxScenePublisher:
    """Own the scene mailbox and render each newest scene to luxd on its own task."""

    __slots__ = (
        "_client",
        "_connect",
        "_live",
        "_lock",
        "_look",
        "_mailbox",
        "_reason",
        "_retry",
        "_tabs",
        "_unsure",
    )
    _connect: Callable[[], LuxClient]
    _client: LuxClient | None  # None until first connect / after a drop
    _mailbox: SceneMailbox
    _retry: RetryTimer
    _live: LiveScene
    # Held across plan-and-apply and across an end, so a close and a push never
    # interleave on the wire.
    _lock: asyncio.Lock
    _tabs: TabSelection
    _look: LookReader
    # Whether the next scene must go out whole: luxd refused the last one, or a whole
    # one may or may not have reached it.
    _unsure: bool
    _reason: str  # why the last push failed, empty once one has succeeded

    def __new__(cls, connect: Callable[[], LuxClient]) -> Self:
        """Create a lux scene publisher; the Music window starts closed."""
        self = super().__new__(cls)
        self._connect = connect
        self._client = None
        self._mailbox = SceneMailbox()
        self._retry = RetryTimer(self._mailbox.resend, _RETRY_SECONDS)
        self._live = LiveScene()
        self._lock = asyncio.Lock()
        self._tabs = TabSelection()
        self._look = LookReader(
            self._ensure_client, self._mailbox.resend, lambda: self.is_watched
        )
        self._unsure = False
        self._reason = ""
        return self

    @property
    def is_watched(self) -> bool:
        """Return whether the window is open and took the last scene sent to it.

        The moving bar asks before every step. Sending one while lux is away would
        make an attempt each second, where the retries wait longer each time.
        """
        return self._live.is_open and not (self._unsure or self._retry.is_failing)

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
        self._retry.hurry()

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
        """Push each newest scene to luxd forever, and keep up with its window."""
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self._look.run())
            tasks.create_task(self._drain())

    async def _drain(self) -> None:
        """Drain the mailbox forever, rendering each newest scene to luxd.

        The scene of a menu click stays in the mailbox while the size is asked
        for, so that a close in the meantime still withdraws the click.

        The per-scene guard is the last line of defence: any unexpected error
        rendering one scene is logged and the loop continues, so a display fault
        never kills the publisher task (and playback is untouched regardless).
        """
        while True:
            await self._mailbox.filled()
            if self._mailbox.holds_install:
                await self._look.settle()
            delivery = await self._mailbox.get()
            with LuxFaultBoundary(
                logger, "scene publisher: unexpected rendering error"
            ) as fault:
                await self._publish(delivery)
            if fault.failed():
                self._reason = ""  # the fault was logged, and ends what went before
                self._send_again()

    async def _publish(self, delivery: SceneDelivery) -> None:
        """Connect if needed and complete the planned push, or arrange to retry it."""
        try:
            async with self._lock:
                client = self._ensure_client()
                push = self._plan(delivery)
                refusal = await self._apply(push, client)
        except HubUnavailableError:
            self._client = None  # force a reconnect on the next scene
            self._log_failure(
                logging.WARNING,
                "luxd unavailable; scene push lost, sending it again later",
            )
            self._retry.failed()
            return
        if refusal is not None:
            self._refused(refusal)
            return
        self._retry.succeeded()
        self._reason = ""
        if self._live.is_open:
            self._look.refresh()
        _trace.log(
            logging.DEBUG if self._is_routine(push) else logging.INFO,
            "%s",
            push.summary,
        )

    async def _apply(self, push: ScenePush, client: LuxClient) -> OpError | None:
        """Complete ``push``; if it raises, step back to what luxd last confirmed.

        Whether it landed is then unknown, so it has to go out again. Nothing steps
        back for a scene that never became a push: that would take an open window
        for a closed one.
        """
        # Stays set if the push raises.
        self._unsure = isinstance(push, InstallScene | RefreshWhole)
        try:
            refusal = await push.apply(client)
        except Exception:
            self._live.retract()
            raise
        self._unsure = False
        return refusal

    def _log_failure(self, level: int, reason: str) -> None:
        """Log why the window is out of date, once for as long as that is why."""
        _trace.log(logging.DEBUG if reason == self._reason else level, "%s", reason)
        self._reason = reason

    @staticmethod
    def _is_routine(push: ScenePush) -> bool:
        """Return whether a push is one a log line each would drown the log with."""
        if isinstance(push, PatchScene):
            return push.patches.ids == (ProgressBar.ELEMENT_ID,)
        return isinstance(push, NoPush)

    def _refused(self, refusal: OpError) -> None:
        """Close a window luxd no longer has; keep any other one open."""
        if refusal.code == _WINDOW_GONE:
            self._live.close()
            self._retry.succeeded()
            self._reason = ""
            _trace.warning(
                "%s: %s; window closed until the user opens it",
                refusal.code,
                refusal.reason,
            )
            return
        # Lux says no to the scene, not to the window.
        self._live.retract()
        self._unsure = True
        self._log_failure(
            logging.ERROR,
            f"scene refused ({refusal.code}: {refusal.reason}); sending it whole later",
        )
        self._send_again()

    def _send_again(self) -> None:
        """Arrange for the scene to go out again, if there is a window for it."""
        if self._live.is_open:
            self._retry.failed()
        else:
            self._retry.succeeded()

    def _plan(self, delivery: SceneDelivery) -> ScenePush:
        """Return the push this delivery asked for: a demanded install, or the plan."""
        request = self._tabs.name_in(delivery.scene(self._look.look))
        if delivery.install:
            return self._live.install(request)
        planned = self._live.reassert if self._unsure else self._live.plan
        push = planned(request)
        return RefreshWhole(push) if isinstance(push, InstallScene) else push

    def _ensure_client(self) -> LuxClient:
        """Return the connected client, building the facade on first use."""
        if self._client is None:
            self._client = self._connect()
        return self._client
