"""A voxd stand-in that applies settings requests with the daemon's own writer."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import TYPE_CHECKING, final

from punt_vox.core.types.session_settings import SettingsReply, SettingsRequest
from punt_vox.daemon.session_settings.settings import SessionSettings

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from punt_vox.client.settings_delivery import SettingsDelivery
    from punt_vox.core.types.vibe_nudge import NudgeReply, NudgeRequest

__all__ = ["InProcessSettingsDaemon", "holding", "repo_root_at"]


@final
class InProcessSettingsDaemon:
    """Answer ``session_settings`` and ``vibe_nudge`` as voxd does, without a socket.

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


def repo_root_at(root: Path | None) -> Callable[[Path | None], Path | None]:
    """Return a stand-in for ``dirs.find_repo_root`` that always answers *root*."""

    def find(start: Path | None = None) -> Path | None:
        del start
        return root

    return find


def holding(
    held: list[SettingsRequest],
) -> Callable[[SettingsDelivery, SettingsRequest], None]:
    """Return a ``SettingsDelivery.keep`` stand-in that records what it is given."""

    def keep(delivery: SettingsDelivery, request: SettingsRequest) -> None:
        del delivery
        held.append(request)

    return keep
