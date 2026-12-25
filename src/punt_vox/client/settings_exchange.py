"""One notify, speak or vibe change sent to the daemon, answered in-band."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.client.settings_delivery import SettingsDelivery
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.types.session_settings import SettingsRequest

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.types.session_settings import SettingsReply
    from punt_vox.core.vibe import VibeChange

__all__ = ["SettingsExchange", "SettingsSender"]


class SettingsSender(Protocol):
    """What the exchange asks of a voxd client: send one settings request."""

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        """Ask the daemon to write the one setting *request* names."""
        ...


@final
class SettingsExchange:
    """Send one setting to the daemon and answer with its reply, never raising.

    The daemon is the only writer of these settings. A request built wrongly,
    an unreachable daemon and a refusal from the files are all a reply carrying
    an ``error``, so every caller (the CLI, the MCP tools, the panel) has one
    failure shape to show. A long-lived process instead holds a change made
    while voxd is down and keeps sending it until it lands, because the choice
    is still the user's; a shell command has no later to retry in.

    A request carries the directory the caller works in, not its repo's root:
    a directory with settings of its own is read before the root's, so the
    daemon has to look from where the caller does.
    """

    __slots__ = ("_delivery", "_start_provider")

    _start_provider: Callable[[], Path]
    _delivery: SettingsDelivery

    def __new__(
        cls, start_provider: Callable[[], Path], delivery: SettingsDelivery
    ) -> Self:
        """Create an exchange for the directory *start_provider* names."""
        self = super().__new__(cls)
        self._start_provider = start_provider
        self._delivery = delivery
        return self

    @classmethod
    def local(cls) -> Self:
        """Return the exchange of a command run in a shell, for its cwd."""
        return cls(Path.cwd, SettingsDelivery(VoxClientSync, patient=False))

    @classmethod
    def over(
        cls,
        client_factory: Callable[[], SettingsSender],
        start_provider: Callable[[], Path] = Path.cwd,
    ) -> Self:
        """Return the exchange of a long-lived process.

        A process that serves sessions names where each works through
        *start_provider*; the default is the process's own cwd.
        """
        return cls(start_provider, SettingsDelivery(client_factory, patient=True))

    def send(self, setting: str, value: str) -> SettingsReply:
        """Ask the daemon to write *value* as the repo's *setting*.

        *setting* is ``notify`` or ``speak``. The reply says what was written,
        why nothing was, or that the change is held until voxd is back.
        """
        return self._delivery.deliver_built(
            lambda: SettingsRequest(
                repo=str(self._start_provider()),
                notify=value if setting == "notify" else None,
                speak=value if setting == "speak" else None,
            )
        )

    def send_vibe(
        self,
        change: VibeChange,
        session: str | None = None,  # None: a plain shell, so the repo's vibe.
    ) -> SettingsReply:
        """Ask the daemon to apply *change* to the vibe of *session*, or the repo's.

        Answers as :meth:`send` does.
        """
        return self._delivery.deliver_built(
            lambda: SettingsRequest(
                repo=str(self._start_provider()), vibe=change, session=session
            )
        )
