"""``LiveWindow`` -- one Lux window: what is sent to it, and what follows a failure.

Only the user decides whether the window is on screen. :meth:`LiveWindow.install` is
the user's menu click, the one way the window opens, and :meth:`LiveWindow.close` is
the user's close. A :meth:`LiveWindow.refresh` or a :meth:`LiveWindow.reassert`
reaches an open window only, and creates none that luxd no longer has: a whole scene
nobody asked for goes out as a :class:`RefreshWhole`.

Pushes may come from any number of tasks. One lock is held from the plan of a push to
its answer, because a second push planned in between would be compared with a scene
luxd may never get, and every later one with the wrong scene. The lock is free while
a retry waits.

What a failed push leads to depends on what luxd said:

* luxd does not have the scene, as after a lux restart: the window is closed, and
  nothing is sent until the user opens it again.
* luxd refused the scene for another reason: the window is still on screen. It stays
  open, and the scene goes out again, whole. When it was the user's click on a closed
  window, luxd opened none, and the window stays closed until the next click. A second
  click that arrives while the first opens the window is refused like this: the window
  stays where it opened. What goes out again is a refresh, never the click.
* luxd did not answer, or the push was cancelled: luxd may have done what it was asked.
  The scene goes out again, whole, since a comparison with a scene luxd may not have
  would leave parts of the wrong one standing. A window whose opening went unanswered
  counts as open. If it is not there, the check that goes ahead of every whole scene
  finds that out and closes it.

"Goes out again" means that the owner is asked, after a delay that doubles up to a
cap, or at once on :meth:`LiveWindow.hurry`, to send the scene of that moment. The
retries end when a push succeeds or the window is closed.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.lux_common.live_scene import LiveScene
from punt_vox.core.lux_common.retry_timer import RetryTimer
from punt_vox.core.lux_common.scene_push import (
    WINDOW_GONE,
    InstallScene,
    NoPush,
    RefreshWhole,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.client import LuxClient
    from punt_lux.wire.operations import Ok, OpError, RenderRequest

    from punt_vox.core.lux_common.scene_push import ScenePush

__all__ = ["AnsweredPush", "LiveWindow"]


@final
@dataclass(frozen=True, slots=True)
class AnsweredPush:
    """One push luxd answered, or that needed no answer."""

    push: ScenePush
    # PY-TS-14: ``None`` is success; a refusal is luxd's own account of why not.
    refusal: OpError | None
    # Whether the user has the window open after this push, as far as is known.
    is_open: bool
    # Whether luxd had taken the scene before this one, or none was sent.
    was_sure: bool

    @property
    def is_click(self) -> bool:
        """Return whether this was the user's menu click, and not a refresh."""
        return isinstance(self.push, InstallScene)

    @property
    def refused_click(self) -> str:
        """Return why luxd refused a menu click, and what that means for the window."""
        if not self.is_open:
            window = "the window did not open"
        elif self.was_sure:
            window = "the window was already open"
        else:
            window = "asking Lux whether the window is open"
        return f"a menu click was refused ({self.refused_because}); {window}"

    @property
    def click_level(self) -> int:
        """Return the level at which to log a menu click that luxd refused.

        Over an open window it is no fault: the user clicked twice, and the window
        stays where the first click opened it.
        """
        if self.is_open:
            return logging.INFO
        return logging.WARNING if self.found_no_window else logging.ERROR

    @property
    def found_no_window(self) -> bool:
        """Return whether luxd refused because it no longer has the window."""
        return self.refusal is not None and self.refusal.code == WINDOW_GONE

    @property
    def was_sent(self) -> bool:
        """Return whether luxd answered, rather than there being nothing to send."""
        return not isinstance(self.push, NoPush)

    @property
    def refused_because(self) -> str:
        """Return luxd's code and reason for a refusal; empty when there was none."""
        if self.refusal is None:
            return ""
        return f"{self.refusal.code}: {self.refusal.reason}"


