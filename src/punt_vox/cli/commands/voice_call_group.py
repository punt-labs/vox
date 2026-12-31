"""The ``vox call`` group: it carries the bare call's options as one value.

A subcommand must refuse launch options placed before it. Declaring them
all on the group callback would spread one decision over many arguments.
:class:`VoiceCallGroup` lists them for parsing and help, then folds the
parsed values into one :class:`CallFlagValues` that the callback reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, ClassVar, final, override

import typer
from typer.core import TyperGroup

from punt_vox.cli.commands.shell_session import ShellSession

if TYPE_CHECKING:
    from collections.abc import Callable

    from typer._click import Context, Parameter

    from punt_vox.cli.commands.voice_call_flags import VoiceCallFlags
    from punt_vox.cli.commands.voice_call_options import VoiceCallOptions

__all__ = ["CallFlagValues", "VoiceCallGroup"]


@dataclass(frozen=True, slots=True)
class CallFlagValues:
    """The bare ``vox call`` options, including every occurrence of --session."""

    script: Path | None  # Absent: the call listens to the microphone.
    headset: bool
    aec: bool
    brief: Path | None  # Absent: no brief file was named.
    no_brief: bool
    max_duration: float | None  # Absent: the call runs until it ends.

    session: tuple[str, ...] = ()  # Collect repeats so Click cannot pick the last.

    def origin(self) -> ShellSession:
        """Resolve the launch origin before opening any input files.

        Raises:
            typer.BadParameter: For an invalid or ambiguous explicit session.
        """
        try:
            return ShellSession.for_call(self.session)
        except ValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="--session") from exc

    def start_options(self, flags: VoiceCallFlags) -> VoiceCallOptions:
        """Return the start options, reading the named files through *flags*.

        Raises:
            typer.BadParameter: For a conflicting flag pair, or a file that
                cannot be read or parsed.
        """
        if self.brief is not None and self.no_brief:
            raise typer.BadParameter("--brief and --no-brief are mutually exclusive")
        return flags.options(
            self.script, headset=self.headset, aec=self.aec, brief=self.brief
        ).limited(self.max_duration)

    def refuse_for_subcommand(self) -> None:
        """Refuse any of the options, which apply only to bare ``vox call``.

        Raises:
            typer.BadParameter: Naming the first option that was given.
        """
        used = {
            "--script": self.script is not None,
            "--headset": self.headset,
            "--aec": self.aec,
            "--brief": self.brief is not None,
            "--no-brief": self.no_brief,
            "--max-duration": self.max_duration is not None,
            "--session": bool(self.session),
        }
        if option := next((flag for flag, given in used.items() if given), None):
            raise typer.BadParameter(
                f"{option} before a subcommand applies only to bare `vox call`",
                param_hint=option,
            )


@final
class VoiceCallGroup(TyperGroup):
    """The ``vox call`` group, whose callback receives one :class:`CallFlagValues`."""

    __slots__ = ()  # Stores nothing of its own; the values live in the context.

    FLAG_NAMES: ClassVar[tuple[str, ...]] = (
        "script",
        "headset",
        "aec",
        "brief",
        "no_brief",
        "max_duration",
        "session",
    )
    _META_KEY: ClassVar[str] = "punt_vox.voice_call.flags"

    @staticmethod
    def values(ctx: Context) -> CallFlagValues:
        """Return the call options this group parsed for *ctx*.

        Raises:
            TypeError: The callback runs under a group other than this one.
        """
        values = ctx.meta.get(VoiceCallGroup._META_KEY)
        if not isinstance(values, CallFlagValues):
            msg = f"{ctx.info_name!r} reads call options but is not a VoiceCallGroup"
            raise TypeError(msg)
        return values

    @override
    def get_params(self, ctx: Context) -> list[Parameter]:
        """Return the group's parameters, the call options, then ``--help``."""
        # Click returns the group's parameters then, when enabled, the help
        # option; the call options go between them so --help stays last.
        own = len(self.params)
        params = super().get_params(ctx)
        return [*params[:own], *self._flag_params(), *params[own:]]

    @override
    def invoke(self, ctx: Context) -> object:
        """Fold the parsed call options into one value, then run the group."""
        ctx.meta[VoiceCallGroup._META_KEY] = CallFlagValues(
            **{name: ctx.params.pop(name) for name in VoiceCallGroup.FLAG_NAMES}
        )
        return super().invoke(ctx)

    @staticmethod
    @cache
    def _flag_params() -> tuple[Parameter, ...]:
        """Build the call options once, the way Typer builds any option.

        A single-command app also carries Typer's shell-completion options;
        only the call options are kept, in declaration order.
        """
        return tuple(
            param
            for template in (
                VoiceCallGroup._audio_template,
                VoiceCallGroup._session_template,
            )
            for param in VoiceCallGroup._options_of(template)
        )

    @staticmethod
    def _options_of(template: Callable[..., None]) -> list[Parameter]:
        """Return the call options Typer builds from *template*'s signature."""
        app = typer.Typer()
        app.command()(template)
        return [
            param
            for param in typer.main.get_command(app).params
            if param.name in VoiceCallGroup.FLAG_NAMES
        ]

    @staticmethod
    def _audio_template(
        *,
        script: Annotated[
            Path | None,
            typer.Option(
                "--script",
                help=(
                    "Dev/CI audio source: a JSON Lines file of recorded "
                    'caller turns ({"pcm_path": ..., "pause_s": ...} per line; '
                    "16 kHz mono s16le PCM, relative paths beside the script) "
                    "that voxd paces to the agent instead of the microphone."
                ),
            ),
        ] = None,
        headset: Annotated[
            bool,
            typer.Option("--headset", help="Declare that you are wearing a headset."),
        ] = False,
        aec: Annotated[
            bool,
            typer.Option("--aec", help="Declare a system echo-cancelled audio path."),
        ] = False,
    ) -> None:
        """Declare the audio-path options; never called, only read."""

    @staticmethod
    def _session_template(
        *,
        session: Annotated[
            list[str] | None,
            typer.Option(
                "--session",
                metavar="ID",
                help="Use pi:<id> or opencode:<id> instead of the Claude session.",
            ),
        ] = None,
        brief: Annotated[
            Path | None,
            typer.Option(
                "--brief",
                help=(
                    "JSON file (or - for standard input) with the topic, "
                    "background and questions the call agent asks for the coding "
                    "session; voxd reads its content, never the path."
                ),
            ),
        ] = None,
        no_brief: Annotated[
            bool, typer.Option("--no-brief", help="Place the call without a brief.")
        ] = False,
        max_duration: Annotated[
            float | None,
            typer.Option(
                "--max-duration",
                metavar="SECONDS",
                help=(
                    "Have voxd end the call itself after this many seconds. The "
                    "clock starts when voxd launches the call, including the time "
                    "to connect, not when the agent answers. Without it a call "
                    "runs until it ends."
                ),
            ),
        ] = None,
    ) -> None:
        """Declare the session, brief and duration options; never called, only read."""
