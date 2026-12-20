"""The lux receive-leg transport seams: the hub listener, the client factory.

:class:`HubListener` is the one persistent WebSocket the subscription holds --
subscribe to topics, then listen (with internal reconnect) until stopped; the
concrete ``LuxHubClient`` satisfies it structurally. :class:`LuxClientFactory`
builds voxd's ``LuxClient`` facade and hub listener from one identity so the
composition root injects one seam that both the scene publisher and the menu
registrar draw from.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from punt_lux.client import LuxClient
    from punt_lux.client.end_server import EndServer
    from punt_lux.client.hub_client import CallbackHandler, ConnectHandler, EventHandler

    from punt_vox.core.lux_common import MenuEntry

__all__ = [
    "HubListener",
    "LuxClientFactory",
    "MenuRegistrar",
]


@runtime_checkable
class HubListener(Protocol):
    """voxd's one live hub connection: subscribe, then listen with reconnect."""

    def subscribe(self, *topics: str) -> None:
        """Record the topics to (re)subscribe on every connect; call before listen."""
        ...

    async def listen(self) -> None:
        """Hold the connection open, dispatching frames, until :meth:`stop`."""
        ...

    def stop(self) -> None:
        """Ask the listen loop to finish after its current connection closes."""
        ...


@runtime_checkable
class MenuRegistrar(Protocol):
    """The guarded registration of one menu callback the subscription drives."""

    async def register(self, entry: MenuEntry) -> None:
        """Register the menu callback, swallowing a down or refusing luxd."""
        ...


@runtime_checkable
class LuxClientFactory(Protocol):
    """Build voxd's ``LuxClient`` facade and hub listener from one identity.

    Injected at the composition root so a test drives both legs with fakes; the
    concrete ``VoxLuxClients`` satisfies it. Bundling the facade and hub factories
    behind one object keeps the subsystem's constructor to a single client seam.
    """

    def serving(self, ends: EndServer) -> LuxClientFactory:
        """Return a factory whose clients serve owner-ended frames through ``ends``."""
        ...

    def client(self) -> LuxClient:
        """Build the ``LuxClient`` facade for scene push and menu registration."""
        ...

    def hub(
        self,
        on_event: EventHandler,
        on_callback: CallbackHandler,
        on_connect: ConnectHandler,
    ) -> HubListener:
        """Build the hub listener carrying the pub-sub receive stream.

        ``on_connect`` is fired after every handshake -- first connect and every
        internal reconnect -- so the receive leg re-registers its menu fresh, not
        only on an outer fault. No handshake installs the scene; only the user's
        menu click does.
        """
        ...
