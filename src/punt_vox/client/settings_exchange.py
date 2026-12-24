"""One notify or speak change sent to the daemon, answered in-band."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.client.sync import VoxClientSync
from punt_vox.core import dirs
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.session_settings import (
    InvalidSettingsRequestError,
    SettingsReply,
    SettingsRequest,
)

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["SettingsExchange", "SettingsSender"]


class SettingsSender(Protocol):
    """What the exchange asks of a voxd client: send one settings request."""

    def session_settings(self, request: SettingsRequest) -> SettingsReply:
        """Ask the daemon to write the one setting *request* names."""
        ...


@final
class SettingsExchange:
    """Send one setting to the daemon and answer with its reply, never raising.

    The daemon is the only writer of notify and speak. A request the client built
    wrongly, an unreachable daemon and a refusal from the files are all a reply
    carrying an ``error``, so every caller (the CLI, the MCP tools, the panel)
    has one failure shape to show. When a write lands the exchange calls its
    *on_written* callback, which lets a caller re-read what the daemon wrote.
    """

    __slots__ = ("_client_factory", "_on_written", "_root_provider")

    _client_factory: Callable[[], SettingsSender]
    _root_provider: Callable[[], Path]
    _on_written: Callable[[], object]

    def __new__(
        cls,
        client_factory: Callable[[], SettingsSender],
        root_provider: Callable[[], Path],
        on_written: Callable[[], object],
    ) -> Self:
        """Create an exchange over call-time client and root providers."""
        self = super().__new__(cls)
        self._client_factory = client_factory
        self._root_provider = root_provider
        self._on_written = on_written
        return self

    @classmethod
    def local(cls) -> Self:
        """Return the exchange of a command run in a shell: the cwd's repo."""
        return cls(VoxClientSync, cls.cwd_root, lambda: None)

    @classmethod
    def over(
        cls,
        client_factory: Callable[[], SettingsSender],
        on_written: Callable[[], object],
    ) -> Self:
        """Return the exchange of a long-lived process, for the cwd's repo."""
        return cls(client_factory, cls.cwd_root, on_written)

    @classmethod
    def for_repo(cls, client: SettingsSender, repo: str | None) -> Self:
        """Return the exchange of *client* for the repo rooted at *repo*.

        A *repo* of ``None`` is a process outside any repo: the cwd's root.
        """
        root = cls.cwd_root if repo is None else lambda: Path(repo)
        return cls(lambda: client, root, lambda: None)

    @staticmethod
    def cwd_root() -> Path:
        """Return the root of the repo the cwd is in; outside any, the cwd itself."""
        return dirs.find_repo_root() or Path.cwd()

    def send(self, setting: str, value: str) -> SettingsReply:
        """Ask the daemon to write *value* as the repo's *setting*.

        *setting* is ``notify`` or ``speak``. The reply says what was written,
        or why nothing was.
        """
        try:
            repo = str(self._root_provider())
            request = (
                SettingsRequest(repo=repo, notify=value)
                if setting == "notify"
                else SettingsRequest(repo=repo, speak=value)
            )
            reply = self._client_factory().session_settings(request)
        except (
            InvalidSettingsRequestError,
            VoxdConnectionError,
            VoxdProtocolError,
        ) as exc:
            return SettingsReply(error=str(exc))
        if reply.error is None:
            self._on_written()
        return reply
