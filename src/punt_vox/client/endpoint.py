"""Where voxd is: the host, port and token one connect is made with.

Explicit values win; otherwise the ``VOXD_*`` environment
(:class:`~punt_vox.client.env.DaemonEnv`); otherwise the run directory's
``serve.port`` / ``serve.token`` (:class:`RunFiles`), re-read on every
connect so a daemon restarted on a new port is found again.
"""

from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING, Self, final

from punt_vox.client.env import DaemonEnv
from punt_vox.client.port import PortText
from punt_vox.core.client_errors import VoxdConnectionError, VoxdNotPublishedError
from punt_vox.core.paths import run_dir as _user_run_dir

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["RunFiles", "VoxdEndpoint"]


@final
class RunFiles:
    """Read voxd's run files: ``serve.port`` and ``serve.token``."""

    __slots__ = ()

    @staticmethod
    def port() -> int | None:
        """Return the daemon port from ``serve.port``; ``None`` if absent.

        Raises:
            VoxdConnectionError: If the file is unreadable or does not hold
                a decimal port in 1-65535. This does not mean that voxd is absent.
        """
        port_file = _user_run_dir() / "serve.port"
        try:
            return PortText(RunFiles._read(port_file)).number
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise VoxdConnectionError(f"cannot read {port_file}: {exc}") from None
        except ValueError as exc:
            raise VoxdConnectionError(f"{port_file}: {exc}") from None

    @staticmethod
    def token() -> str | None:
        """Read the UTF-8 token, or return ``None`` for an OS read error."""
        token_file = _user_run_dir() / "serve.token"
        try:
            return RunFiles._read(token_file)
        except OSError:
            return None

    @staticmethod
    def _read(run_file: Path) -> str:
        """Read stripped UTF-8 without exposing malformed file contents."""
        try:
            return run_file.read_text(encoding="utf-8").strip()
        except UnicodeDecodeError:
            msg = f"cannot read {run_file}: invalid UTF-8"
            raise VoxdConnectionError(msg) from None


@final
class VoxdEndpoint:
    """The voxd a client connects to; resolves its URI afresh each time."""

    __slots__ = ("_host", "_port", "_token")

    _host: str
    _port: int | None  # None: from VOXD_PORT, else serve.port, on each connect
    _token: str | None  # None: from VOXD_TOKEN, else serve.token, on each connect

    def __new__(cls, host: str | None, port: int | None, token: str | None) -> Self:
        """Create a voxd endpoint."""
        self = super().__new__(cls)
        self._host = host if host is not None else DaemonEnv.read().host()
        self._port = port
        self._token = token
        return self

    def uri(self) -> str:
        """Return the WebSocket URI, carrying the token in its query string.

        Raises ``VoxdNotPublishedError`` -- a refusal: nothing listens -- only
        when no port is given or set, ``serve.port`` is absent, and no
        ``VOXD_HOST`` names another host. Any other missing port is a plain
        ``VoxdConnectionError`` naming why.
        """
        env = DaemonEnv.read()
        uri = f"ws://{self._authority(self._host)}:{self._resolve_port(env)}/ws"
        token = self._resolve_token(env)
        if token:
            uri += f"?token={token}"
        return uri

    def _resolve_port(self, env: DaemonEnv) -> int:
        """Return the explicit port, else ``VOXD_PORT``, else ``serve.port``."""
        if self._port is not None:
            return self._port
        port = self._env_port(env) or RunFiles.port()
        if port is None:
            raise self._unpublished(env, self._host)
        return port

    @staticmethod
    def _env_port(env: DaemonEnv) -> int | None:
        """Return ``VOXD_PORT``; ``None`` when unset. A malformed one raises."""
        try:
            return env.port()
        except ValueError as exc:
            raise VoxdConnectionError(str(exc)) from None

    @staticmethod
    def _unpublished(env: DaemonEnv, host: str) -> VoxdConnectionError:
        """Return the error for no port anywhere: a refusal only for this host.

        The local ``serve.port`` says nothing about a daemon ``VOXD_HOST``
        names, so its absence there is no evidence that nothing listens. The
        message names *host*, the destination ``uri()`` dials, never the
        current ``VOXD_HOST``: an explicit host, or one fixed at construction,
        is where the connect goes even when the environment now says otherwise.
        """
        if env.names_host():
            return VoxdConnectionError(
                f"no port for voxd at {host}: set VOXD_PORT (the local "
                "serve.port says nothing about another host)"
            )
        return VoxdNotPublishedError(
            "voxd is not running: no serve.port is published. "
            "Start it with: vox daemon start"
        )

    def _resolve_token(self, env: DaemonEnv) -> str | None:
        """Return the explicit token, else ``VOXD_TOKEN``, else ``serve.token``."""
        if self._token is not None:
            return self._token
        return env.token() or RunFiles.token()

    @staticmethod
    def _authority(host: str) -> str:
        """Return *host* as a URI authority: an IPv6 literal goes in brackets.

        Unbracketed, ``ws://::1:8421/...`` is no URI at all. A zone stays as
        written (``[fe80::1%lo]``): websockets hands the bracketed text to
        ``getaddrinfo`` undecoded, so a ``%25``-encoded zone would not resolve.
        """
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            return host
        return f"[{host}]" if literal.version == 6 else host