@final
class LiveWindow:
    """Send one window its scenes, in turn, until luxd has the newest one."""

    __slots__ = ("_live", "_lock", "_probe", "_retry", "_unsure")
    _live: LiveScene
    _lock: asyncio.Lock
    _probe: str
    _retry: RetryTimer
    # Whether the next scene must go out whole: luxd refused the last one, or what
    # luxd shows is unknown.
    _unsure: bool

    def __new__(cls, probe: str, resend: Callable[[], None], initial: float) -> Self:
        """Create a window that is closed until the user opens it.

        Args:
            probe: The id of a text element that is in every scene of the window.
            resend: Sends the window's current scene again, without blocking.
            initial: The seconds before the first retry after a failure.
        """
        self = super().__new__(cls)
        self._live = LiveScene()
        self._lock = asyncio.Lock()
        self._probe = probe
        self._retry = RetryTimer(resend, initial)
        self._unsure = False
        return self

    @property
    def is_open(self) -> bool:
        """Return whether the user has the window open."""
        return self._live.is_open

    @property
    def is_busy(self) -> bool:
        """Return whether a push or a removal is on its way to luxd."""
        return self._lock.locked()

    @property
    def is_current(self) -> bool:
        """Return whether the window is open and took the last scene sent to it."""
        return self.is_open and not (self._unsure or self._retry.is_failing)

    async def install(self, client: LuxClient, request: RenderRequest) -> AnsweredPush:
        """Open the window with the whole of ``request`` -- the user's menu click."""
        async with self._lock:
            return await self._complete(client, self._live.install(request))

    async def refresh(self, client: LuxClient, request: RenderRequest) -> AnsweredPush:
        """Bring an open window to ``request`` by the cheapest correct push."""
        async with self._lock:
            planned = self._live.reassert if self._unsure else self._live.plan
            return await self._complete(client, self._unasked(planned(request)))

    async def reassert(self, client: LuxClient, request: RenderRequest) -> AnsweredPush:
        """Write every field of ``request`` to an open window again."""
        async with self._lock:
            push = self._unasked(self._live.reassert(request))
            return await self._complete(client, push)

    async def lost(self, *, whole: bool = False) -> None:
        """Arrange to send again what never became a push, or what one may have lost.

        Args:
            whole: Whether the window may show what no scene of ours said, so that
                the next scene has to write every field.
        """
        async with self._lock:
            self._unsure = self._unsure or whole
            self._send_again()

    async def close(
        self, connect: Callable[[], LuxClient], frame_id: str
    ) -> Ok | OpError:
        """Record the window closed by the user, and remove its content.

        The window counts as closed at once, so a push waiting for its turn and a
        retry waiting for its time send nothing. The removal follows a push already
        on its way to luxd, which could otherwise land after it. A menu click waiting
        ahead of the removal opens the window again, so the close is recorded once
        more there.

        Idempotent: an end owed from while the owner was away finds the content
        already gone. An absent luxd propagates, so the hub keeps the end owed.
        """
        self._closed()
        async with self._lock:
            self._closed()
            return await connect().frame.remove(frame_id)

    def hurry(self) -> None:
        """Send a scene luxd was away for now, rather than after its delay."""
        self._retry.hurry()

    def _unasked(self, push: ScenePush) -> ScenePush:
        """Return ``push`` so that it creates no window luxd does not have."""
        if isinstance(push, InstallScene):
            return RefreshWhole(push, self._probe)
        return push

    async def _complete(self, client: LuxClient, push: ScenePush) -> AnsweredPush:
        """Complete ``push``, and do what its outcome asks for.

        An exception propagates, a cancellation included: what it means is the
        caller's to decide. Whether the push landed is unknown then.
        """
        was_sure = not self._unsure
        self._unsure = True
        try:
            refusal = await push.apply(client)
        except (Exception, asyncio.CancelledError):
            self._send_again()
            raise
        if refusal is None:
            self._unsure = False
            self._retry.succeeded()
        elif refusal.code == WINDOW_GONE:
            self._unsure = False
            self._closed()
        else:
            self._live.retract()
            self._send_again()
        return AnsweredPush(push, refusal, self.is_open, was_sure)

    def _closed(self) -> None:
        """Record the window closed, with nothing left to send to it."""
        self._live.close()
        self._retry.succeeded()

    def _send_again(self) -> None:
        """Arrange for the scene to go out again, if there is a window for it."""
        if self._live.is_open:
            self._retry.failed()
        else:
            self._retry.succeeded()
