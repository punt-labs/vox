"""The ``vox call`` group for voxd's voice-first call and hook context."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from punt_vox.cli.call_context import CallContextCommand
from punt_vox.cli.commands.voice_call import VoiceCall
from punt_vox.cli.commands.voice_call_cli import VoiceCallCli
from punt_vox.cli.commands.voice_call_control import CallControl
from punt_vox.cli.option_file import OptionFile
from punt_vox.cli.voice_call_handoff import HandoffCli
from punt_vox.cli.voice_call_status import CallStatusCli
from punt_vox.client.daemon_control import DaemonControl

if TYPE_CHECKING:
    import typer

    from punt_vox.cli.io import OutputFlags
    from punt_vox.core.output_formatter import OutputFormatter

__all__ = ["CallCli"]


@final
class CallCli:
    """The ``vox call`` verbs, as bound methods registered on a Typer app.

    Methods, not decorator-wrapped local functions, so each is a real,
    referenced attribute -- avoiding the "defined but never read" false
    positive a locally-scoped ``@app.command`` closure triggers, the same
    shape :class:`~punt_vox.cli.rec.RecCli` already uses for ``vox rec``.
    """

    __slots__ = ()

    @staticmethod
    def build_app(
        output: tuple[OutputFormatter, OutputFlags] | None = None,
    ) -> typer.Typer:
        """Return the ``vox call`` Typer group with bound methods (no wrappers).

        The composition root: the commands get the real file opener and one
        ``call``-family connection to voxd from here, never by importing them.
        """
        control = CallControl(DaemonControl("call"))
        call = VoiceCall(control)
        app = VoiceCallCli.build_app(OptionFile, call)
        app.command("status")(CallStatusCli(output, call).status)
        app.command("handoff")(HandoffCli(output, control).handoff)
        app.command("context")(CallContextCommand.show)
        return app
