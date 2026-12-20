"""Check entry-point role dispatch through vox's shared logging adapter."""

from __future__ import annotations

import importlib
import logging
import sys
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import typer
from _installers import INSTALLERS
from fastmcp.utilities.logging import configure_logging as configure_fastmcp_logging
from punt_observe import logging as shared_logging

from punt_vox.cli.io import OutputFlags
from punt_vox.core import logging_config
from punt_vox.core.output_formatter import OutputFormatter
from punt_vox.daemon import boot
from punt_vox.daemon.config import DaemonConfig
from punt_vox.mcp import lifecycle, server
from punt_vox.panel import applet
from punt_vox.plugins.claude_code import hooks


@pytest.fixture
def configured() -> Iterator[MagicMock]:
    """Observe shared setup without leaving root handlers behind."""
    root = logging.getLogger()
    handlers, level, fallback = root.handlers[:], root.level, logging.lastResort
    with patch.object(
        logging_config, "configure_logging", wraps=shared_logging.configure_logging
    ) as configure:
        yield configure
    for handler in root.handlers:
        handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)
    logging.lastResort = fallback


def test_cli_role(configured: MagicMock) -> None:
    OutputFlags(OutputFormatter()).apply(json_output=False, verbose=True, quiet=False)
    assert configured.call_args.args == ("vox", "cli")
    assert configured.call_args.kwargs["level"] == "DEBUG"


def test_hook_role(configured: MagicMock) -> None:
    context = typer.Context(typer.main.get_command(hooks.hook_app))
    context.invoked_subcommand = "stop"
    hooks._hook_callback(context)
    assert configured.call_args.args == ("vox", "hook")


def test_mcp_role(configured: MagicMock) -> None:
    with (
        patch("punt_vox.mcp.config_dir.ConfigDir.resolve", return_value=None),
        patch.object(server.mcp, "run"),
        patch.object(server, "_session"),
        patch.object(server, "_installers"),
    ):
        server.run_server(INSTALLERS)
    assert configured.call_args.args == ("vox", "mcp")


def test_panel_worker_role(configured: MagicMock) -> None:
    worker = MagicMock()
    worker.run = AsyncMock()
    with patch.object(applet.VoxPanelApplet, "unattended", return_value=worker):
        applet.main(session_pid=0)
    assert configured.call_args.args == ("vox", "worker")


def test_boot_daemon_role(configured: MagicMock) -> None:
    with (
        patch.object(boot, "ensure_user_dirs"),
        patch.object(DaemonConfig, "for_user"),
        patch.object(boot, "CrashLogger"),
    ):
        boot.DaemonBoot._prepare_logging_and_config()
    assert configured.call_args.args == ("vox", "daemon")


@pytest.fixture
def fastmcp_logger() -> Iterator[logging.Logger]:
    """Give fastmcp's logger the stderr handlers its import installs; restore it."""
    logger = logging.getLogger("fastmcp")
    handlers, propagate, level = logger.handlers[:], logger.propagate, logger.level
    configure_fastmcp_logging()
    yield logger
    logger.handlers[:] = handlers
    logger.propagate = propagate
    logger.setLevel(level)


def _routed_to_vox_log(
    logger: logging.Logger,
) -> tuple[list[logging.Handler], bool, int]:
    return logger.handlers, logger.propagate, logger.level


@pytest.mark.usefixtures("configured")
def test_the_mcp_server_routes_fastmcp_into_vox_log(
    fastmcp_logger: logging.Logger,
) -> None:
    with (
        patch("punt_vox.mcp.config_dir.ConfigDir.resolve", return_value=None),
        patch.object(server.mcp, "run"),
        patch.object(server, "_session"),
        patch.object(server, "_installers"),
    ):
        lifecycle.McpLifecycle(INSTALLERS).run()
    assert _routed_to_vox_log(fastmcp_logger) == ([], True, logging.NOTSET)


