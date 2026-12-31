"""The ``vox call`` verbs for voxd's voice call agent."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

import typer

from punt_vox.cli.commands.voice_call import VoiceCall
from punt_vox.cli.commands.voice_call_flags import VoiceCallFlags
from punt_vox.cli.commands.voice_call_group import VoiceCallGroup

if TYPE_CHECKING:
    from punt_vox.cli.commands.option_files import OptionFiles

__all__ = ["VoiceCallCli"]

_HELP = (
    "Place or manage a Vox call. The call belongs to voxd, not to this "
    "command. Once it is live, Ctrl-C, SIGTERM, SIGHUP or a lost connection "
    "leave it running, and this command prints one line saying so: use "
    "`vox call status` to check it and `vox call stop` to end it. Ctrl-C while "
    "the call is being placed hangs it up; SIGTERM or SIGHUP then leave it "
    "to voxd."
)

_TEARDOWN_HELP = "Delete the managed ElevenLabs agent and tools when no call is active."


@final
class VoiceCallCli:
    """Bound Typer entry points that hand each verb to :class:`VoiceCall`."""

    __slots__ = ("_call", "_flags")
    _call: VoiceCall
    _flags: VoiceCallFlags

    def __new__(cls, files: OptionFiles, call: VoiceCall) -> Self:
        """Create the verbs over *call*, reading option files through *files*."""
        self = super().__new__(cls)
        self._call = call
        self._flags = VoiceCallFlags(files)
        return self

    @classmethod
    def build_app(cls, files: OptionFiles, call: VoiceCall) -> typer.Typer:
        """Build a Typer group for the call lifecycle commands."""
        app = typer.Typer(help=_HELP, cls=VoiceCallGroup)
        cli = cls(files, call)
        app.callback(invoke_without_command=True)(cli.call)
        app.command("teardown", help=_TEARDOWN_HELP)(call.teardown)
        app.command("stop")(call.stop)
        return app

    def call(self, ctx: typer.Context) -> None:
        """Start voxd's call (mic, or --script audio) and follow it to its end."""
        values = VoiceCallGroup.values(ctx)
        if ctx.invoked_subcommand is None:
            origin = values.origin()
            self._call.start(values.start_options(self._flags), origin)
        else:
            values.refuse_for_subcommand()
