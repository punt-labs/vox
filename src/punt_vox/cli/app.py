"""The ``vox`` command line: the root app, its global flags and every command.

``app`` is built once, at import, because the ``vox`` script and
``python -m punt_vox`` both run it as a module attribute.
"""

from __future__ import annotations

from typing import Annotated, Self, final

import typer

from punt_vox.cli.cli_output import CliOutput
from punt_vox.cli.command_groups import CommandGroups
from punt_vox.cli.enablement import build_enablement_commands
from punt_vox.cli.group import VoxGroup
from punt_vox.cli.installers import installer_registry
from punt_vox.cli.io import OutputFlags
from punt_vox.cli.settings_cli import SettingsCli
from punt_vox.cli.speech_cli import SpeechCli
from punt_vox.cli.system_cli import SystemCli
from punt_vox.core.output_formatter import OutputFormatter

__all__ = ["VoxApp", "app"]

_Verbose = Annotated[
    bool,
    typer.Option("--verbose", "-v", help="Enable debug logging."),
]
_Quiet = Annotated[
    bool,
    typer.Option("--quiet", "-q", help="Suppress non-JSON output."),
]
_JsonOutput = Annotated[
    bool,
    typer.Option("--json", help="Output JSON."),
]


@final
class VoxApp:
    """Assemble the root ``vox`` app around one formatter and its output flags."""

    __slots__ = ("_flags", "_typer")
    _flags: OutputFlags
    _typer: typer.Typer

    def __new__(cls) -> Self:
        """Build the root app with every command attached in help order."""
        self = super().__new__(cls)
        formatter = OutputFormatter()
        flags = OutputFlags(formatter)
        self._flags = flags
        root = VoxGroup.app()
        self._typer = root
        root.callback()(self.global_flags)
        # Every installer vox ships, built once: enablement, the doctor and
        # `vox mcp` look the AI tool's installer up here and never import a
        # plugin themselves.
        installers = installer_registry()
        output = CliOutput(formatter, flags)
        groups = CommandGroups(output)
        speech = SpeechCli(output)
        settings = SettingsCli(output)
        system = SystemCli(output, installers)
        groups.register_hidden(root)
        system.register_cache(root)
        speech.register_say(root)
        settings.register_vibe(root)
        build_enablement_commands(root, output.formatter, flags, installers)
        speech.register_log(root)
        settings.register(root)
        system.register(root)
        groups.register(root)
        return self

    @property
    def typer(self) -> typer.Typer:
        """Return the root Typer app."""
        return self._typer

    def global_flags(
        self,
        *,
        json_output: _JsonOutput = False,
        verbose: _Verbose = False,
        quiet: _Quiet = False,
    ) -> None:
        """Text-to-speech CLI."""
        self._flags.reset()
        self._flags.apply(json_output=json_output, verbose=verbose, quiet=quiet)


app = VoxApp().typer
