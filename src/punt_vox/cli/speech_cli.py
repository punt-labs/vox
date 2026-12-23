"""The ``vox say`` and ``vox log`` commands: speech and log level, sent to voxd."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Self, final

import typer

from punt_vox.cli.options import FromOpt, OnceOpt
from punt_vox.cli.output_command import OutputCommand
from punt_vox.cli.speech_command import KeyedSpeechCommand
from punt_vox.cli.synthesis import CliSynthesis
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError

if TYPE_CHECKING:
    from punt_vox.cli.cli_output import CliOutput
    from punt_vox.core.types.synthesis import SynthesisSpec

__all__ = ["SpeechCli"]

_TextArg = Annotated[
    str | None,  # None: the text comes from --from or stdin instead.
    typer.Argument(help="Text to synthesize.", show_default=False),
]
_LevelArg = Annotated[
    str,
    typer.Argument(help="Log verbosity: info (quiet default) or debug."),
]


@final
class SpeechCli:
    """Speak text through voxd and set voxd's log level, as ``vox`` commands."""

    __slots__ = ("_output", "_synthesis")
    _output: CliOutput
    _synthesis: CliSynthesis

    def __new__(cls, output: CliOutput) -> Self:
        """Speak and report through *output*."""
        self = super().__new__(cls)
        self._output = output
        self._synthesis = CliSynthesis(output.formatter)
        return self

    def register_say(self, app: typer.Typer) -> None:
        """Attach ``say`` to *app*."""
        app.command(
            "say",
            cls=KeyedSpeechCommand,
            context_settings=KeyedSpeechCommand.context(self._output.flags),
        )(self.say)

    def register_log(self, app: typer.Typer) -> None:
        """Attach ``log`` to *app*, taking the output flags after its name."""
        app.command(
            "log",
            cls=OutputCommand,
            context_settings=OutputCommand.context(self._output.flags),
        )(self.log)

    def say(
        self,
        ctx: typer.Context,
        text: _TextArg = None,
        from_file: FromOpt = None,
        once: OnceOpt = None,
    ) -> None:
        """Synthesize and play audio via voxd.

        Reads the text from the TEXT argument, from ``--from`` (a JSON segments
        file), or from stdin when TEXT is ``-`` or the input is piped.

        With --from and --json, stdout is JSON Lines: one JSON object per
        successful segment, in input order. Blank segments are skipped. If the
        daemon rejects a segment or the connection fails during processing, Vox
        writes a final {"error": "..."} line and exits nonzero. Earlier lines
        remain; later segments are skipped. An invalid segments file produces
        one error object and exits 2.

        With a segments file named in.json, save stdout before running jq:

        status=0

        vox say --from in.json --json >out.jsonl ||

        status=$?

        jq -c . out.jsonl

        echo "Vox exit status: $status" >&2
        """
        key_resolver = KeyedSpeechCommand.key_resolver(ctx)
        segments, spec = self._synthesis.prepare(
            text,
            from_file,
            KeyedSpeechCommand.settings(ctx),
            self._synthesis.resolve_api_key(key_resolver, text, from_file),
        )
        self._speak(segments, spec, once or None)

    def log(self, level: _LevelArg) -> None:
        """Set the daemon's log verbosity live over the wire (info or debug).

        Routes to voxd so the running daemon -- including a remote one over
        ``VOXD_HOST`` -- applies the level immediately; the daemon clamps to the
        INFO audit floor server-side, so the audit trail is never blinded. Use
        ``--verbose`` to raise a single client command instead.

        Raises:
            typer.Exit: If the level is unsupported or the daemon rejects it.
        """
        normalized = level.lower()
        if normalized not in ("info", "debug"):
            typer.echo("Error: level must be info or debug.", err=True)
            raise typer.Exit(code=1)
        formatter = self._output.formatter
        try:
            effective = VoxClientSync().set_log_level(normalized)
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            formatter.error(str(exc), f"Error: {exc}")
            raise typer.Exit(code=1) from exc
        label = (
            "Debug logging on — the daemon is now verbose."
            if effective == "debug"
            else "Log level back to info."
        )
        formatter.emit({"log_level": effective}, label)

    def _speak(
        self, segments: list[str], spec: SynthesisSpec, once: int | None
    ) -> None:
        """Synthesize and emit each segment; map voxd errors to a CLI exit."""
        formatter = self._output.formatter
        client = VoxClientSync()
        for seg_text in segments:
            try:
                result = client.synthesize(seg_text, spec, once=once)
            except (VoxdConnectionError, VoxdProtocolError) as exc:
                formatter.error(str(exc), f"Error: {exc}")
                raise typer.Exit(code=1) from exc
            payload = {"id": result.request_id, **result.outcome_fields()}
            formatter.emit(payload, result.shown(seg_text), warning=result.warning)
