"""``vox model`` -- list or set the TTS model for the current provider.

The command is a callable object (:class:`ModelCommand`) so both surfaces
share one instance and the ratchet counts the class-per-command shape the
rest of vox uses (see :class:`~punt_vox.mcp.switches.ModelTool`).
"""

from __future__ import annotations

from typing import Self, final

from punt_vox.cli.commands._result import CommandResult, Ctx, SwitchList
from punt_vox.core.cascade import Cascade, RosterError
from punt_vox.core.models import MODEL_TABLE
from punt_vox.core.types.synthesis_errors import ProviderNotConfiguredError
from punt_vox.core.voice_target import VoiceTarget


@final
class ModelCommand:
    """List or set the TTS model for the current provider."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create a model command."""
        return super().__new__(cls)

    async def __call__(self, ctx: Ctx, name: str | None = None) -> CommandResult:
        """List models for the current provider, or resolve and set a new one.

        No arg: list the provider's available model names, marking the current
        selection (empty list means the provider is modelless -- Polly, say,
        espeak).

        Name given: resolve ElevenLabs shorthand (``v3`` -> ``eleven_v3``,
        etc.) and write the full name to ``.punt-labs/vox/vox.md``. Unknown
        or modelless-provider names return an error result; the CLI adapter
        exits with code 1. The cascade rule also fires: setting
        model writes voice = first from the current provider's roster in
        the same atomic ``write_fields`` call. A daemon fault on the roster
        fetch aborts the write and returns an error result.
        """
        cfg = ctx.store.read()
        provider = cfg.provider
        if name is None:
            return self._listing(provider, cfg.model)
        if not provider:
            return CommandResult.failure(str(ProviderNotConfiguredError.for_cli()))

        try:
            resolved = MODEL_TABLE.for_provider(provider).resolve(name)
        except ValueError as exc:
            return CommandResult.failure(str(exc))

        voice_default = Cascade.fetch_first_voice(
            ctx.client, VoiceTarget(provider, resolved)
        )
        if isinstance(voice_default, RosterError):
            return CommandResult.failure(voice_default.message)

        if (refusal := self._write(ctx, resolved, voice_default)) is not None:
            return refusal
        return CommandResult(
            text=f"Model: {resolved}",
            json_data={"model": resolved, "voice": voice_default},
        )

    @staticmethod
    def _write(ctx: Ctx, model_name: str, voice: str) -> CommandResult | None:
        """Write the model and its cascaded voice; return the refusal, if any."""
        try:
            ctx.store.write_fields({"model": model_name, "voice": voice})
        except UnicodeDecodeError:
            # A settings file that is not UTF-8 is refused by name upstream; the
            # codec's own text quotes bytes, not the file.
            raise
        except ValueError as exc:
            return CommandResult.failure(str(exc))
        return None

    @staticmethod
    def _listing(provider: str | None, current: str | None) -> CommandResult:
        listing = SwitchList(names=MODEL_TABLE.available(provider), current=current)
        return CommandResult(
            text=listing.render("No models for this provider."),
            json_data=listing.payload(),
        )


model: ModelCommand = ModelCommand()
