"""``SceneMailbox`` -- a latest-wins one-slot handoff from the writer to luxd.

The control-channel single-writer must never block on a slow display, so it only
:meth:`submit`s the freshly projected scene here (synchronous, non-blocking) and
returns. The publisher's own task :meth:`get`s the newest scene, coalescing every
intermediate submitted since the last drain to the latest -- so a stalled push can
never back pressure the writer, and a burst of state changes collapses to one PUT.

The *install intent* is sticky across that coalescing, and deliberately so. Most
submits are refreshes, which patch the installed scene and leave the frame where
the user put it; a menu click instead asks for an install,
which the publisher serves with a full ``show`` push. If a click and three
refreshes coalesce into one drain, dropping the click's intent would swallow the
very gesture that meant "put the whole scene back". So the intent is kept as
scenes arrive and cleared only when the drainer takes the delivery -- or when the
user closes the window behind a click still waiting. :meth:`SceneMailbox.withdraw`
drops only the install intent; the held scene stays, so the drain that follows is
a plain refresh, which puts nothing on the wire for a closed window.

The intent is the click's :class:`WindowLaunch`, which lux turns into the Room where
the user clicked. Lux hands it to the task that serves the click, and the drainer is
another task, so it travels here beside the scene. It belongs to the newest click: a
newer scene keeps it, a newer click replaces it.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_lux.client.window_launch import WindowLaunch

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.ports import SceneWithLook

__all__ = ["SceneDelivery", "SceneMailbox"]

logger = logging.getLogger(__name__)


@final
@dataclass(frozen=True, slots=True)
class SceneDelivery:
    """One drained scene, and the menu click it answers, if any."""

    scene: SceneWithLook
    # PY-TS-14: ``None`` is a refresh, which no click asked for.
    launch: WindowLaunch | None

    @property
    def install(self) -> bool:
        """Return whether the scene must be installed rather than patched."""
        return self.launch is not None


@final
class SceneMailbox:
    """Hold only the newest submitted scene; the drainer awaits and takes it."""

    __slots__ = ("_latest", "_launch", "_ready")
    # PY-TS-14: ``None`` is the pre-first-submit state, not a missing value.
    _latest: SceneWithLook | None
    # PY-TS-14: ``None`` while no click waits. A launch lux put nothing in is falsy,
    # and its click still asks for an install, so only ``None`` means there is none.
    _launch: WindowLaunch | None
    _ready: asyncio.Event

    def __new__(cls) -> Self:
        """Create a scene mailbox."""
        self = super().__new__(cls)
        self._latest = None
        self._launch = None
        self._ready = asyncio.Event()
        return self

    def submit(self, scene: SceneWithLook) -> None:
        """Store ``scene`` as the newest scene and wake the drainer (non-blocking)."""
        self._latest = scene
        self._ready.set()

    def reinstall(self, scene: SceneWithLook) -> None:
        """Store ``scene``, demanding a full install -- the user's menu click.

        Call it from the task that serves the click: lux gives the launch to that one.
        """
        self._launch = WindowLaunch.current()
        self.submit(scene)

    def resend(self) -> None:
        """Wake the drainer for the scene already held; nothing before the first."""
        if self._latest is not None:
            self._ready.set()

    def withdraw(self) -> None:
        """Drop a pending install: the user closed the window after clicking."""
        self._launch = None

    @property
    def holds_install(self) -> bool:
        """Return whether the scene waiting here is to open the window."""
        return self._launch is not None

    async def filled(self) -> None:
        """Wait until there is a scene to take, and leave it here."""
        await self._ready.wait()

    async def get(self) -> SceneDelivery:
        """Await and return the newest submitted scene, coalescing intermediates.

        A wake with no scene is unreachable in the single-threaded event loop
        (both writers set ``_latest`` before the event). Should that invariant
        ever break, self-heal: log and re-await the next submit rather than
        raise, so the drainer never dies silently on a spurious wakeup.

        The intent is cleared when the delivery is *taken*, not when its push
        succeeds, so a click whose install then fails leaves nothing here to
        retry. What follows is for ``LuxScenePublisher``'s ``LiveWindow``: a refused
        opening leaves the window closed until the next click, and one lux did not
        answer is followed by refreshes, which open nothing that is not there.
        """
        while True:
            await self._ready.wait()
            self._ready.clear()
            scene = self._latest
            if scene is not None:
                delivery = SceneDelivery(scene, self._launch)
                self._launch = None
                return delivery
            logger.warning("scene mailbox woke with no scene; awaiting next submit")
