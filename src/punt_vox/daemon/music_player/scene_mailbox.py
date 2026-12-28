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
very gesture that meant "put the whole scene back". So the intent is OR-ed in as
scenes arrive and cleared only when the drainer takes the delivery -- or when the
user closes the window behind a click still waiting. :meth:`SceneMailbox.withdraw`
drops only the install intent; the held scene stays, so the drain that follows is
a plain refresh, which puts nothing on the wire for a closed window.

A scene that lux was away for is delivered again: the drainer calls
:meth:`SceneMailbox.retry` after a lost push and :meth:`SceneMailbox.landed` after
one that lux answered. The delay between attempts doubles up to a cap, and
:meth:`SceneMailbox.reconnected` ends the wait at once.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.lux_common import hub_retry

if TYPE_CHECKING:
    from punt_lux.wire.operations import RenderRequest

__all__ = ["SceneDelivery", "SceneMailbox"]

logger = logging.getLogger(__name__)

# The wait before a lost scene is delivered again the first time.
_RETRY_SECONDS = 1.0


@final
@dataclass(frozen=True, slots=True)
class SceneDelivery:
    """One drained scene and whether it must be installed rather than patched."""

    request: RenderRequest
    install: bool


@final
class SceneMailbox:
    """Hold only the newest submitted scene; the drainer awaits and takes it."""

    __slots__ = ("_backoff", "_install", "_latest", "_ready", "_retry")
    # PY-TS-14: ``None`` is the pre-first-submit state, not a missing value.
    _latest: RenderRequest | None
    _install: bool
    _ready: asyncio.Event
    _backoff: hub_retry.HubBackoff
    # PY-TS-14: ``None`` while the last push landed, so nothing is waiting.
    _retry: asyncio.TimerHandle | None

    def __new__(cls) -> Self:
        """Create a scene mailbox."""
        self = super().__new__(cls)
        self._latest = None
        self._install = False
        self._ready = asyncio.Event()
        self._backoff = hub_retry.HubBackoff(_RETRY_SECONDS)
        self._retry = None
        return self

    @property
    def is_retrying(self) -> bool:
        """Return whether the last push was lost and has not landed since."""
        return self._retry is not None

    def submit(self, request: RenderRequest) -> None:
        """Store ``request`` as the newest scene and wake the drainer (non-blocking)."""
        self._store(request, install=False)

    def reinstall(self, request: RenderRequest) -> None:
        """Store ``request``, demanding a full install -- the user's menu click."""
        self._store(request, install=True)

    def resend(self) -> None:
        """Wake the drainer for the scene already held; nothing before the first."""
        if self._latest is not None:
            self._ready.set()

    def retry(self) -> None:
        """Deliver the held scene again after a delay, longer each time in a row."""
        if self._retry is not None:
            self._retry.cancel()
        loop = asyncio.get_running_loop()
        self._retry = loop.call_later(self._backoff.next_delay(), self.resend)

    def reconnected(self) -> None:
        """Deliver a lost scene now, because lux is back; otherwise do nothing."""
        if self._retry is not None:
            self.resend()

    def landed(self) -> None:
        """Record that lux answered the last push: nothing is left to retry."""
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None
            self._backoff.reset()

    def withdraw(self) -> None:
        """Drop a pending install: the user closed the window after clicking."""
        self._install = False

    async def get(self) -> SceneDelivery:
        """Await and return the newest submitted scene, coalescing intermediates.

        A wake with no scene is unreachable in the single-threaded event loop
        (both writers set ``_latest`` before the event). Should that invariant
        ever break, self-heal: log and re-await the next submit rather than
        raise, so the drainer never dies silently on a spurious wakeup.

        The intent is cleared when the delivery is *taken*, not when its push
        succeeds, so a click whose install then fails would leave nothing here to
        retry. That is deliberate: a failed install leaves the window closed in
        ``LuxScenePublisher``'s ``LiveScene``, and only the user's next click
        opens it -- nothing retries a window open behind the user's back.
        """
        while True:
            await self._ready.wait()
            self._ready.clear()
            request = self._latest
            if request is not None:
                delivery = SceneDelivery(request, self._install)
                self._install = False
                return delivery
            logger.warning("scene mailbox woke with no scene; awaiting next submit")

    def _store(self, request: RenderRequest, *, install: bool) -> None:
        """Replace the held scene, keeping any install intent already asked for."""
        self._latest = request
        self._install = self._install or install
        self._ready.set()