@pytest.mark.usefixtures("configured")
def test_voxd_boot_routes_fastmcp_into_vox_log(
    fastmcp_logger: logging.Logger,
) -> None:
    with (
        patch.object(boot, "ensure_user_dirs"),
        patch.object(DaemonConfig, "for_user"),
        patch.object(boot, "CrashLogger"),
    ):
        boot.DaemonBoot._prepare_logging_and_config()
    assert _routed_to_vox_log(fastmcp_logger) == ([], True, logging.NOTSET)


@pytest.fixture
def lifecycle_logging() -> Iterator[MagicMock]:
    """Keep caplog's root handler: the real setup would replace it."""
    with patch.object(lifecycle, "configure_client_logging") as configure:
        yield configure


def _lifecycle_records(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    return [
        (r.levelno, r.getMessage())
        for r in caplog.records
        if r.name == "punt_vox.mcp.lifecycle"
    ]


def test_mcp_lifecycle_records_a_clean_stop(
    lifecycle_logging: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        patch.object(server, "run_server") as run_server,
        caplog.at_level(logging.INFO),
    ):
        lifecycle.McpLifecycle(INSTALLERS).run()
    run_server.assert_called_once_with(INSTALLERS)
    lifecycle_logging.assert_called_once_with(role="mcp")
    assert _lifecycle_records(caplog) == [
        (logging.INFO, "vox MCP server stopped: outcome=completed")
    ]


@pytest.mark.usefixtures("lifecycle_logging")
def test_mcp_lifecycle_records_a_server_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    boom = RuntimeError("SYNTHETIC-PRIVATE-DETAIL")
    with (
        patch.object(server, "run_server", side_effect=boom),
        caplog.at_level(logging.INFO),
        pytest.raises(RuntimeError),
    ):
        lifecycle.McpLifecycle(INSTALLERS).run()
    assert _lifecycle_records(caplog) == [
        (logging.ERROR, "vox MCP server stopped: outcome=failed reason=RuntimeError")
    ]
    assert "SYNTHETIC-PRIVATE-DETAIL" not in caplog.text


@pytest.mark.usefixtures("lifecycle_logging")
def test_mcp_lifecycle_records_an_interrupt(caplog: pytest.LogCaptureFixture) -> None:
    with (
        patch.object(server, "run_server", side_effect=KeyboardInterrupt),
        caplog.at_level(logging.INFO),
        pytest.raises(KeyboardInterrupt),
    ):
        lifecycle.McpLifecycle(INSTALLERS).run()
    assert _lifecycle_records(caplog) == [
        (logging.INFO, "vox MCP server stopped: outcome=interrupted")
    ]


@pytest.mark.usefixtures("lifecycle_logging")
def test_mcp_lifecycle_records_an_incompatible_sdk(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # ``None`` in sys.modules makes the import raise, as mcp 2.x's removed
    # ``mcp.server.fastmcp`` does on a mis-resolved install.
    with (
        patch.dict(sys.modules, {"punt_vox.mcp.server": None}),
        caplog.at_level(logging.INFO),
        pytest.raises(ImportError),
    ):
        lifecycle.McpLifecycle(INSTALLERS).run()
    assert _lifecycle_records(caplog) == [
        (
            logging.ERROR,
            (
                "vox MCP server failed to start: outcome=failed "
                "reason=import_error module=punt_vox.mcp.server"
            ),
        )
    ]


@pytest.mark.usefixtures("lifecycle_logging")
def test_mcp_lifecycle_records_a_server_module_that_fails_to_build(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Building the tools at import can raise past ImportError: FlatTool refuses
    # an unrepresentable field with TypeError.
    boom = TypeError("SYNTHETIC-PRIVATE-DETAIL")
    with (
        patch.object(importlib, "import_module", side_effect=boom),
        caplog.at_level(logging.INFO),
        pytest.raises(TypeError),
    ):
        lifecycle.McpLifecycle(INSTALLERS).run()
    assert _lifecycle_records(caplog) == [
        (
            logging.ERROR,
            "vox MCP server failed to start: outcome=failed reason=TypeError",
        )
    ]
    assert "SYNTHETIC-PRIVATE-DETAIL" not in caplog.text
