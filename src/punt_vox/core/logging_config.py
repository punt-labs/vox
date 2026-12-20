"""Own process logging policy over punt-observe's private shared sinks."""

from __future__ import annotations

import logging
import sys
from contextlib import suppress
from typing import TYPE_CHECKING, override

from punt_observe.logging import AtomicAppendLog, configure_logging

from punt_vox.core.config import ConfigStore
from punt_vox.core.hook_log_context import HookLogContext
from punt_vox.core.logging_role import ClientRoleFilter, Role as Role
from punt_vox.core.paths import log_dir

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_observe.logging.append_log import SinkHealth

_SUPPRESSED = (
    "boto3", "botocore", "urllib3", "s3transfer", "httpx", "httpx2",
    "websockets", "mcp", "mcp.server", "mcp.server.lowlevel", "asyncio", "httpcore",
)  # fmt: skip


# fastmcp installs stderr handlers of its own at import and stops its records
# reaching the root logger, so its tool failures and argument refusals would go
# to stderr, which an MCP stdio client discards and a service manager keeps apart
# from vox.log.
_FASTMCP = "fastmcp"
# The fastmcp logger whose DEBUG lines name each request's arguments.
_FASTMCP_OPERATIONS = "fastmcp.server.mixins.mcp_operations"


class _RequestArgumentsFilter(logging.Filter):
    """Drop fastmcp's DEBUG record that writes a request's arguments verbatim.

    ``Handler called: call_tool %s with %s`` carries every argument of every
    call, such as the text a caller asks vox to speak, so it would put caller
    text into vox.log at ``vox log debug``. fastmcp's other DEBUG records name
    the request only and pass.
    """

    __slots__ = ()

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        """Return False for a handler record that carries the request's arguments."""
        message = str(record.msg)
        return not ("Handler called:" in message and message.endswith(" with %s"))


_REQUEST_ARGUMENTS = _RequestArgumentsFilter()


def _no_setup() -> None:
    """Do nothing; most roles need no setup beyond the shared sinks."""


# A hook's records name its repo and session; no other role does.
_ROLE_SETUP: dict[str, Callable[[], None]] = {"hook": HookLogContext.install}


def configure_daemon_logging() -> None:
    """Configure the daemon's durable file without a service-manager copy."""
    configure_logging("vox", "daemon", level=_resolve_level(), quiet=_SUPPRESSED)
    _adopt_fastmcp_logger()
    root = logging.getLogger()
    stderr = logging.getHandlerByName("stderr")
    if stderr is not None:
        root.removeHandler(stderr)
        stderr.close()
    logging.lastResort = logging.NullHandler()


def configure_client_logging(*, role: Role, verbose: bool = False) -> None:
    """Configure a client with its role and effective file verbosity."""
    _ROLE_SETUP.get(role, _no_setup)()
    with suppress(OSError):
        configure_logging(
            "vox", role, level=_resolve_level(verbose=verbose), quiet=_SUPPRESSED
        )
        _adopt_fastmcp_logger()
        for handler in logging.getLogger().handlers:
            handler.addFilter(ClientRoleFilter(role))
        return
    with suppress(OSError):
        _file_handler().close()
    logging.getLogger().handlers[:] = [logging.NullHandler()]
    _warn_logging_unavailable()


def log_health() -> SinkHealth:
    """Return the shared diagnostic file's observable sink health."""
    return AtomicAppendLog(log_dir() / "vox.log").health()


def reapply_client_log_level() -> None:
    """Re-read the config for a long-lived client's durable handler."""
    apply_log_level(logging.getLevelNamesMapping()[_resolve_level()])


def apply_log_level(numeric: int) -> None:
    """Admit DEBUG records at root, leaving output policy to each handler."""
    logging.getLogger().setLevel(logging.DEBUG)
    _file_handler().setLevel(numeric)


def daemon_log_level() -> str | None:
    """Return the live file logging threshold, or None without a file handler."""
    handler = logging.getHandlerByName("file")
    return logging.getLevelName(handler.level).lower() if handler else None


def _adopt_fastmcp_logger() -> None:
    """Route fastmcp's records to the private file instead of its own stderr.

    fastmcp must already be imported: its import installs the handlers this
    removes. Both entry points import it before configuring (the MCP server at
    module import, voxd through its call lookup tools). Its import also pins its
    logger at INFO; NOTSET hands the level back to vox, so ``vox log debug``
    shows fastmcp's DEBUG records too, all but the one that carries a request's
    arguments. A logger's filters see only records created on that logger, so
    that filter sits on the logger that emits the record.
    """
    logger = logging.getLogger(_FASTMCP)
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    logger.propagate = True
    logger.setLevel(logging.NOTSET)
    logging.getLogger(_FASTMCP_OPERATIONS).addFilter(_REQUEST_ARGUMENTS)


def _file_handler() -> logging.Handler:
    """Return the named durable handler installed by shared configuration."""
    return logging.getHandlerByName("file") or logging.NullHandler()


def _warn_logging_unavailable() -> None:
    """Emit only fixed metadata when private logging setup fails."""
    with suppress(OSError, ValueError, AttributeError):
        sys.stderr.write("vox: private logging unavailable; continuing without file\n")


def _resolve_level(*, verbose: bool = False) -> str:
    """Resolve CLI verbosity over the durable config setting."""
    return "DEBUG" if verbose else ConfigStore.resolve_log_level().upper()
