"""The ``vox call`` verbs for voxd's voice call agent."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Self, final

import typer

from punt_vox.commands.voice_call import VoiceCall
from punt_vox.commands.voice_call_flags import VoiceCallFlags

if TYPE_CHECKING:
    from punt_vox.commands.option_files import OptionFiles

__all__ = ["VoiceCallCli"]

_ScriptOpt = Annotated[
    Path | None,
    typer.Option(
        "--script",
        help=(
            "Dev/CI audio source: a JSON Lines file of recorded "
            'caller turns ({"pcm_path": ..., "pause_s": ...} per line; 16 kHz '
            "mono s16le PCM, relative paths beside the script) that voxd "
            "paces to the agent instead of the microphone."
        ),
    ),
]
_HeadsetOpt = Annotated[
    bool, typer.Option("--headset", help="Declare that you are wearing a headset.")
]
_AecOpt = Annotated[
    bool,
    typer.Option("--aec", help="Declare a system echo-cancelled audio path."),
]
_BriefOpt = Annotated[
    Path | None,
    typer.Option(
        "--brief",
        help=(
            "JSON file (or - for standard input) with the topic, background and "
            "questions the call agent asks for the coding session; voxd reads "
            "its content, never the path."
        ),
    ),
]
_NoBriefOpt = Annotated[
    bool, typer.Option("--no-brief", help="Place the call without a brief.")
]
_MaxDurationOpt = Annotated[
    float | None,
    typer.Option(
        "--max-duration",
        metavar="SECONDS",
        help=(
            "Have voxd end the call itself after this many seconds. The "
            "clock starts when voxd launches the call, including the time to "
            "connect, not when the agent answers. Without it a call runs "
            "until it ends."
        ),
    ),
]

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
        app = typer.Typer(help=_HELP)
        cli = cls(files, call)
        app.callback(invoke_without_command=True)(cli.call)
        app.command("teardown", help=_TEARDOWN_HELP)(call.teardown)
        app.command("stop")(call.stop)
        return app

    def call(
        self,
        ctx: typer.Context,
        *,
        script: _ScriptOpt = None,
        headset: _HeadsetOpt = False,
        aec: _AecOpt = False,
        brief: _BriefOpt = None,
        no_brief: _NoBriefOpt = False,
        max_duration: _MaxDurationOpt = None,
    ) -> None:
        """Start voxd's call (mic, or --script audio) and follow it to its end."""
        if ctx.invoked_subcommand is None:
            self._call.start(
                self._flags.options(
                    script, headset=headset, aec=aec, brief=brief, no_brief=no_brief
                ).limited(max_duration)
            )
        else:
            self._reject_call_only_options(
                {
                    "--script": script is not None,
                    "--headset": headset,
                    "--aec": aec,
                    "--brief": brief is not None,
                    "--no-brief": no_brief,
                    "--max-duration": max_duration is not None,
                }
            )

    @staticmethod
    def _reject_call_only_options(options: dict[str, bool]) -> None:
        if option := next((flag for flag, used in options.items() if used), None):
            raise typer.BadParameter(
                f"{option} before a subcommand applies only to bare `vox call`",
                param_hint=option,
            )
