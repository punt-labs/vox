"""The ``vox`` commands that set up, check and serve vox on this machine.

``doctor``, the cache commands and ``mcp`` import their implementations when
they run, so ``vox --help`` and every other command start without loading the
health checks, the service installer or the MCP server.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING, Annotated, Final, Self, final

import typer

from punt_vox.cli.output_command import OutputCommand
from punt_vox.client.sync import VoxClientSync

if TYPE_CHECKING:
    from punt_vox.cli.cli_output import CliOutput
    from punt_vox.setup.installer_registry import InstallerRegistry

__all__ = ["SystemCli"]

_PLUGIN_ID: Final = "vox@punt-labs"


@final
class SystemCli:
    """Install, uninstall, check and serve vox, and manage the daemon's cache."""

    __slots__ = ("_installers", "_output")
    _output: CliOutput
    _installers: InstallerRegistry

    def __new__(cls, output: CliOutput, installers: InstallerRegistry) -> Self:
        """Report through *output*; look AI tools' installers up in *installers*."""
        self = super().__new__(cls)
        self._output = output
        self._installers = installers
        return self

    def register(self, app: typer.Typer) -> None:
        """Attach ``doctor``, ``install``, ``uninstall`` and ``mcp`` to *app*."""
        settings = OutputCommand.context(self._output.flags)
        app.command("doctor", cls=OutputCommand, context_settings=settings)(self.doctor)
        app.command("install")(self.install)
        app.command("uninstall")(self.uninstall)
        app.command("mcp")(self.mcp)

    def register_cache(self, app: typer.Typer) -> None:
        """Attach the ``cache`` group to *app*."""
        settings = OutputCommand.context(self._output.flags)
        cache = typer.Typer(help="Manage the MP3 quip cache.", no_args_is_help=True)
        cache.command("status", cls=OutputCommand, context_settings=settings)(
            self.cache_status
        )
        cache.command("clear", cls=OutputCommand, context_settings=settings)(
            self.cache_clear
        )
        app.add_typer(cache, name="cache")

    def doctor(self) -> None:
        """Check system health for vox.

        Raises:
            typer.Exit: If any diagnostic check fails.
        """
        from punt_vox.setup.doctor import DoctorCheck

        check = DoctorCheck(self._installers, client=VoxClientSync())
        payload, text = check.run_all().format()
        self._output.formatter.emit(payload, text)
        if payload.get("failed", 0):
            raise typer.Exit(code=1)

    def install(self) -> None:
        """Install the Claude Code plugin and daemon service."""
        typer.echo("[1/2] Installing Claude Code plugin...")
        self._claude_plugin("install")
        typer.echo("  \u2713 plugin installed")
        typer.echo("[2/2] Registering vox daemon...")
        self._register_daemon()
        typer.echo()
        self._output.formatter.emit(
            {"installed": True}, "Installed. Restart Claude Code to activate."
        )

    def uninstall(self) -> None:
        """Uninstall the Claude Code plugin."""
        self._claude_plugin("uninstall")
        self._output.formatter.emit({"uninstalled": True}, "Uninstalled.")

    def mcp(
        self,
        *,
        sessionless: Annotated[
            bool,
            typer.Option(
                "--sessionless",
                help="Serve an app whose calls name no session, as Claude Desktop's.",
            ),
        ] = False,
    ) -> None:
        """Run the MCP server with stdio transport."""
        from punt_vox.mcp.lifecycle import McpLifecycle

        McpLifecycle(self._installers, sessionless=sessionless).run()

    def cache_status(self) -> None:
        """Show the daemon cache's entry count, size, and path (honors VOXD_HOST).

        Raises:
            typer.Exit: If the daemon cannot report cache status.
        """
        from punt_vox.cli.cache import CacheCli

        CacheCli(self._output.formatter).status(VoxClientSync())

    def cache_clear(self) -> None:
        """Delete all cached MP3 files on the daemon host.

        Raises:
            typer.Exit: If the daemon cannot clear the cache.
        """
        from punt_vox.cli.cache import CacheCli

        CacheCli(self._output.formatter).clear(VoxClientSync())

    @staticmethod
    def _register_daemon() -> None:
        """Register voxd as a system service, best-effort.

        Registration is optional: CI hosts and containers cannot run it, so a
        failure is said and skipped. SystemExit: the platform is unsupported.
        OSError/CalledProcessError: a subprocess or filesystem step failed.
        LaunchctlError: macOS bring-up failed on a host with no GUI session.
        ServiceHealthError: voxd registered but never answered its health check.
        """
        from punt_vox.setup.service.health_verify import ServiceHealthError
        from punt_vox.setup.service.installer import ServiceInstaller
        from punt_vox.setup.service.launchctl_query import LaunchctlError

        try:
            msg = ServiceInstaller().install()
            typer.echo(f"  \u2713 {msg}")
        except (
            SystemExit,
            OSError,
            subprocess.CalledProcessError,
            LaunchctlError,
            ServiceHealthError,
        ) as exc:
            typer.echo(f"  \u2022 Skipped: {exc}")
            typer.echo("    Daemon registration is optional — vox works without it.")

    @staticmethod
    def _claude_plugin(verb: str) -> None:
        """Run ``claude plugin <verb>`` on the vox plugin.

        Raises:
            typer.Exit: If the claude CLI is missing or the command fails.
        """
        claude = shutil.which("claude")
        if not claude:
            typer.echo("Error: claude CLI not found on PATH", err=True)
            raise typer.Exit(code=1)
        argv = [claude, "plugin", verb, _PLUGIN_ID, "--scope", "user"]
        returncode = subprocess.run(argv, check=False).returncode
        if returncode != 0:
            command = f"claude plugin {verb} {_PLUGIN_ID}"
            typer.echo(f"Error: '{command}' exited {returncode}.", err=True)
            raise typer.Exit(code=1)
