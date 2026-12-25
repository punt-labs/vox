"""``VoxLuxClients`` -- voxd's one explicit lux identity and the clients it builds.

voxd is a lux *app*: it names itself explicitly (``kind=app``, ``name=voxd``, shown
as "Vox Player", a 30s menu lease) instead of deriving a ``cli`` identity from a
working directory. The same identity backs both legs -- the ``LuxClient`` facade
that renders scenes and registers the menu, and the hub listener that carries the
pub-sub receive stream -- so luxd resolves both to a single session, and a lease
renewed by any contact keeps the menu alive. Both legs also carry one
:class:`EndServer`: the facade's shows record each frame's generation on it, and
the listener serves the user's close of the owner-ended Music frame through it, so
an end for an older showing is told from one for the window on screen.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_lux.client import LuxClient
from punt_lux.kernel.hub_paths import HubPaths
from punt_lux.wire.model.client_identity import ClientIdentity

from punt_vox.daemon.music_player.lux_trace import LuxTrace

if TYPE_CHECKING:
    from punt_lux.client.end_server import EndServer
    from punt_lux.client.hub_client import (
        CallbackHandler,
        ConnectHandler,
        EventHandler,
        LuxHubClient,
    )

__all__ = ["VoxLuxClients"]

_APP_NAME = "voxd"
_FRIENDLY_NAME = "Vox Player"
_LEASE_TTL_SECONDS = 30.0

_trace = LuxTrace(logging.getLogger(__name__))


@final
class VoxLuxClients:
    """Build voxd's ``LuxClient`` facade and hub listener from one app identity."""

    __slots__ = ("_ends", "_identity")
    _identity: ClientIdentity
    # PY-TS-14: None until :meth:`serving` binds the end server; such clients can
    # register the menu but lux refuses them an owner-ended show.
    _ends: EndServer | None

    def __new__(cls) -> Self:
        """Create voxd's clients; they serve no frame ends until :meth:`serving`."""
        self = super().__new__(cls)
        self._identity = ClientIdentity(
            kind="app",
            name=_APP_NAME,
            friendly=_FRIENDLY_NAME,
            lease_ttl=_LEASE_TTL_SECONDS,
        )
        self._ends = None
        return self

    def serving(self, ends: EndServer) -> Self:
        """Return clients of this identity that serve frame ends through ``ends``."""
        served = super().__new__(type(self))
        served._identity = self._identity
        served._ends = ends
        return served

    def client(self) -> LuxClient:
        """Build the ``LuxClient`` facade for scene push and menu registration.

        Raises ``HubUnavailableError`` when luxd is down, so callers invoke it
        lazily (the publisher) or under a retry (the menu), never at import.
        """
        _trace.debug("connecting REST client at %s", self._endpoint())
        return LuxClient.for_identity(self._identity, ends=self._ends)

    def hub(
        self,
        on_event: EventHandler,
        on_callback: CallbackHandler,
        on_connect: ConnectHandler,
    ) -> LuxHubClient:
        """Build the hub listener that carries the pub-sub receive stream.

        ``on_connect`` is wired straight into the listener: it fires after every
        handshake -- first connect and every internal reconnect the ``listen`` loop
        rides out -- so the receive leg re-registers its menu fresh, without
        waiting for an outer fault. No handshake installs the scene; only the
        user's menu click does.

        Raises ``HubUnavailableError`` when luxd is down at construction; the
        subscription's run loop retries, so a late-starting luxd is picked up.
        """
        _trace.debug("connecting hub client at %s", self._endpoint())
        return LuxClient.for_identity(self._identity, ends=self._ends).listener(
            on_callback=on_callback,
            on_event=on_event,
            on_connect=on_connect,
        )

    def _endpoint(self) -> str:
        """Return this identity's resolved luxd endpoint for a log line.

        Reads luxd's shared port file each call so the connecting line names the
        actual port the client is about to reach under its own identity; a ``None``
        port renders in place and is exactly why the imminent connect will raise
        (luxd is down).
        """
        return f"{self._identity.name}@127.0.0.1 port {HubPaths().read_port()}"
