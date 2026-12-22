"""Daemon configuration: paths, keys, auth tokens (logging is elsewhere).

Writing and removing ``serve.port`` belongs to :mod:`punt_vox.daemon.port_file`.
"""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Self, final

from punt_vox.core.keys import PROVIDER_KEY_NAMES, parse_keys_env
from punt_vox.core.paths import (
    config_dir as _user_config_dir,
    installed_version,
    log_dir as _user_log_dir,
    run_dir as _user_run_dir,
)

__all__ = ["BindAddress", "DaemonConfig"]

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Per-user state paths
#
# Thin wrappers over ``punt_vox.core.paths`` so tests can monkey-patch them
# without reaching across modules.  The source of truth is
# ``punt_vox.core.paths``; every path resolves to a subdirectory of
# ``~/.punt-labs/vox/`` -- same on macOS and Linux.
# ---------------------------------------------------------------------------


def _config_dir() -> Path:
    """Return directory holding ``keys.env``.

    Pure path resolution -- no ``mkdir``, no ``chmod``.  ``main()``
    calls :func:`punt_vox.core.paths.ensure_user_dirs` at startup, which
    creates every per-user subdirectory with mode 0700 (and tightens
    dirs that were created under a looser umask).
    """
    return _user_config_dir()


def _log_dir() -> Path:
    """Return directory holding ``vox.log`` and rotated logs.

    Pure path resolution -- see :func:`_config_dir`.
    """
    return _user_log_dir()


def _run_dir() -> Path:
    """Return directory holding ``serve.port`` and ``serve.token``.

    Pure path resolution -- see :func:`_config_dir`.
    """
    return _user_run_dir()


# ---------------------------------------------------------------------------
# Uvicorn access-log privacy (logging is owned by ``logging_config``)
# ---------------------------------------------------------------------------

_STARTUP_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "XDG_RUNTIME_DIR",
    "PULSE_SERVER",
    "DBUS_SESSION_BUS_ADDRESS",
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "HOME",
    "USER",
    "LANG",
)

_KEYS_UNREADABLE = "Could not read %s: %s -- daemon will use system TTS only"
_ACCESS_FORMAT = '%s - "%s %s HTTP/%s" %d'
_ROUTE_LABELS = {"/health": "/health", "/ws": "/ws"}


@final
@dataclass(frozen=True, slots=True)
class BindAddress:
    """Where voxd's listening socket binds: *host* and *port*.

    Port 0 asks the kernel for a free one; the daemon publishes the port it got.
    """

    host: str
    port: int

    def label(self) -> str:
        """Return ``host:port`` for a log line."""
        return f"{self.host}:{self.port}"


class _AccessLogFilter(logging.Filter):
    """Replace request targets with fixed labels before any handler sees them."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Retain method and status, but never a caller's path or query."""
        args = record.args
        if record.msg == _ACCESS_FORMAT and isinstance(args, tuple) and len(args) == 5:
            client, method, target, version, status = args
            path = str(target).partition("?")[0]
            record.args = (
                client,
                method,
                _ROUTE_LABELS.get(path, "<unmatched>"),
                version,
                status,
            )
        else:
            record.msg = "HTTP access: outcome=unclassified"
            record.args = ()
        return True


# ---------------------------------------------------------------------------
# DaemonConfig -- groups path dirs, key loading, logging, and auth
# ---------------------------------------------------------------------------


