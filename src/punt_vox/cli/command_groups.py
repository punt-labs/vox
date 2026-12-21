"""Attach the ``vox`` sub-apps, each built by the module that implements it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.cli.call import CallCli
from punt_vox.cli.daemon import DaemonCli
from punt_vox.cli.desktop import build_desktop_app
from punt_vox.cli.group import VoxGroup
from punt_vox.cli.music import MusicCli
from punt_vox.cli.rec import build_rec_app
from punt_vox.plugins.claude_code.hooks import hook_app

if TYPE_CHECKING:
    import typer

    from punt_vox.cli.cli_output import CliOutput

__all__ = ["CommandGroups"]


@final
class CommandGroups:
    """The ``vox`` sub-apps: hook, worker, music, rec, call, daemon and desktop."""

    __slots__ = ("_output",)
    _output: CliOutput

    def __new__(cls, output: CliOutput) -> Self:
        """Build every sub-app around the root app's formatter and flags."""
        self = super().__new__(cls)
        self._output = output
        return self

    @staticmethod
    def register_hidden(app: typer.Typer) -> None:
        """Attach the hidden ``hook`` and ``worker`` groups to *app*."""
        app.add_typer(hook_app, name="hook", hidden=True)
        VoxGroup.register_workers(app)

    def register(self, app: typer.Typer) -> None:
        """Attach music, rec, call, daemon and desktop to *app*, in help order."""
        formatter, flags = self._output.formatter, self._output.flags
        app.add_typer(MusicCli.build_app(formatter, flags), name="music")
        app.add_typer(build_rec_app(formatter, flags), name="rec")
        app.add_typer(CallCli((formatter, flags)).build_app(), name="call")
        app.add_typer(DaemonCli.typer_app(formatter, flags), name="daemon")
        app.add_typer(build_desktop_app(formatter, flags), name="desktop")
