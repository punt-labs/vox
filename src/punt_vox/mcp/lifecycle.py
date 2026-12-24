"""Bracket the stdio MCP server with durable lifecycle records.

``vox mcp`` is launched by an MCP client that discards stderr, so a server that
dies on import or exits on EOF must say so in the private log file, not only in
a traceback nobody keeps. Logging is configured before the server module is
imported: an incompatible MCP SDK fails that import, and the failure is still
recorded. Each record names fixed metadata only -- the outcome and an exception
class or module name -- never exception text.
"""

from __future__ import annotations

import importlib
import logging
from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.core.logging_config import configure_client_logging

if TYPE_CHECKING:
    from punt_vox.setup.installer_registry import InstallerRegistry

__all__ = ["McpLifecycle"]

logger = logging.getLogger(__name__)


class _ServerEntry(Protocol):
    """The server module's ``run_server``."""

    def __call__(self, installers: InstallerRegistry, *, sessionless: bool) -> None:
        """Serve until the client closes the connection."""
        ...


@final
class McpLifecycle:
    """Run the MCP server between a durable start and a durable stop record."""

    __slots__ = ("_installers", "_sessionless")

    _installers: InstallerRegistry
    _sessionless: bool

    def __new__(cls, installers: InstallerRegistry, *, sessionless: bool) -> Self:
        """Create the lifecycle for a server handed *installers* at start-up.

        *sessionless* is for an app whose calls name no session.
        """
        self = super().__new__(cls)
        self._installers = installers
        self._sessionless = sessionless
        return self

    def run(self) -> None:
        """Import the server, run it, and record how it stopped."""
        configure_client_logging(role="mcp")
        run_server = McpLifecycle._server_entry()
        try:
            run_server(self._installers, sessionless=self._sessionless)
        except KeyboardInterrupt:
            logger.info("vox MCP server stopped: outcome=interrupted")
            raise
        except Exception as exc:
            logger.error(
                "vox MCP server stopped: outcome=failed reason=%s",
                type(exc).__name__,
            )
            raise
        logger.info("vox MCP server stopped: outcome=completed")

    @staticmethod
    def _server_entry() -> _ServerEntry:
        """Import the server module and return its entry; record a failed import."""
        try:
            server = importlib.import_module("punt_vox.mcp.server")
        except Exception as exc:
            # The import builds every tool, so a refused field (TypeError) or an
            # unresolvable annotation (NameError) fails here as well as a
            # missing or incompatible SDK (ImportError).
            logger.error(
                "vox MCP server failed to start: outcome=failed reason=%s",
                McpLifecycle._start_failure(exc),
            )
            raise
        run_server: _ServerEntry = server.run_server
        return run_server

    @staticmethod
    def _start_failure(exc: Exception) -> str:
        """Return the fixed metadata naming why the server import failed."""
        if isinstance(exc, ImportError):
            return f"import_error module={exc.name or 'unknown'}"
        return type(exc).__name__
