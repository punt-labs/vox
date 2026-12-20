"""The ``vox daemon`` CLI verbs -- install, uninstall, start, stop, restart, status.

The daemon subcommand group manages the ``voxd`` system service on the local
host (macOS LaunchAgent / Linux systemd). :class:`DaemonCli` is a humble
object: each verb parses ``--json`` / ``--verbose`` / ``--quiet`` through the
shared :class:`OutputFlags`, dispatches to :mod:`punt_vox.setup.service`, and
formats via the shared :class:`OutputFormatter`. ``start``, ``stop`` and
``restart`` each emit the :class:`LifecycleReport` the service layer returns
and exit with its code.
Every subcommand answers ``--json`` (parity with ``vox status``, ``vox voices``,
``vox music``, ``vox rec``); ``vox daemon status --json`` emits the fields the
daemon reports over ``health()`` so a caller reads the same shape whether it
asks the CLI or drives the daemon directly. ``status`` reaches the daemon
through the same lifecycle probe as ``start`` and ``stop``.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Annotated, Literal, Self, final

import typer

from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdRefusedError, VoxError
from punt_vox.setup.service.daemon_status import DaemonState, DaemonStatus
from punt_vox.setup.service.installer import ServiceInstaller
from punt_vox.setup.service.lifecycle import DaemonLifecycle
from punt_vox.setup.service.lifecycle_report import LifecycleRefusedError

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.cli.io import OutputFlags
    from punt_vox.core.output_formatter import OutputFormatter
    from punt_vox.setup.service.lifecycle_report import LifecycleReport

__all__ = ["DaemonCli"]

logger = logging.getLogger(__name__)

# Either one names a daemon other than the local service, so ``status`` asks
# it through the client, as ``vox status`` and ``vox doctor`` do.
_ENDPOINT_ENV = ("VOXD_HOST", "VOXD_PORT")

# Redeclared per-verb so ``--json`` parses after the subcommand as well as
# before it (matching the music/rec/enablement groups).
_JsonOutput = Annotated[bool, typer.Option("--json", help="Output JSON.")]
_Verbose = Annotated[
    bool, typer.Option("--verbose", "-v", help="Enable debug logging.")
]
_Quiet = Annotated[
    bool, typer.Option("--quiet", "-q", help="Suppress non-JSON output.")
]
_RotateKeys = Annotated[
    bool,
    typer.Option(
        "--rotate-keys",
        help="Replace stored keys.env values with different ones from the shell.",
    ),
]


@final
class DaemonCli:
    """The ``vox daemon`` verbs bound onto a nested typer group.

    The output flags are shared with the top-level app (one accumulating
    :class:`OutputFlags`, one :class:`OutputFormatter`), so a ``--json`` passed
    at either position selects the same mode.
    """

    __slots__ = ("_flags", "_formatter")

    _formatter: OutputFormatter
    _flags: OutputFlags

    def __new__(cls, formatter: OutputFormatter, flags: OutputFlags) -> Self:
        """Create a daemon cli."""
        self = super().__new__(cls)
        self._formatter = formatter
        self._flags = flags
        return self

    @classmethod
    def typer_app(cls, formatter: OutputFormatter, flags: OutputFlags) -> typer.Typer:
        """Return the ``vox daemon`` Typer group with bound verbs (no wrappers)."""
        cli = cls(formatter, flags)
        app = typer.Typer(help="Manage the vox daemon service.", no_args_is_help=True)
        verbs = (cli.install, cli.uninstall, cli.start, cli.stop, cli.restart)
        for verb in (*verbs, cli.status):
            app.command(verb.__name__)(verb)
        return app

    def install(
        self,
        *,
        rotate_keys: _RotateKeys = False,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Register vox as a system service (launchd/systemd).

        Run as your normal user, NOT under ``sudo``. On macOS no sudo is
        needed -- the LaunchAgent installs to ``~/Library/LaunchAgents/``.
        On Linux, vox will prompt once for your sudo password to place
        the systemd unit. Running under sudo yourself would cause per-user
        state to land under ``/root/.punt-labs/vox/`` -- wrong on both
        platforms.

        Provider keys set in the shell are copied into ``keys.env``, but a key
        already stored there is kept when the shell's value differs, unless
        ``--rotate-keys`` asks to replace it.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        self._service(
            lambda: ServiceInstaller().install(rotate_keys=rotate_keys),
            "installed",
            "Install",
        )

    def uninstall(
        self,
        *,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Remove the vox system service.

        Symmetric with ``vox daemon install``. Stops the running voxd,
        removes the launchd plist (macOS) or systemd unit (Linux), and
        reports what was removed. Runs as your normal user; on Linux vox
        prompts once for your sudo password to touch the systemd unit.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        self._service(ServiceInstaller().uninstall, "uninstalled", "Uninstall")

    def start(
        self,
        *,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Start the installed voxd service and verify it serves this wheel.

        Leaves a running voxd alone (``already running``). Runs as your normal
        user, NOT under ``sudo``; on Linux, vox runs ``sudo -n systemctl start
        voxd`` and prompts for your password only when a terminal is present.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        self._run(lambda lifecycle: lifecycle.start())

    def stop(
        self,
        *,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Stop voxd and leave it stopped until ``start`` or the next boot.

        The service stays installed and enabled; ``vox daemon uninstall``
        keeps it down across reboots. Runs as your normal user, NOT under
        ``sudo``.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        self._run(lambda lifecycle: lifecycle.stop())

    def restart(
        self,
        *,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Stop voxd, then start it, and verify the new wheel is serving.

        Use this after reinstalling or upgrading punt-vox so the running
        daemon picks up the new wheel: an upgrade replaces the on-disk binary
        but does not cycle the long-running voxd process. Runs as your normal
        user, NOT under ``sudo``.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        self._run(lambda lifecycle: lifecycle.restart())

    def _service(self, action: Callable[[], str], key: str, label: str) -> None:
        """Run install or uninstall; report ``{key: bool}`` and its message."""
        try:
            result = action()
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
            self._formatter.emit(
                {key: False, "reason": str(exc)}, f"{label} failed: {exc}"
            )
            raise typer.Exit(code=code) from exc
        self._formatter.emit({key: True, "message": result}, result)

    def _run(self, verb: Callable[[DaemonLifecycle], LifecycleReport]) -> None:
        """Run one lifecycle verb, emit its report, and exit with its code."""
        report = verb(self._lifecycle())
        self._formatter.emit(report.to_json(), report.text())
        if report.exit_code:
            raise typer.Exit(code=report.exit_code)

    def status(
        self,
        *,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Show the voxd daemon's health -- reachable, port, uptime, version.

        With ``VOXD_HOST`` or ``VOXD_PORT`` set, it queries that configured
        daemon through the client -- honoring ``VOXD_HOST`` / ``VOXD_PORT`` /
        ``VOXD_TOKEN`` -- matching ``vox status`` and ``vox doctor``. With
        neither set it reads the local service the way ``start`` and ``stop``
        do: the installed unit's bind and port 8421, the token only from
        ``serve.token``, sent only to a visible voxd on the port, so a missing
        ``serve.port`` does not hide a running daemon.
        ``--json`` returns the daemon health snapshot (``status``, ``port``,
        ``pid``, ``daemon_version``, ``uptime_seconds``, ``queued``,
        ``active_sessions``) -- the same shape ``mic:status`` reports for the
        daemon block. Otherwise it reports ``status`` and ``reason``:
        ``unresponsive`` (a visible voxd that did not answer; ``pids`` names
        it), ``unknown`` (a listener vox cannot attribute, or a port or unit
        it cannot inspect), or ``not_running`` (``off_port_pids`` names any
        voxd on another port). Each exits 1.

        Raises:
            typer.Exit: If the daemon status requires a nonzero exit code.
        """
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)
        reading = self._read_status()
        self._log_status("vox daemon status", reading.state)
        self._formatter.emit(reading.to_json(), reading.text())
        if reading.exit_code:
            raise typer.Exit(code=reading.exit_code)

    @classmethod
    def probe_status(cls) -> DaemonStatus:
        """Read and record the top-level CLI's daemon status.

        It classifies a failure as ``vox daemon status`` does for a configured
        daemon, so the two never disagree on ``not running``.
        """
        reading = cls._client_status()
        cls._log_status("vox status", reading.state)
        return reading

    @staticmethod
    def _log_status(
        command: Literal["vox status", "vox daemon status"], state: DaemonState
    ) -> None:
        reason = {
            DaemonState.RUNNING: "reachable",
            DaemonState.NOT_RUNNING: "unreachable",
            DaemonState.UNKNOWN: "indeterminate",
            DaemonState.UNRESPONSIVE: "unresponsive",
        }[state]
        logger.info("%s: outcome=%s reason=%s", command, state.value, reason)

    @classmethod
    def _read_status(cls) -> DaemonStatus:
        """Return a reading of the configured daemon, else the local service.

        ``VOXD_HOST`` or ``VOXD_PORT`` names a daemon the operator chose
        (possibly remote), so the client reaches it as ``vox status`` does;
        otherwise the lifecycle probe reads the installed service.
        """
        if any(os.environ.get(name, "").strip() for name in _ENDPOINT_ENV):
            return cls._client_status()
        return cls._lifecycle().status()

    @staticmethod
    def _client_status() -> DaemonStatus:
        """Return the reading of the daemon the client reaches.

        Only a refused connection is ``not_running``: nothing listens there.
        A rejection, a malformed reply, a timeout or any other failure means
        something holds the endpoint, so it is ``unknown``, with the reason.
        """
        try:
            return DaemonStatus.running(VoxClientSync().health())
        except VoxdRefusedError as exc:
            return DaemonStatus.not_running(str(exc))
        except VoxError as exc:
            return DaemonStatus.unknown(str(exc))

    @staticmethod
    def _lifecycle() -> DaemonLifecycle:
        """Return this host's lifecycle; root or an unsupported OS is exit 2."""
        try:
            return DaemonLifecycle.for_this_host()
        except LifecycleRefusedError as exc:
            raise typer.BadParameter(str(exc)) from exc
