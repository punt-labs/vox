"""A voxd stand-in that applies settings requests with the daemon's own writer."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, final

from punt_vox.client.settings_delivery import SettingsDelivery
from punt_vox.client.settings_exchange import SettingsExchange
from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
from punt_vox.daemon.session_settings.settings import SessionSettings

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from punt_vox.client.settings_exchange import SettingsSender
    from punt_vox.core.types.session_view import SessionView, ViewRequest
    from punt_vox.core.types.vibe_nudge import NudgeReply, NudgeRequest

__all__ = ["InProcessSettingsDaemon", "exchange_at", "holding"]


@final
class InProcessSettingsDaemon:
    """Answer the settings operations as voxd does, without a socket.

    The daemon is the only writer of notify, speak and the vibe, so a test that drives
    ``mic:notify`` or ``mic:speak`` and then reads the settings files needs the
    real writer behind the client. This is it, in this process. The real daemon
    logs to its own file, so the writer's log lines are kept off the caller's
    output here.
    """

    __slots__ = ()

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        """Apply *request* to the settings files and say what landed."""
        with _quiet():
            return SessionSettings().apply(request)

    def session_view(self, request: ViewRequest) -> SessionView:
        """Read the settings in force from the files, as the daemon does."""
        with _quiet():
            return SessionSettings().view(request)

    def vibe_nudge(self, request: NudgeRequest) -> NudgeReply:
        """Count the prompt in the settings files and say where the count stands."""
        with _quiet():
            return SessionSettings().nudge(request)


@contextmanager
def _quiet() -> Generator[None]:
    """Keep the daemon's log lines off the caller's output."""
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)


def exchange_at(client: SettingsSender, start: str) -> SettingsExchange:
    """Return the exchange of a long-lived process working in *start*."""
    delivery = SettingsDelivery(lambda: client, lambda: None, patient=True)
    return SettingsExchange(lambda: Path(start), delivery)


def holding(
    held: list[SettingsRequest],
) -> Callable[[SettingsDelivery, SettingsRequest], None]:
    """Return a ``SettingsDelivery.keep`` stand-in that records what it is given."""

    def keep(delivery: SettingsDelivery, request: SettingsRequest) -> None:
        del delivery
        held.append(request)

    return keep
