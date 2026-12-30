"""The ``vox`` commands that read or change this repo's speech settings."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Annotated, Self, final

import typer

import punt_vox.cli.commands as cmds
from punt_vox import __version__
from punt_vox.cli.commands import CommandResult, Ctx
from punt_vox.cli.options import ProviderOpt
from punt_vox.cli.output_command import OutputCommand
from punt_vox.cli.shell_settings import ShellSettings
from punt_vox.cli.status import StatusCli
from punt_vox.client.settings_exchange import SettingsExchange
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.dirs import find_repo_root
from punt_vox.core.types.errors import ConfigValueError
from punt_vox.core.vibe import VibeChange

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from punt_vox.cli.cli_output import CliOutput

__all__ = ["SettingsCli"]

_MoodArg = Annotated[
    str,
    typer.Argument(
        help=(
            "Spoken delivery cue (e.g. 'excited', 'telling a secret'), "
            "'auto' (mood follows session signals), or 'off' (neutral)."
        )
    ),
]
_ModelName = Annotated[
    str | None,  # None lists the models instead of setting one.
    typer.Argument(
        help=(
            "Model name (e.g. eleven_v3, tts-1) or an elevenlabs shorthand "
            "(v3, flash, turbo, multilingual). Omit to list."
        ),
        show_default=False,
    ),
]
_ProviderName = Annotated[
    str | None,  # None lists the providers instead of setting one.
    typer.Argument(
        help="One of elevenlabs, openai, polly, say, espeak. Omit to list.",
        show_default=False,
    ),
]
_VoiceName = Annotated[
    str | None,  # None lists the voices instead of setting one.
    typer.Argument(
        help="Voice name (e.g. matilda, roger). Omit to list.",
        show_default=False,
    ),
]


@final
class SettingsCli:
    """List and set the provider, model, voice and mood; report version and status.

    model, provider and voice are thin clients of the daemon, which holds the
    choice for this repo: each sends one partial request and shows the reply.
    """

    __slots__ = ("_output",)
    _output: CliOutput

    def __new__(cls, output: CliOutput) -> Self:
        """Report through *output*."""
        self = super().__new__(cls)
        self._output = output
        return self

    def register_vibe(self, app: typer.Typer) -> None:
        """Attach ``vibe`` to *app*, taking the output flags after its name."""
        app.command(
            "vibe",
            cls=OutputCommand,
            context_settings=OutputCommand.context(self._output.flags),
        )(self.vibe)

    def register(self, app: typer.Typer) -> None:
        """Attach model, provider, voice, version and status to *app*."""
        settings = OutputCommand.context(self._output.flags)
        verbs: tuple[tuple[str, Callable[..., None]], ...] = (
            ("model", self.model),
            ("provider", self.provider),
            ("voice", self.voice),
            ("version", self.version),
            ("status", self.status),
        )
        for name, verb in verbs:
            app.command(name, cls=OutputCommand, context_settings=settings)(verb)

    def vibe(self, mood: _MoodArg) -> None:
        """Set the session mood for spoken delivery.

        A manual mood is used as an expressive cue (e.g. [excited]) by
        ElevenLabs v3. Other speech models do not apply it. 'auto' and 'off'
        clear the cue; naming any of them starts the reminder count over.

        In a Claude Code session the mood is that session's own. In a plain shell
        it is the default for this repo's sessions that chose none.

        Example: vox vibe excited
        Example: vox vibe auto

        See also: vox status (current mood), mic:vibe (MCP peer).
        """
        try:
            change = VibeChange.from_cli(mood)
        except ConfigValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="mood") from exc
        formatter = self._output.formatter
        reply = SettingsExchange.local().send_vibe(change, ShellSettings().session)
        if reply.error is not None:
            formatter.error(reply.error, f"Error: {reply.error}", warning=reply.warning)
            raise typer.Exit(code=1)
        data, text = (
            ({"vibe": mood, "vibe_mode": "manual"}, f"Vibe: {mood}")
            if change.mode == "manual"
            else ({"vibe_mode": mood}, f"Vibe mode: {mood}")
        )
        formatter.emit(data, text, warning=reply.warning)

    def model(self, name: _ModelName = None) -> None:
        """List or set the TTS model for the current provider.

        ``vox model`` lists the models the current provider offers, marking the
        daemon's choice. ``vox model <name>`` asks the daemon to select it
        (elevenlabs shorthand such as ``v3`` is resolved there) and shows the
        whole provider, model and voice it holds, with the result code.
        """
        self._run(cmds.model(self._ctx(), name))

    def provider(self, name: _ProviderName = None) -> None:
        """List or set the TTS provider.

        ``vox provider`` lists the five providers, marking the daemon's choice.
        ``vox provider <name>`` asks the daemon to select it; the daemon
        cascades the model and voice and answers with all three and the result.
        """
        self._run(cmds.provider(self._ctx(), name))

    def voice(self, name: _VoiceName = None, provider: ProviderOpt = None) -> None:
        """List a provider's voices or set the active provider's voice.

        ``vox voice`` lists the roster; ``vox voice <name>`` asks the daemon to
        select it (a stray leading ``@`` is stripped). ``--provider`` lists
        another provider's voices; it cannot be combined with a name to set.
        """
        self._run(cmds.voice(self._ctx(), name, provider))

    def version(self) -> None:
        """Print version."""
        self._output.formatter.emit({"version": __version__}, f"vox {__version__}")

    def status(self) -> None:
        """Show current state (daemon, voice, vibe, notify, desktop registration)."""
        StatusCli(self._output.formatter, ShellSettings()).emit()

    @staticmethod
    def _ctx() -> Ctx:
        """Wire the collaborators the command layer needs."""
        root = find_repo_root()
        return Ctx(VoxClientSync(), None if root is None else str(root))

    def _run(self, coro: Coroutine[object, object, CommandResult]) -> None:
        """Drive *coro* to completion and route its result through the formatter.

        JSON mode wraps errors under an ``error`` key so ``--json`` consumers
        parse one object; text mode routes the human message to stderr on
        failure. The exit code the result carries becomes the process exit on
        failure.

        Raises:
            typer.Exit: With the result's exit code, when the command failed.
        """
        result = asyncio.run(coro)
        payload, text = result.json_data, result.text
        formatter = self._output.formatter
        if result.error:
            formatter.error((payload or {}).get("error", text), text)
            raise typer.Exit(code=result.exit_code)
        formatter.emit(payload if payload is not None else {"text": text}, text)
