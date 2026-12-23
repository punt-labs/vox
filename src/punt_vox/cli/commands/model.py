"""``vox model`` -- list or set the TTS model for the current provider.

The command is a callable object (:class:`ModelCommand`) so both surfaces
share one instance and the ratchet counts the class-per-command shape the
rest of vox uses (see :class:`~punt_vox.mcp.switches.ModelTool`).
"""

from __future__ import annotations

from typing import Self, final

from punt_vox.cli.commands._result import CommandResult, Ctx, SwitchList
from punt_vox.cli.commands.selection import SelectionExchange
from punt_vox.core.models import MODEL_TABLE
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import VoiceTriple


@final
class ModelCommand:
    """List or set the TTS model for the current provider."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create a model command."""
        return super().__new__(cls)

    async def __call__(self, ctx: Ctx, name: str | None = None) -> CommandResult:
        """List models for the daemon's provider, or ask it to select *name*.

        No arg: list the provider's model names, marking the model the daemon
        holds for this repo (an empty list means the provider has none --
        Polly, say, espeak).

        Name given: send the daemon a model-only request and show the whole
        triple it answers with, and the result code. The daemon resolves
        ElevenLabs shorthand (``v3`` -> ``eleven_v3``), cascades the voice, and
        refuses a model the provider does not have.
        """
        exchange = SelectionExchange(ctx)
        if name is None:
            return exchange.read(self._listing)
        return exchange.change(SelectionRequest(model=name, repo=ctx.repo))

    @staticmethod
    def _listing(held: VoiceTriple) -> CommandResult:
        listing = SwitchList(
            names=MODEL_TABLE.available(held.provider), current=held.model
        )
        return CommandResult(
            text=listing.render("No models for this provider."),
            json_data=listing.payload(),
        )


model: ModelCommand = ModelCommand()
