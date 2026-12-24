"""One notify, speak or vibe change sent to the daemon, answered in-band."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.client.settings_delivery import SettingsDelivery
from punt_vox.client.sync import VoxClientSync
from punt_vox.core import dirs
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
    """

    __slots__ = ("_delivery", "_root_provider")

    _root_provider: Callable[[], Path]
    _delivery: SettingsDelivery

    def __new__(
        cls, root_provider: Callable[[], Path], delivery: SettingsDelivery
    ) -> Self:
        """Create an exchange for the repo *root_provider* names, sent by *delivery*."""
        self = super().__new__(cls)
        self._root_provider = root_provider
        self._delivery = delivery
        return self

    @classmethod
    def local(cls) -> Self:
        """Return the exchange of a command run in a shell: the cwd's repo."""
        return cls(
            cls.cwd_root, SettingsDelivery(VoxClientSync, lambda: None, patient=False)
        )

    @classmethod
    def over(
        cls,
        client_factory: Callable[[], SettingsSender],
        on_written: Callable[[], object],
    ) -> Self:
        """Return the exchange of a long-lived process, for the cwd's repo."""
        return cls(
            cls.cwd_root, SettingsDelivery(client_factory, on_written, patient=True)
        )

    @classmethod
    def for_repo(cls, client: SettingsSender, repo: str | None) -> Self:
        """Return the exchange of *client* for the repo rooted at *repo*.

        A *repo* of ``None`` is a process outside any repo: the cwd's root.
        """
        root = cls.cwd_root if repo is None else lambda: Path(repo)
        return cls(root, SettingsDelivery(lambda: client, lambda: None, patient=True))

    @staticmethod
    def cwd_root() -> Path:
        """Return the root of the repo the cwd is in; outside any, the cwd itself."""
        return dirs.find_repo_root() or Path.cwd()

    def send(self, setting: str, value: str) -> SettingsReply:
        """Ask the daemon to write *value* as the repo's *setting*.

        *setting* is ``notify`` or ``speak``. The reply says what was written,
        why nothing was, or that the change is held until voxd is back.
        """
        return self._delivery.deliver_built(
            lambda: SettingsRequest(
                repo=str(self._root_provider()),
                notify=value if setting == "notify" else None,
                speak=value if setting == "speak" else None,
            )
        )

    def send_vibe(self, change: VibeChange) -> SettingsReply:
        """Ask the daemon to apply *change* to the repo's vibe, as :meth:`send` does."""
        return self._delivery.deliver_built(
            lambda: SettingsRequest(repo=str(self._root_provider()), vibe=change)
        )
