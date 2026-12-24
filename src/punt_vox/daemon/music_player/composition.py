"""``MusicPlayerSubsystem`` -- the composition seam wiring the player into voxd.

The daemon builds one of these from the ``ProgramService`` seam and its change
signal. It constructs both legs over one explicit app identity (:class:`VoxLuxClients`,
injected so tests drive fakes): the push leg -- :class:`LuxScenePublisher` and the
change-listening :class:`MusicPlayer` -- and the receive leg -- :class:`LuxSubscription`
with its :class:`LuxMenuRegistrar`. Its :meth:`run` runs both legs for the daemon's
lifetime as one cancellable task; the ``Music`` menu registration rides the receive
leg's ``on_connect`` hook, fired on every handshake, so a down luxd never blocks it.
No scene is pushed at start or on any handshake: the Music window opens only on the
user's menu click.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Self, final

from punt_lux.client.end_server import EndServer

from punt_vox.core.lux_common import HubOutageLog, hub_retry
from punt_vox.daemon.music_player.lux_clients import VoxLuxClients
from punt_vox.daemon.music_player.lux_menu import LuxMenuRegistrar
from punt_vox.daemon.music_player.lux_scene_publisher import LuxScenePublisher
from punt_vox.daemon.music_player.lux_subscription import LuxSubscription
from punt_vox.daemon.music_player.lux_trace import LuxTrace
from punt_vox.daemon.music_player.player import MusicPlayer

if TYPE_CHECKING:
    from punt_vox.daemon.music_player.command_ports import ProgramSeam
    from punt_vox.daemon.music_player.hub_ports import LuxClientFactory
    from punt_vox.daemon.programs.change_signal import ChangeSignal

__all__ = ["MusicPlayerSubsystem"]

logger = logging.getLogger(__name__)
_trace = LuxTrace(logger)

_RESTART_SECONDS = 5.0


@final
class MusicPlayerSubsystem:
    """Own the music player, its lux publisher, and the receive subscription."""

    __slots__ = ("_player", "_publisher", "_subscription")
    _publisher: LuxScenePublisher
    _player: MusicPlayer
    _subscription: LuxSubscription

    def __new__(
        cls,
        service: ProgramSeam,
        changes: ChangeSignal,
        # None means voxd's real app-identity clients; tests inject a fake factory.
        clients: LuxClientFactory | None = None,
    ) -> Self:
        """Create a music player subsystem."""
        self = super().__new__(cls)
        unbound = clients if clients is not None else VoxLuxClients()
        # The publisher's end handler serves the user's close of the Music frame:
        # the publisher holds the window's open state and the client that clears it.
        self._publisher = LuxScenePublisher(lambda: lux.client())
        lux = unbound.serving(EndServer(self._publisher.end))
        self._player = MusicPlayer(service, self._publisher)
        # One HubOutageLog spans both music_player call sites: the receive-leg
        # retry loop and the menu registrar's best-effort I/O share one
        # escalation window so a single luxd outage reports once, not twice.
        outage = HubOutageLog(logger)
        self._subscription = LuxSubscription(
            service,
            self._player,
            LuxMenuRegistrar(lux.client, outage=outage),
            lux.hub,
            outage=outage,
        )
        changes.subscribe(self._player)
        return self

    async def run(self) -> None:
        """Run both legs, restarting the whole cycle on a fatal fault.

        This is a guarded restart loop mirroring each leg's own pattern one level up.
        Each iteration runs the push and receive legs together under one
        :class:`asyncio.TaskGroup`. Every leg self-heals in its own guarded loop; but
        should either ever fail fatally, the TaskGroup cancels its sibling and raises,
        and this loop logs the traceback to the persistent daemon log and restarts
        both legs after a backoff.

        The ``Music`` menu registration is not done here: it rides the receive leg's
        ``on_connect`` hook, fired on every handshake, so every reconnect goes through
        one register-fresh path (Z model §6.11) rather than a separate startup step --
        and a down luxd defers it to the first live handshake instead of blocking the
        legs. No scene is pushed at start: the window opens on the menu click.

        The subsystem is fire-and-forget from ``daemon.py`` (no restart path), so it
        must never re-raise: re-raising would route the fault into a scene task whose
        error is swallowed on shutdown, leaving the whole music player silently dead.
        Restarting instead re-creates both legs -- a fresh subscription reconnects,
        and its ``on_connect`` re-registers the menu (register-fresh). Both legs
        are safely re-runnable: the publisher reconnects its REST client lazily
        and the subscription builds a fresh hub listener per connect, so neither
        re-runs a spent per-connection object.

        ``CancelledError`` propagates, never restarted: the cancel the
        daemon sends this task on shutdown must propagate out of the loop to tear
        both legs down together and end the subsystem cleanly. On Python 3.13 it is
        a ``BaseException`` the bare ``except Exception`` misses. A full lease
        interval without a fatal failure starts the next outage at the initial delay.
        """
        # Closed on every way out, the restart sleep included: the daemon stopping
        # frees the player's worker thread wherever the cancel lands.
        backoff = hub_retry.HubBackoff(_RESTART_SECONDS)
        try:
            while True:
                started = time.monotonic()
                try:
                    _trace.info("music player subsystem starting both lux legs")
                    async with asyncio.TaskGroup() as legs:
                        legs.create_task(self._publisher.run())
                        legs.create_task(self._subscription.run())
                except Exception:
                    delay = backoff.after_run(time.monotonic() - started)
                    logger.exception(
                        "[lux] a leg failed fatally; restarting both in %.1fs",
                        delay,
                    )
                    await asyncio.sleep(delay)
        finally:
            self._player.close()