class DaemonConfig:
    """Encapsulate daemon filesystem paths, key loading, logging, and auth."""

    __slots__ = ("_auth_token", "_config_dir", "_log_dir", "_run_dir")

    _run_dir: Path
    _config_dir: Path
    _log_dir: Path
    _auth_token: str | None

    def __new__(cls, run_dir: Path, config_dir: Path, log_dir: Path) -> Self:
        """Create a daemon config."""
        self = super().__new__(cls)
        self._run_dir = run_dir
        self._config_dir = config_dir
        self._log_dir = log_dir
        self._auth_token = None
        return self

    @staticmethod
    def install_access_log_filter() -> None:
        """Install the daemon's privacy-safe INFO access records."""
        uvicorn_access = logging.getLogger("uvicorn.access")
        uvicorn_access.setLevel(logging.INFO)
        uvicorn_access.addFilter(_AccessLogFilter())

    @staticmethod
    def user_log_dir() -> Path:
        """Return this user's log directory without building a config.

        The boot sequence needs somewhere to point its emergency crash sink
        before it is safe to do anything else, so this resolves the one path it
        needs and nothing more -- building a whole config first would put three
        resolutions ahead of the sink that exists to catch them.
        """
        return _log_dir()

    @classmethod
    def for_user(cls) -> Self:
        """Return the config rooted at this user's own vox directories.

        The three resolvers are module-private, so every caller that wanted a
        user-rooted config had to reach into them and name the same triple.
        Asking the class instead keeps that knowledge in the one place that
        owns the paths -- callers name the intent, not the layout.
        """
        return cls(run_dir=_run_dir(), config_dir=_config_dir(), log_dir=_log_dir())

    # -- read-only properties ------------------------------------------------

    @property
    def run_dir(self) -> Path:
        """Return the run directory path."""
        return self._run_dir

    @property
    def config_dir(self) -> Path:
        """Return the config directory path."""
        return self._config_dir

    @property
    def log_dir(self) -> Path:
        """Return the log directory path."""
        return self._log_dir

    @property
    def auth_token(self) -> str | None:
        """Return the auth token, or None if not yet loaded."""
        return self._auth_token

    # -- instance methods (use self._*_dir) ----------------------------------

    def load_keys(self) -> frozenset[str]:
        """Load keys.env from config dir into os.environ.

        Return the names of variables that were loaded. A variable already in
        the environment wins over the file. An unreadable or non-UTF-8 file
        loads nothing and logs its path and the reason, never the decode
        error's own text, which quotes the file's bytes (possibly part of a key).
        """
        keys_file = self._config_dir / "keys.env"
        if not keys_file.exists():
            return frozenset()
        try:
            text = keys_file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            logger.warning(_KEYS_UNREADABLE, keys_file, "not valid UTF-8")
            return frozenset()
        except OSError as exc:
            reason = exc.strerror or type(exc).__name__  # errno-less: no strerror
            logger.warning(_KEYS_UNREADABLE, keys_file, reason)
            return frozenset()
        stored = parse_keys_env(text)
        loaded = {
            key
            for key in PROVIDER_KEY_NAMES & stored.keys()
            if stored[key] and key not in os.environ
        }
        os.environ.update({key: stored[key] for key in loaded})
        return frozenset(loaded)

    def read_or_create_token(self) -> str:
        """Read auth token from run dir, or generate a new one.

        Stores the result in ``self._auth_token`` for later access.

        Raises:
            SystemExit: If an existing token is unreadable or empty.
        """
        token_file = self._run_dir / "serve.token"
        if token_file.exists():
            try:
                token = token_file.read_text().strip()
            except (PermissionError, OSError) as exc:
                msg = (
                    f"Cannot read auth token from {token_file}: {exc}. "
                    "Fix file permissions or remove the file."
                )
                raise SystemExit(msg) from exc
            if not token:
                msg = f"Auth token file {token_file} is empty. Remove it to regenerate."
                raise SystemExit(msg)
            token_file.chmod(0o600)
            logger.info("Loaded auth token from %s", token_file)
            self._auth_token = token
            return token

        token = secrets.token_urlsafe(32)
        # The parent run dir is guaranteed to exist at mode 0700 by
        # ``ensure_user_dirs`` at the top of ``main()``.
        fd = os.open(str(token_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, token.encode())
        finally:
            os.close(fd)
        logger.info("Generated auth token at %s", token_file)
        self._auth_token = token
        return token

    @staticmethod
    def log_environment() -> None:
        """Log startup metadata and environment presence without identity values."""
        logger.info("voxd starting (pid %d, v%s)", os.getpid(), installed_version())
        env = {k: k in os.environ for k in _STARTUP_ENV_KEYS}
        logger.debug(
            "voxd environment: pid=%d env_present=%s",
            os.getpid(),
            env,
        )

    # -- class methods (no instance needed) ----------------------------------

    @classmethod
    def read_port_file(cls, run_dir: Path) -> int | None:
        """Read the daemon port from the port file.  Return None if missing."""
        port_file = run_dir / "serve.port"
        try:
            return int(port_file.read_text().strip())
        except (FileNotFoundError, ValueError, OSError):
            return None
